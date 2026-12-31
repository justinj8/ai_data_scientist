import asyncio

import pytest
from pydantic import BaseModel

from adsci.agent import orchestrator
from adsci.agent.orchestrator import Orchestrator
from adsci.agent.verifier import Verifier
from adsci.llm.base import ProviderUnavailable, RateLimitError
from adsci.llm.fake import FakeAdapter
from adsci.llm.types import ModelInfo, TextPart, ToolResultPart
from adsci.tools.base import Tool, ToolOutput, ToolRegistry, default_registry

from .conftest import call, end, text

MODEL = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")
Q_SQL = {"source": "files", "query": "select region, count(*) as n from orders group by 1", "purpose": "count"}


@pytest.fixture
def orch(settings):
    return Orchestrator(default_registry(), Verifier(settings), settings)


async def collect(orch, session, question, adapter):
    return [e async for e in orch.run(session, question, adapter, MODEL)]


def types(events):
    return [e.type for e in events]


async def test_happy_path_event_order(orch, session):
    fake = FakeAdapter([
        [text("Plan:\n1. Count orders by region."), call("c1", "run_sql", Q_SQL), end("tool_use")],
        [text("West has the most orders."), end()],
    ])
    events = await collect(orch, session, "Which region has most orders?", fake)
    t = [x for x in types(events) if x != "text_delta"]
    assert t == ["model", "plan", "step_start", "step_output", "answer_start", "answer", "verification", "usage", "done"]
    start = next(e for e in events if e.type == "step_start")
    assert start.tool == "run_sql" and start.language == "sql" and "group by" in start.code
    out = next(e for e in events if e.type == "step_output")
    assert not out.is_error and out.blocks[0].type == "table"
    done = events[-1]
    assert done.answer == "West has the most orders." and done.steps == 1
    usage = next(e for e in events if e.type == "usage")
    assert usage.usage.input_tokens == 200 and usage.usage.cost_usd == pytest.approx(0.002)
    assert len(session.questions) == 1 and session.questions[0].answer == done.answer


async def test_tool_error_is_fed_back_for_self_correction(orch, session):
    def script(messages):
        last = messages[-1]
        results = [p for p in last.parts if isinstance(p, ToolResultPart)]
        if not results:
            return [call("c1", "run_sql", {**Q_SQL, "query": "drop table orders"}), end("tool_use")]
        if results[0].is_error:
            assert "read-only" in results[0].content
            return [call("c2", "run_sql", Q_SQL), end("tool_use")]
        return [text("Fixed it."), end()]

    events = await collect(orch, session, "count", FakeAdapter(script))
    outs = [e for e in events if e.type == "step_output"]
    assert [o.is_error for o in outs] == [True, False] and events[-1].type == "done"


async def test_step_cap_forces_an_answer(settings, session):
    settings.max_agent_steps = 3
    orch = Orchestrator(default_registry(), Verifier(settings), settings)

    def script(messages):
        last = messages[-1]
        if any(isinstance(p, TextPart) and "step limit" in p.text.lower() for p in last.parts):
            return [text("Best answer with what I have."), end()]
        n = sum(1 for m in messages for p in m.parts if isinstance(p, ToolResultPart))
        return [call(f"c{n}", "run_sql", Q_SQL), end("tool_use")]

    events = await collect(orch, session, "loop forever", FakeAdapter(script))
    assert types(events).count("step_start") == 3
    assert next(e for e in events if e.type == "answer").text == "Best answer with what I have."


async def test_model_that_ignores_cap_is_stopped(settings, session):
    settings.max_agent_steps = 2
    orch = Orchestrator(default_registry(), Verifier(settings), settings)
    events = await collect(orch, session, "q", FakeAdapter(lambda m: [call("x", "run_sql", Q_SQL), end("tool_use")]))
    assert types(events).count("step_start") == 2
    assert "step limit" in next(e for e in events if e.type == "answer").text.lower()


async def test_history_persists_and_switching_models_reuses_it(orch, session):
    first = FakeAdapter([[text("Plan"), call("c1", "run_sql", Q_SQL), end("tool_use")], [text("Answer one."), end()]])
    await collect(orch, session, "Question one?", first)
    second = FakeAdapter([[text("Answer two."), end()]])
    await collect(orch, session, "Follow-up?", second)
    msgs = second.calls[0]["messages"]
    assert msgs[0].parts[0].text == "Question one?" and msgs[-1].parts[0].text == "Follow-up?"
    assert any(isinstance(p, ToolResultPart) for m in msgs for p in m.parts)
    assert "Answer one." in [m.text for m in msgs if m.role == "assistant"]


async def test_provider_error_emits_single_error_and_keeps_history_clean(orch, session):
    fake = FakeAdapter([RateLimitError("Anthropic rate limit reached", provider="anthropic")])
    events = await collect(orch, session, "q", fake)
    assert types(events) == ["model", "error"]
    assert events[-1].user_action == "switch_model" and "rate limit" in events[-1].message
    assert session.history == [] and session.questions == []


async def test_refusal_is_reported(orch, session):
    events = await collect(orch, session, "q", FakeAdapter([[end("refusal")]]))
    assert events[-1].type == "error" and events[-1].user_action == "switch_model"


async def test_system_prompt_lists_sources_and_rules(orch, session):
    fake = FakeAdapter([[text("ok"), end()]])
    await collect(orch, session, "q", fake)
    system = fake.calls[0]["system"]
    assert "files" in system and "orders" in system and "revenue" in system
    assert "effect size" in system.lower() and "plan:" in system.lower()
    assert {t.name for t in fake.calls[0]["tools"]} >= {"run_sql", "run_python", "statistical_test", "train_model"}


async def test_answer_start_precedes_answer_once(orch, session):
    fake = FakeAdapter([[text("Done."), end()]])
    events = await collect(orch, session, "q", fake)
    t = types(events)
    assert t.count("answer_start") == 1
    assert t.index("answer_start") < t.index("answer")


async def test_answer_start_follows_tool_turns(orch, session):
    fake = FakeAdapter([
        [text("Plan:\n1. Count."), call("c1", "run_sql", Q_SQL), end("tool_use")],
        [text("West."), end()],
    ])
    t = types(await collect(orch, session, "q", fake))
    assert t.index("answer_start") > max(i for i, x in enumerate(t) if x in ("step_start", "step_output"))


async def test_no_answer_start_on_refusal_or_empty(orch, session):
    for stop, parts in (("refusal", [text("no")]), ("end_turn", [])):
        events = await collect(orch, session, "q", FakeAdapter([[*parts, end(stop)]]))
        assert "answer_start" not in types(events)


async def test_truncated_answer_is_retried_once(orch, session):
    fake = FakeAdapter([
        [text("West has the most orders because"), end("max_tokens")],
        [text("West has the most orders."), end()],
    ])
    events = await collect(orch, session, "q", fake)
    assert events[-1].type == "done" and events[-1].answer == "West has the most orders."
    assert "cut off" in fake.calls[1]["messages"][-1].text


async def test_truncated_twice_is_flagged_not_hidden(orch, session):
    fake = FakeAdapter([[text("Part one"), end("max_tokens")], [text("Part two"), end("max_tokens")]])
    events = await collect(orch, session, "q", fake)
    assert events[-1].type == "done" and "cut off at the model's output limit" in events[-1].answer


async def test_repeated_tool_error_nudges_a_change_of_approach(orch, session):
    bad = {**Q_SQL, "query": "select nope from orders"}

    def script(messages):
        n = sum(1 for m in messages for p in m.parts if isinstance(p, ToolResultPart))
        if n < 2:
            return [call(f"c{n}", "run_sql", bad), end("tool_use")]
        return [text("Gave up."), end()]

    fake = FakeAdapter(script)
    await collect(orch, session, "q", fake)
    first_retry, second_retry = fake.calls[1]["messages"][-1], fake.calls[2]["messages"][-1]
    assert not any(isinstance(p, TextPart) and "same error" in p.text for p in first_retry.parts)
    assert any(isinstance(p, TextPart) and "same error" in p.text for p in second_retry.parts)


# --- Transient provider failures are retried, but only before anything has streamed ---


@pytest.fixture
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(orchestrator, "RETRY_DELAYS", (0.0, 0.0))


async def test_transient_failure_before_output_is_retried(orch, session, no_retry_wait):
    fake = FakeAdapter([ProviderUnavailable("overloaded", provider="fake"), [text("All good."), end()]])
    events = await collect(orch, session, "q", fake)
    assert events[-1].type == "done" and events[-1].answer == "All good."
    assert "error" not in types(events) and len(fake.calls) == 2


async def test_transient_failure_gives_up_after_the_retries(orch, session, no_retry_wait):
    fake = FakeAdapter([ProviderUnavailable("overloaded", provider="fake")] * 3)
    events = await collect(orch, session, "q", fake)
    assert types(events) == ["model", "error"] and events[-1].user_action == "retry"
    assert len(fake.calls) == 3 and session.history == []


async def test_non_transient_failure_is_not_retried(orch, session, no_retry_wait):
    fake = FakeAdapter([RateLimitError("limit", provider="fake"), [text("never"), end()]])
    events = await collect(orch, session, "q", fake)
    assert types(events) == ["model", "error"] and len(fake.calls) == 1


class _FailsMidStream(FakeAdapter):
    async def stream(self, **kw):
        self.calls.append(kw)
        yield text("Partial ")
        raise ProviderUnavailable("connection dropped", provider="fake")


async def test_no_retry_once_text_has_streamed(orch, session, no_retry_wait):
    fake = _FailsMidStream([])
    events = await collect(orch, session, "q", fake)
    assert types(events) == ["model", "text_delta", "error"] and len(fake.calls) == 1


# --- Independent read-only calls in one turn run concurrently ---


class _ReadTool(Tool):
    """Stands in for a read-only tool; every call waits at a shared barrier, so a sequential run would hang."""

    description = "test"

    class Input(BaseModel):
        purpose: str = ""
        n: int = 0

    def __init__(self, name: str, barrier: asyncio.Barrier | None = None) -> None:
        self.name, self.barrier, self.log = name, barrier, []

    async def run(self, args, ctx):
        self.log.append(("start", args.n))
        if self.barrier is not None:
            await asyncio.wait_for(self.barrier.wait(), timeout=2)
        self.log.append(("end", args.n))
        return ToolOutput(summary=f"result {args.n}")


async def test_read_only_calls_in_one_turn_run_together_and_report_in_order(settings, session):
    sql = _ReadTool("run_sql", asyncio.Barrier(2))
    profile = _ReadTool("profile_dataset", asyncio.Barrier(1))
    orch = Orchestrator(ToolRegistry([sql, profile]), Verifier(settings), settings)
    fake = FakeAdapter([
        [call("a", "run_sql", {"n": 1}), call("b", "profile_dataset", {"n": 2}), call("c", "run_sql", {"n": 3}),
         end("tool_use")],
        [text("Done."), end()],
    ])
    events = await collect(orch, session, "q", fake)
    steps = [(e.type, e.step_id) for e in events if e.type in ("step_start", "step_output")]
    qid = events[0].question_id
    assert steps == [("step_start", f"{qid}-1"), ("step_start", f"{qid}-2"), ("step_start", f"{qid}-3"),
                     ("step_output", f"{qid}-1"), ("step_output", f"{qid}-2"), ("step_output", f"{qid}-3")]
    assert sql.log[:2] == [("start", 1), ("start", 3)]  # the second SQL call started before the first finished
    results = [p for p in fake.calls[1]["messages"][-1].parts if isinstance(p, ToolResultPart)]
    assert [(r.tool_call_id, r.content) for r in results] == [("a", "result 1"), ("b", "result 2"),
                                                              ("c", "result 3")]
    assert [s.tool for s in session.questions[0].steps] == ["run_sql", "profile_dataset", "run_sql"]


async def test_parallel_turn_respects_the_step_limit(settings, session):
    settings.max_agent_steps = 2
    sql = _ReadTool("run_sql", asyncio.Barrier(2))
    orch = Orchestrator(ToolRegistry([sql]), Verifier(settings), settings)
    fake = FakeAdapter([
        [call("a", "run_sql", {"n": 1}), call("b", "run_sql", {"n": 2}), call("c", "run_sql", {"n": 3}),
         end("tool_use")],
        [text("Done."), end()],
    ])
    events = await collect(orch, session, "q", fake)
    assert types(events).count("step_start") == 2
    results = [p for p in fake.calls[1]["messages"][-1].parts if isinstance(p, ToolResultPart)]
    assert [r.content for r in results] == ["result 1", "result 2", "Not run: step limit reached."]


async def test_a_turn_with_any_other_tool_stays_sequential(settings, session):
    sql, py = _ReadTool("run_sql"), _ReadTool("run_python")
    orch = Orchestrator(ToolRegistry([sql, py]), Verifier(settings), settings)
    fake = FakeAdapter([
        [call("a", "run_sql", {"n": 1}), call("b", "run_python", {"n": 2}), end("tool_use")],
        [text("Done."), end()],
    ])
    events = await collect(orch, session, "q", fake)
    assert [e.type for e in events if e.type.startswith("step_")] == [
        "step_start", "step_output", "step_start", "step_output"]


# --- Follow-ups may reuse numbers established earlier in the conversation ---


async def test_follow_up_reusing_earlier_numbers_is_grounded(orch, session):
    q = {**Q_SQL, "query": "select 4242 as n from orders limit 1"}
    first = FakeAdapter([[call("c1", "run_sql", q), end("tool_use")], [text("There are 4,242 orders."), end()]])
    events = await collect(orch, session, "How many?", first)
    assert next(e for e in events if e.type == "verification").status == "verified"
    second = FakeAdapter([[text("As found earlier, 4,242 orders; 4,242 was the total."), end()]])
    events = await collect(orch, session, "Remind me?", second)
    assert next(e for e in events if e.type == "verification").status == "verified"


async def test_business_context_reaches_the_prompt_and_the_reviewer(orch, session):
    from adsci.context.models import MetricDef, VerifiedAnswer, WorkspaceContext

    session.context = WorkspaceContext(
        rules=["Exclude cancelled orders."],
        metrics=[MetricDef(name="Net revenue", definition="Revenue minus refunds.")],
        verified=[VerifiedAnswer(question="Revenue by region?", answer="West had 98765 in revenue.")],
    )
    fake = FakeAdapter([
        [text("Plan: look up the definition."), call("c1", "search_context", {"query": "revenue region"}),
         end("tool_use")],
        [text("West had 98765 in revenue."), end()],
        [text("West led on revenue."), end()],  # the revision
    ], json_responses=[{"issues": []}, {"issues": []}])
    events = await collect(orch, session, "Revenue by region?", fake)
    system = fake.calls[0]["system"]
    assert "Business context (from the user)" in system and "Net revenue: Revenue minus refunds." in system
    assert "search_context" in {t.name for t in fake.calls[0]["tools"]}
    step = next(e for e in events if e.type == "step_output")
    assert not step.is_error
    # The number came only from a stored verified answer, so it is not grounded by today's results: a revision
    # is requested for it.
    streams = [c for c in fake.calls if "messages" in c]
    revision_request = streams[2]["messages"][-1].parts[0].text
    assert "The number 98765 does not appear" in revision_request
    assert next(e for e in events if e.type == "verification").status == "verified"
    critic = next(c for c in fake.calls if "prompt" in c)
    assert "Business definitions and rules the user set" in critic["prompt"]
    assert "Metric Net revenue" in critic["prompt"]


async def test_no_context_keeps_the_prompt_unchanged(orch, session):
    fake = FakeAdapter([[text("ok"), end()]])
    await collect(orch, session, "q", fake)
    assert "Business context" not in fake.calls[0]["system"]
