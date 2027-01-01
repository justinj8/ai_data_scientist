"""Investigate mode: "why did churn rise?" answered as a small investigation instead of one pass of the agent.

1. Scope: a few steps to pin down what changed (how much, when, where), then a short list of hypotheses.
2. Test: each hypothesis gets its own branch of the agent loop with its own step budget, a few at a time. Each
   branch starts from the scoped facts and ends with a verdict (supported, partly, rejected or inconclusive),
   a confidence and the size of the effect.
3. Report: one last turn ranks the causes, says what was ruled out and cites the steps behind each claim
   (``[H2.3]`` is hypothesis 2's third step, ``[S1]`` the first scoping step). The report is verified like any
   answer: every number must come from a tool result of the whole investigation.

Branches share the workspace's one Python kernel, so kernel steps from different branches take turns (a lock);
SQL reads and model turns, which are most of the wait, run side by side.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from adsci.agent.events import (
    AnswerEvent,
    DoneEvent,
    ErrorEvent,
    Hypothesis,
    HypothesisEvent,
    Investigation,
    InvestigationEvent,
    ModelEvent,
    PlanEvent,
    StepOutputEvent,
    StepStartEvent,
    UsageEvent,
    VerificationEvent,
)
from adsci.agent.history import compact_history
from adsci.agent.prompts import build_system_prompt, definitions_text
from adsci.agent.verifier import VerificationResult, clip
from adsci.kernel.pool import BUSY_MESSAGE, PoolExhausted
from adsci.llm.base import ProviderError
from adsci.llm.types import Message, TextPart, Usage
from adsci.tools.base import ToolContext

if TYPE_CHECKING:
    from adsci.agent.orchestrator import Orchestrator, StepRecord, _Run

SCOPE_ID = "scope"
REPORT_ID = "report"
DETAIL_CHARS = 2_500  # each branch's write-up, as the report turn sees it
VERDICTS = {"supported", "partly", "rejected", "inconclusive"}
CONFIDENCES = {"high", "medium", "low"}

SCOPE_PROMPT = """Investigate this question: {question}

This is an investigation: you will test several explanations separately, then write a ranked report. First, \
scope it. Use at most {steps} quick steps to pin down the facts: the metric (use its business definition if one is \
set), how much it changed, over which period, and where the change is concentrated. Don't test explanations yet.

Then reply with one sentence stating what changed, with its numbers, followed by {n_min} to {n_max} distinct, \
testable hypotheses for why, most likely first, as a JSON block:
```json
{{"finding": "Monthly churn rose from 2.1% to 3.4% between March and June, mostly among annual plans.",
  "hypotheses": [{{"title": "A price increase in April", "why": "why it is plausible", "test": "how the data can check it"}}]}}
```
Cover different kinds of cause (mix shift between segments, a change in one segment, an event or launch at a \
date, a data or definition artefact), and only hypotheses the data can test."""

BRANCH_PROMPT = """Now test one hypothesis, on its own: {hid}: {title}
Why it might hold: {why}
Suggested test: {test}

Use at most {steps} steps. Use the right method: explain_change for mix against rate effects, statistical_test for \
group differences, diff_in_diff, interrupted_time_series or propensity_weighting for the effect of a change or \
treatment, detect_changepoints for when a shift happened. Other hypotheses are being tested in parallel in the same \
Python kernel: prefix every Python variable you create with {prefix}_ and don't rely on variables you didn't create.

Finish with a short write-up of what you found (key numbers, with the test and its caveats), then a verdict as a \
JSON block:
```json
{{"verdict": "supported | partly | rejected | inconclusive", "confidence": "high | medium | low",
  "impact": "its size in a few words, e.g. explains about 60% of the rise", "summary": "two or three sentences with the key numbers"}}
```"""

REPORT_PROMPT = """Every hypothesis has been tested. The results:

{results}

Write the final report that answers: {question}
- Start with a bold one-sentence headline that names the main cause or causes and their size.
- "## What changed": one or two sentences.
- "## Likely causes, ranked": a numbered list from most to least explanatory. Each item: the cause in bold, its size, \
the confidence, and the steps that show it, cited in square brackets exactly as labelled above, like [H2.3] or [S1].
- "## Ruled out": the rejected hypotheses, one line each, with the evidence cited.
- "## Still uncertain": what the data couldn't settle, and inconclusive hypotheses.
- End with 1-3 follow-up questions as a list.
Cite only the step labels listed above. State only numbers that appear in the tool results. Say "explains" or "is \
associated with", not "caused", unless the evidence comes from an experiment or a causal estimate, and then name \
the assumption it rests on. If a number the report needs is missing you may run up to {steps} quick checks; \
otherwise answer now without calling tools."""

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _last_json(text: str) -> tuple[dict | None, str]:
    """The last JSON object in ``text`` (fenced or bare) and the text without it."""
    blocks = list(_JSON_BLOCK.finditer(text))
    for m in reversed(blocks):
        try:
            obj = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj, (text[: m.start()] + text[m.end():]).strip()
    # A bare object: the last one that parses, outermost first (scanning forward skips the objects nested in it).
    found: tuple[dict, int, int] | None = None
    i = text.find("{")
    while i >= 0:
        try:
            obj, n = json.JSONDecoder().raw_decode(text[i:])
        except ValueError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            found = (obj, i, i + n)
        i = text.find("{", i + n)
    if found:
        obj, a, b = found
        return obj, (text[:a] + text[b:]).strip()
    return None, text.strip()


def _s(v, limit: int = 600) -> str:
    return str(v).strip()[:limit] if v is not None else ""


def parse_hypotheses(text: str, question: str, max_n: int) -> tuple[str, list[Hypothesis]]:
    """The scoped finding and hypotheses from the scope turn's reply; the question itself when there are none."""
    obj, rest = _last_json(text)
    finding = _s((obj or {}).get("finding"), 1000) or clip(rest, 1000)
    hyps: list[Hypothesis] = []
    raw = (obj or {}).get("hypotheses")
    for h in raw if isinstance(raw, list) else []:
        title = _s(h.get("title"), 200) if isinstance(h, dict) else _s(h, 200)
        if not title:
            continue
        hyps.append(Hypothesis(id=f"H{len(hyps) + 1}", title=title,
                               why=_s(h.get("why")) if isinstance(h, dict) else "",
                               test=_s(h.get("test")) if isinstance(h, dict) else ""))
        if len(hyps) >= max_n:
            break
    if not hyps:
        hyps = [Hypothesis(id="H1", title=clip(question, 200), test="Answer the question directly.")]
    return finding, hyps


def apply_verdict(h: Hypothesis, text: str) -> None:
    obj, rest = _last_json(text)
    obj = obj or {}
    verdict = _s(obj.get("verdict"), 40).lower()
    conf = _s(obj.get("confidence"), 40).lower()
    h.verdict = verdict if verdict in VERDICTS else "inconclusive"
    h.confidence = conf if conf in CONFIDENCES else None
    h.impact = _s(obj.get("impact"), 200)
    h.summary = _s(obj.get("summary"), 1000) or clip(rest, 600)
    h.detail = rest


def step_labels(steps: list[StepRecord]) -> dict[str, str]:
    """step_id -> its citation label: S1, S2 for scoping, H2.1 for hypothesis 2's first step, R1 for the report's."""
    counts: dict[str, int] = {}
    out: dict[str, str] = {}
    for st in steps:
        hid = st.hypothesis_id or SCOPE_ID
        counts[hid] = counts.get(hid, 0) + 1
        n = counts[hid]
        out[st.step_id] = f"S{n}" if hid == SCOPE_ID else f"R{n}" if hid == REPORT_ID else f"{hid}.{n}"
    return out


def _step_list(steps: list[StepRecord], labels: dict[str, str]) -> str:
    items = [f"[{labels[s.step_id]}] {s.purpose or s.tool}{' (failed)' if s.is_error else ''}" for s in steps]
    return "; ".join(items) or "(no steps)"


def _results_text(scope_steps: list[StepRecord], hyps: list[Hypothesis], branch_steps: dict[str, list[StepRecord]],
                  finding: str, labels: dict[str, str]) -> str:
    parts = [f"What changed (scoping): {finding}\nScoping steps: {_step_list(scope_steps, labels)}"]
    for h in hyps:
        steps = _step_list(branch_steps.get(h.id, []), labels)
        if h.status == "failed":
            parts.append(f"{h.id}: {h.title}\nNot tested: {h.error or 'the branch failed'}.\nSteps: {steps}")
            continue
        conf = f" (confidence {h.confidence})" if h.confidence else ""
        parts.append(
            f"{h.id}: {h.title}\nVerdict: {h.verdict}{conf}. Size: {h.impact or 'not stated'}\n"
            f"Summary: {h.summary}\nWrite-up:\n{clip(h.detail, DETAIL_CHARS)}\nSteps: {steps}"
        )
    return "\n\n".join(parts)


def _add(total: Usage, u: Usage) -> Usage:
    from adsci.agent.orchestrator import _add_usage

    return _add_usage(total, u)


async def investigate(orch: Orchestrator, session, question: str, adapter, model) -> AsyncIterator:
    from adsci.agent.orchestrator import QuestionRecord, _Run

    settings = orch.settings
    qid = secrets.token_hex(6)
    billed = getattr(adapter, "billed_to", "api_key")
    yield ModelEvent(question_id=qid, model=model, billed_to=billed)
    history = compact_history(session.history, settings.history_char_budget)
    record = QuestionRecord(id=qid, question=question, model_id=model.id, mode="investigate")
    prior = orch._prior_evidence(session.history)
    definitions = definitions_text(getattr(session, "context", None))
    ctx = ToolContext(session=session, settings=settings)
    ctx.prestart_kernel()
    tools = (await orch.load_registry()).specs()
    system = await asyncio.to_thread(build_system_prompt, session, tools)
    lock = asyncio.Lock()
    usage = Usage()
    tasks: list[asyncio.Task] = []

    def new_run(messages: list[Message], hid: str, suffix: str) -> _Run:
        run = _Run(messages=messages, hypothesis_id=hid, kernel_lock=lock)
        run.record = QuestionRecord(id=f"{qid}-{suffix}", question=question, model_id=model.id)
        return run

    def user(text: str) -> Message:
        return Message(role="user", parts=[TextPart(text=text)])

    try:
        # 1. Scope the change and write the hypotheses. Its streamed text (plan, then JSON) isn't shown as it comes.
        scope = new_run(history + [user(SCOPE_PROMPT.format(
            question=question, steps=settings.investigate_scope_steps,
            n_min=min(3, settings.investigate_max_hypotheses), n_max=settings.investigate_max_hypotheses))],
            SCOPE_ID, "S")
        async for ev in orch._loop(scope, ctx, adapter, model, system, tools, settings.investigate_scope_steps):
            if isinstance(ev, (PlanEvent, StepStartEvent, StepOutputEvent, ErrorEvent)):
                yield ev
        usage = _add(usage, scope.usage)
        if scope.answer is None:
            return
        finding, hyps = parse_hypotheses(scope.answer, question, settings.investigate_max_hypotheses)
        yield InvestigationEvent(finding=finding, hypotheses=[h.model_copy() for h in hyps])

        # 2. Test each hypothesis in its own branch, a few at a time; their events arrive through one queue.
        queue: asyncio.Queue = asyncio.Queue()
        gate = asyncio.Semaphore(max(1, settings.investigate_parallel))
        runs: dict[str, _Run] = {}
        finished = object()

        async def branch(h: Hypothesis) -> None:
            try:
                async with gate:
                    run = runs[h.id] = new_run(list(scope.messages) + [user(BRANCH_PROMPT.format(
                        hid=h.id, title=h.title, why=h.why or "-", test=h.test or "-",
                        steps=settings.investigate_steps_per_hypothesis, prefix=h.id.lower()))], h.id, h.id)
                    h.status = "running"
                    await queue.put(HypothesisEvent(hypothesis=h.model_copy()))
                    try:
                        async for ev in orch._loop(run, ctx, adapter, model, system, tools,
                                                   settings.investigate_steps_per_hypothesis):
                            if isinstance(ev, (StepStartEvent, StepOutputEvent)):
                                await queue.put(ev)
                            elif isinstance(ev, ErrorEvent):
                                h.error = ev.message
                        if run.answer is None:
                            h.status, h.error = "failed", h.error or "No result was returned."
                        else:
                            apply_verdict(h, run.answer)
                            h.status = "done"
                    except ProviderError as e:
                        h.status, h.error = "failed", e.message
                    except PoolExhausted:
                        h.status, h.error = "failed", BUSY_MESSAGE
                    except Exception as e:  # noqa: BLE001 - one failed branch mustn't end the investigation
                        h.status, h.error = "failed", f"{type(e).__name__}: {e}"
                    await queue.put(HypothesisEvent(hypothesis=h.model_copy()))
            finally:
                await queue.put(finished)

        tasks = [asyncio.create_task(branch(h)) for h in hyps]
        remaining = len(tasks)
        while remaining:
            ev = await queue.get()
            if ev is finished:
                remaining -= 1
            else:
                yield ev
        for r in runs.values():
            usage = _add(usage, r.usage)
        if all(h.status == "failed" for h in hyps):
            yield ErrorEvent(message=f"None of the hypotheses could be tested: {hyps[0].error}", user_action="retry")
            return

        # 3. The ranked, cited report, verified against every tool result of the investigation.
        branch_steps = {hid: r.record.steps for hid, r in runs.items()}
        tested = scope.record.steps + [st for h in hyps for st in branch_steps.get(h.id, [])]
        labels = step_labels(tested)
        results = _results_text(scope.record.steps, hyps, branch_steps, finding, labels)
        report = new_run(list(scope.messages) + [user(REPORT_PROMPT.format(
            results=results, question=question, steps=settings.investigate_report_steps))], REPORT_ID, "R")
        report.plan_seen = True  # text before a check is a note, not the investigation's plan
        report.prior_evidence = prior
        report.outputs = scope.outputs + [o for h in hyps if h.id in runs for o in runs[h.id].outputs]
        async for ev in orch._loop(report, ctx, adapter, model, system, tools, settings.investigate_report_steps):
            yield ev
        if report.answer is None:
            return
        yield AnswerEvent(text=report.answer)
        result: VerificationResult = await orch.verifier.verify(
            question, report.answer, report.outputs, adapter, model, prior_evidence=prior, definitions=definitions)
        if result.status == "warnings":
            async for ev in orch._revise(report, result, question, ctx, adapter, model, system, tools, definitions):
                if isinstance(ev, VerificationResult):
                    result = ev
                else:
                    yield ev
        usage = _add(usage, report.usage)
    except ProviderError as e:
        yield ErrorEvent(message=e.message, user_action=e.user_action)
        return
    except PoolExhausted:
        yield ErrorEvent(message=BUSY_MESSAGE, user_action="retry")
        return
    except Exception as e:  # noqa: BLE001 - the stream must end with an event the UI understands
        yield ErrorEvent(message=f"Something went wrong while investigating: {type(e).__name__}: {e}",
                         user_action="retry")
        return
    finally:
        for t in tasks:  # the client left, or the report failed: stop any branch still running
            t.cancel()

    yield VerificationEvent(status=result.status, ungrounded=result.ungrounded, issues=result.issues,
                            notes=result.notes)
    yield UsageEvent(usage=usage, model_id=model.id)
    record.plan = scope.record.plan
    record.steps = tested + report.record.steps
    record.answer = report.answer
    record.verification = result
    record.investigation = Investigation(finding=finding, hypotheses=hyps)
    # The conversation keeps the question and the report: a follow-up builds on the report's numbers, which
    # count as evidence for it, without replaying every branch.
    session.history = history + [user(question), Message(role="assistant", parts=[TextPart(text=report.answer)])]
    session.questions.append(record)
    session.model_id = model.id
    yield DoneEvent(question_id=qid, answer=report.answer, steps=len(record.steps))
