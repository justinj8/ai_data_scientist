"""The agent loop: plan, call tools until the model answers, verify the answer, and stream it all."""

from __future__ import annotations

import asyncio
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

from adsci.agent.events import (
    AnswerEvent,
    AnswerStartEvent,
    DoneEvent,
    ErrorEvent,
    Investigation,
    ModelEvent,
    NoteEvent,
    PlanEvent,
    StepOutputEvent,
    StepStartEvent,
    TextDeltaEvent,
    UsageEvent,
    VerificationEvent,
)
from adsci.agent.history import compact_history
from adsci.agent.prompts import build_system_prompt, definitions_text
from adsci.agent.verifier import VerificationResult, Verifier
from adsci.config import Settings
from adsci.kernel.pool import BUSY_MESSAGE, PoolExhausted
from adsci.llm.base import LLMAdapter, ProviderError
from adsci.llm.types import (
    Message,
    ModelInfo,
    TextDelta,
    TextPart,
    ToolCallEvent,
    ToolCallPart,
    ToolResultPart,
    TurnEnd,
    Usage,
)
from adsci.tools.base import ToolContext, ToolOutput, ToolRegistry

STEP_LIMIT_NOTE = (
    "You have reached the step limit for this question. Do not call more tools. "
    "Answer now with what you have found, and say what remains uncertain."
)
REVISION_STEPS = 3
TRUNCATED_NOTE = (
    "Your reply was cut off at the output length limit. Reply again with the complete answer, more concisely: "
    "lead with the result and keep supporting detail short."
)
# Waits before re-sending a model turn that failed transiently (overloaded, 5xx, dropped connection) before any
# of it streamed. One retry per entry; tests set these to zeros.
RETRY_DELAYS: tuple[float, ...] = (1.0, 4.0)
# Tools that only read data and share no mutable state, so calls to them in one model turn can run together.
# Anything that touches the kernel (run_python, charts, models) stays sequential: those calls build on each other.
PARALLEL_SAFE_TOOLS = frozenset({"run_sql", "profile_dataset", "search_context"})
# Tools whose results are stored context, not fresh results: their numbers never ground a later answer.
NON_GROUNDING_TOOLS = frozenset({"search_context"})
REPEATED_ERROR_NOTE = (
    "The {tool} call failed with the same error as before: {error}. Do not retry the same call. Change approach: "
    "check the table and column names in the schema, simplify the query or code, or use a different tool."
)


class StepRecord(BaseModel):
    step_id: str
    tool: str
    purpose: str | None = None
    code: str | None = None
    language: str | None = None
    source: str | None = None  # the data source a SQL step ran against
    blocks: list = []
    is_error: bool = False
    hypothesis_id: str | None = None  # Investigate mode: the branch ("scope", "H1"..., "report") it belongs to


class QuestionRecord(BaseModel):
    id: str
    question: str
    model_id: str
    plan: str | None = None
    steps: list[StepRecord] = []
    answer: str = ""
    verification: VerificationResult | None = None
    mode: Literal["ask", "investigate"] = "ask"
    investigation: Investigation | None = None


@dataclass
class _Run:
    messages: list[Message]
    outputs: list[ToolOutput] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    steps: int = 0
    answer: str = ""
    record: QuestionRecord | None = None
    plan_seen: bool = False
    # How often each (tool, first line of error) has come back in this run.
    error_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    # Tool results and answers from earlier questions: numbers a follow-up may reuse.
    prior_evidence: list[str] = field(default_factory=list)
    # Investigate mode: the branch this run's steps belong to, and the lock that keeps branches running at the
    # same time from using the workspace's one kernel at once.
    hypothesis_id: str | None = None
    kernel_lock: asyncio.Lock | None = None


def _add_usage(total: Usage, u: Usage) -> Usage:
    cost = None if total.cost_usd is None and u.cost_usd is None else (total.cost_usd or 0) + (u.cost_usd or 0)
    return Usage(input_tokens=total.input_tokens + u.input_tokens, output_tokens=total.output_tokens + u.output_tokens,
                 cache_read_tokens=total.cache_read_tokens + u.cache_read_tokens,
                 cache_write_tokens=total.cache_write_tokens + u.cache_write_tokens,
                 cost_usd=cost, billed_to=u.billed_to)


class Orchestrator:
    def __init__(
        self, registry: ToolRegistry | Callable[[], ToolRegistry], verifier: Verifier, settings: Settings
    ) -> None:
        """``registry`` is the tool registry, or a function that builds it on first use.

        Building the default registry imports every tool and with them plotly, scikit-learn and statsmodels, so
        the app passes the factory: startup does not wait for it, and the first question (or the startup
        warm-up, whichever comes first) builds it once.
        """
        if isinstance(registry, ToolRegistry) or not callable(registry):
            self._registry: ToolRegistry | None = registry
            self._registry_factory: Callable[[], ToolRegistry] | None = None
        else:
            self._registry = None
            self._registry_factory = registry
        self._registry_lock = threading.Lock()
        self.verifier = verifier
        self.settings = settings

    @property
    def registry(self) -> ToolRegistry:
        """The tool registry, built on first access (blocking: from async code, use ``load_registry``)."""
        if self._registry is None:
            with self._registry_lock:
                if self._registry is None:
                    assert self._registry_factory is not None
                    self._registry = self._registry_factory()
        return self._registry

    async def load_registry(self) -> ToolRegistry:
        """The tool registry, built off the event loop if this is its first use."""
        return self._registry if self._registry is not None else await asyncio.to_thread(lambda: self.registry)

    async def run(self, session, question: str, adapter: LLMAdapter, model: ModelInfo) -> AsyncIterator:
        qid = secrets.token_hex(6)
        billed = getattr(adapter, "billed_to", "api_key")
        yield ModelEvent(question_id=qid, model=model, billed_to=billed)
        history = compact_history(session.history, self.settings.history_char_budget)
        run = _Run(messages=history + [Message(role="user", parts=[TextPart(text=question)])])
        run.record = QuestionRecord(id=qid, question=question, model_id=model.id)
        run.prior_evidence = self._prior_evidence(session.history)
        definitions = definitions_text(getattr(session, "context", None))
        ctx = ToolContext(session=session, settings=self.settings)
        ctx.prestart_kernel()  # ready by the first Python step, which usually comes after a model turn or two
        tools = (await self.load_registry()).specs()
        system = await asyncio.to_thread(build_system_prompt, session, tools)  # reads schemas: blocking
        try:
            async for event in self._loop(run, ctx, adapter, model, system, tools, self.settings.max_agent_steps):
                yield event
            if run.answer is None:
                return
            yield AnswerEvent(text=run.answer)
            result = await self.verifier.verify(question, run.answer, run.outputs, adapter, model,
                                                prior_evidence=run.prior_evidence, definitions=definitions)
            if result.status == "warnings":
                async for event in self._revise(run, result, question, ctx, adapter, model, system, tools,
                                                definitions):
                    if isinstance(event, VerificationResult):
                        result = event
                    else:
                        yield event
        except ProviderError as e:
            yield ErrorEvent(message=e.message, user_action=e.user_action)
            return
        except PoolExhausted:
            yield ErrorEvent(message=BUSY_MESSAGE, user_action="retry")
            return
        except Exception as e:  # noqa: BLE001 - the stream must end with an event the UI understands
            yield ErrorEvent(message=f"Something went wrong while answering: {type(e).__name__}: {e}",
                             user_action="retry")
            return
        yield VerificationEvent(status=result.status, ungrounded=result.ungrounded, issues=result.issues,
                                notes=result.notes)
        yield UsageEvent(usage=run.usage, model_id=model.id)
        run.record.answer = run.answer
        run.record.verification = result
        session.history = run.messages
        session.questions.append(run.record)
        session.model_id = model.id
        yield DoneEvent(question_id=qid, answer=run.answer, steps=run.steps)

    def investigate(self, session, question: str, adapter: LLMAdapter, model: ModelInfo) -> AsyncIterator:
        """Investigate mode: scope the change, test hypotheses in parallel branches, write a ranked, cited report."""
        from adsci.agent.investigate import investigate

        return investigate(self, session, question, adapter, model)

    async def _revise(self, run: _Run, first: VerificationResult, question: str, ctx: ToolContext,
                      adapter: LLMAdapter, model: ModelInfo, system: str, tools,
                      definitions: str = "") -> AsyncIterator:
        """One revision pass. Yields stream events, then the final ``VerificationResult``.

        The user has already seen the first answer, so a revision that fails (provider error, busy kernels, an
        empty or refused reply) must not throw it away: the first answer is kept, stamped as needing review, and
        the history is restored to before the revision so it stays valid for the next question.
        """
        first_answer, snapshot = run.answer, list(run.messages)
        failure: str | None = None
        try:
            run.messages.append(Message(role="user", parts=[TextPart(text=self._revision_request(first))]))
            async for event in self._loop(run, ctx, adapter, model, system, tools, run.steps + REVISION_STEPS):
                if isinstance(event, ErrorEvent):
                    failure = event.message
                    continue
                yield event
            if failure is None and run.answer is not None:
                yield AnswerEvent(text=run.answer, revised=True)
                yield await self.verifier.verify(question, run.answer, run.outputs, adapter, model,
                                                 prior_evidence=run.prior_evidence, definitions=definitions)
                return
            failure = failure or "no revised answer was returned"
        except ProviderError as e:
            failure = e.message
        except PoolExhausted:
            failure = BUSY_MESSAGE
        run.messages, run.answer = snapshot, first_answer
        first.notes.append(f"The automatic revision could not run ({failure}); this is the first answer, unrevised.")
        yield first

    @staticmethod
    def _prior_evidence(history: list[Message]) -> list[str]:
        """Earlier tool results and final answers, which ground the numbers a follow-up reuses."""
        out: list[str] = []
        stored = {p.id for m in history for p in m.parts
                  if isinstance(p, ToolCallPart) and p.name in NON_GROUNDING_TOOLS}
        for m in history:
            if m.role == "user":
                out += [p.content for p in m.parts
                        if isinstance(p, ToolResultPart) and not p.is_error and p.tool_call_id not in stored]
            elif not any(isinstance(p, ToolCallPart) for p in m.parts):  # an answer, not a step's preamble
                out += [p.text for p in m.parts if isinstance(p, TextPart)]
        return out

    @staticmethod
    def _revision_request(result: VerificationResult) -> str:
        lines = ["A reviewer checked your answer against the tool results and found problems:"]
        lines += [f"- The number {n} does not appear in any tool result." for n in result.ungrounded]
        lines += [f"- {i}" for i in result.issues]
        lines.append(
            "Revise the answer. Verify or remove each flagged number (run a tool if needed) and fix the issues. "
            "Reply with the complete revised answer."
        )
        return "\n".join(lines)

    @staticmethod
    def _repeat_error_nudge(run: _Run, calls: list[ToolCallPart], results: list[ToolResultPart]) -> str | None:
        """A note for the model when a tool error repeats, so it changes approach instead of spending steps."""
        names = {c.id: c.name for c in calls}
        nudge = None
        for r in results:
            if not r.is_error or r.content.startswith("Not run:"):
                continue
            first_line = next((ln.strip() for ln in r.content.splitlines() if ln.strip()), "")[:200]
            key = (names.get(r.tool_call_id, "tool"), first_line)
            run.error_counts[key] = run.error_counts.get(key, 0) + 1
            if run.error_counts[key] >= 2:
                nudge = REPEATED_ERROR_NOTE.format(tool=key[0], error=first_line)
        return nudge

    @staticmethod
    def _start_step(run: _Run, c: ToolCallPart) -> StepStartEvent:
        run.steps += 1
        args = c.arguments
        pre_code, lang = ((args.get("query"), "sql") if c.name == "run_sql"
                          else (args.get("code"), "python") if c.name == "run_python" else (None, None))
        return StepStartEvent(step_id=f"{run.record.id}-{run.steps}", tool=c.name, purpose=args.get("purpose"),
                              code=pre_code, language=lang, args=args, hypothesis_id=run.hypothesis_id)

    async def _timed_execute(self, c: ToolCallPart, ctx: ToolContext, run: _Run) -> tuple[ToolOutput, float]:
        if run.kernel_lock is not None and c.name not in PARALLEL_SAFE_TOOLS:
            async with run.kernel_lock:  # timed from when the kernel is free, not while waiting for it
                t0 = time.monotonic()
                out = await self.registry.execute(c.name, c.arguments, ctx)
                return out, round(time.monotonic() - t0, 3)
        t0 = time.monotonic()
        out = await self.registry.execute(c.name, c.arguments, ctx)
        return out, round(time.monotonic() - t0, 3)

    @staticmethod
    def _finish_step(run: _Run, c: ToolCallPart, step_id: str, out: ToolOutput,
                     duration: float) -> tuple[StepOutputEvent, ToolResultPart]:
        """Record a finished step on the run; returns its stream event and the result for the model."""
        args = c.arguments
        run.outputs.append(out)
        run.record.steps.append(StepRecord(step_id=step_id, tool=c.name, purpose=args.get("purpose"),
                                           code=out.code, language=out.language,
                                           source=args.get("source") if c.name == "run_sql" else None,
                                           blocks=[b.model_dump() for b in out.ui], is_error=out.is_error,
                                           hypothesis_id=run.hypothesis_id))
        event = StepOutputEvent(step_id=step_id, blocks=out.ui, is_error=out.is_error, duration_s=duration,
                                code=out.code, language=out.language, hypothesis_id=run.hypothesis_id)
        return event, ToolResultPart(tool_call_id=c.id, content=out.summary, is_error=out.is_error)

    async def _loop(self, run: _Run, ctx: ToolContext, adapter: LLMAdapter, model: ModelInfo, system: str,
                    tools, max_steps: int) -> AsyncIterator:
        """Run model turns until the model answers. Sets run.answer (None after a reported error)."""
        limit_noted = False
        truncation_retried = False
        while True:
            attempt = 0
            while True:
                text_parts: list[str] = []
                calls: list[ToolCallPart] = []
                end: TurnEnd | None = None
                try:
                    async for ev in adapter.stream(model=model.id, system=system, messages=run.messages,
                                                   tools=tools):
                        if isinstance(ev, TextDelta):
                            text_parts.append(ev.text)
                            yield TextDeltaEvent(text=ev.text)
                        elif isinstance(ev, ToolCallEvent):
                            calls.append(ev.call)
                        elif isinstance(ev, TurnEnd):
                            end = ev
                except ProviderError as e:
                    # Text the user has already seen can't be retracted, so only a turn that failed before
                    # streaming anything is sent again.
                    if not e.retryable or text_parts or calls or attempt >= len(RETRY_DELAYS):
                        raise
                    await asyncio.sleep(RETRY_DELAYS[attempt])
                    attempt += 1
                    continue
                break
            text = "".join(text_parts).strip()
            if end is not None:
                run.usage = _add_usage(run.usage, end.usage)
            run.messages.append(Message(
                role="assistant",
                parts=([TextPart(text=text)] if text else []) + calls,
                provider_state=end.provider_state if end else None,
            ))

            if end is not None and end.stop_reason == "refusal":
                run.answer = None
                yield ErrorEvent(message="The model declined to answer this request. Try rephrasing it or "
                                         "switching to another model.", user_action="switch_model")
                return
            truncated = end is not None and end.stop_reason == "max_tokens"
            if not calls:
                if truncated and not truncation_retried:
                    # The reply hit the output limit mid-answer: ask once for a complete, shorter one rather
                    # than presenting (and verifying) a cut-off answer.
                    truncation_retried = True
                    run.messages.append(Message(role="user", parts=[TextPart(text=TRUNCATED_NOTE)]))
                    continue
                if not text:
                    run.answer = None
                    yield ErrorEvent(message="The model returned an empty response. Please try again.",
                                     user_action="retry")
                    return
                if truncated:
                    text += "\n\n_This answer was cut off at the model's output limit._"
                run.answer = text
                yield AnswerStartEvent()
                return
            if run.steps >= max_steps:
                run.answer = (text + "\n\n" if text else "") + (
                    "I reached the step limit for this question before finishing the analysis. "
                    "The results above are partial; ask a narrower follow-up to continue."
                )
                # Close the dangling tool calls so the history stays valid for the next question.
                run.messages.append(Message(role="user", parts=[
                    ToolResultPart(tool_call_id=c.id, content="Not run: step limit reached.", is_error=True)
                    for c in calls
                ]))
                return

            if text:
                if not run.plan_seen:
                    run.plan_seen = True
                    run.record.plan = text
                    yield PlanEvent(text=text)
                else:
                    yield NoteEvent(text=text)
            results: list[ToolResultPart] = []
            runnable = calls[:max(0, max_steps - run.steps)]
            if len(runnable) > 1 and all(c.name in PARALLEL_SAFE_TOOLS for c in runnable):
                # Independent reads: start them together, then report in call order so step ids and history
                # are the same as a sequential run.
                started = []
                for c in runnable:
                    start = self._start_step(run, c)
                    started.append((c, start))
                    yield start
                done = await asyncio.gather(*(self._timed_execute(c, ctx, run) for c in runnable))
                for (c, start), (out, duration) in zip(started, done, strict=True):
                    event, result = self._finish_step(run, c, start.step_id, out, duration)
                    results.append(result)
                    yield event
            else:
                for c in runnable:
                    start = self._start_step(run, c)
                    yield start
                    out, duration = await self._timed_execute(c, ctx, run)
                    event, result = self._finish_step(run, c, start.step_id, out, duration)
                    results.append(result)
                    yield event
            results += [ToolResultPart(tool_call_id=c.id, content="Not run: step limit reached.", is_error=True)
                        for c in calls[len(runnable):]]
            parts: list = list(results)
            if (nudge := self._repeat_error_nudge(run, calls, results)) is not None:
                parts.append(TextPart(text=nudge))
            if run.steps >= max_steps and not limit_noted:
                parts.append(TextPart(text=STEP_LIMIT_NOTE))
                limit_noted = True
            run.messages.append(Message(role="user", parts=parts))
