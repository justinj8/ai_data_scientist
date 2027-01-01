import asyncio
import json

import pytest

from adsci.agent.events import Hypothesis
from adsci.agent.investigate import apply_verdict, parse_hypotheses, step_labels
from adsci.agent.orchestrator import Orchestrator, StepRecord
from adsci.agent.verifier import Verifier
from adsci.llm.base import RateLimitError
from adsci.llm.fake import FakeAdapter
from adsci.llm.types import ModelInfo, TextPart, ToolResultPart
from adsci.tools.base import default_registry

from .conftest import call, end, text

MODEL = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")
SQL = {"source": "files", "query": "select region, count(*) as n from orders group by 1", "purpose": "Orders by region"}
HYPS = {"finding": "Orders fell in the West.", "hypotheses": [
    {"title": "Fewer West customers", "why": "churn", "test": "count customers"},
    {"title": "Smaller baskets", "why": "prices", "test": "average order value"},
    {"title": "Data gap", "why": "missing days", "test": "count days"},
]}


def fenced(obj) -> str:
    return f"```json\n{json.dumps(obj)}\n```"


def last_user_text(messages) -> str:
    return " ".join(p.text for p in messages[-1].parts if isinstance(p, TextPart))


def tool_results_since_prompt(messages) -> int:
    """Tool results after the last plain-text user prompt: how far this branch has got."""
    n = 0
    for m in reversed(messages):
        if m.role == "user" and any(isinstance(p, TextPart) for p in m.parts) and not any(
                isinstance(p, ToolResultPart) for p in m.parts):
            break
        n += sum(isinstance(p, ToolResultPart) for p in m.parts)
    return n


def script(verdicts=None, fail=None):
    verdicts = verdicts or {"H1": "supported", "H2": "rejected", "H3": "inconclusive"}

    def turn(messages):
        prompt = next(" ".join(p.text for p in m.parts if isinstance(p, TextPart)) for m in reversed(messages)
                      if m.role == "user" and any(isinstance(p, TextPart) for p in m.parts))
        done = tool_results_since_prompt(messages)
        if prompt.startswith("Investigate this question"):
            if done == 0:
                return [text("Plan:\n1. Scope it."), call("s1", "run_sql", SQL), end("tool_use")]
            return [text("Scoped.\n" + fenced(HYPS)), end()]
        if prompt.startswith("Now test one hypothesis"):
            hid = prompt.split(":", 1)[1].split(":", 1)[0].strip()
            if fail == hid:
                return RateLimitError("rate limit", provider="fake")
            if done == 0:
                return [call(f"{hid}-c", "run_sql", {**SQL, "purpose": f"Check {hid}"}), end("tool_use")]
            return [text(f"Found it for {hid}.\n" + fenced(
                {"verdict": verdicts[hid], "confidence": "high", "impact": "most of it", "summary": f"{hid} summary"})),
                end()]
        if prompt.startswith("Every hypothesis has been tested"):
            return [text("**Fewer West customers explain the drop.**\n\n## Likely causes, ranked\n1. Customers [H1.1]"),
                    end()]
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    return turn


@pytest.fixture
def orch(settings):
    return Orchestrator(default_registry(), Verifier(settings), settings)


async def collect(orch, session, adapter, q="Why did orders fall in the West?"):
    return [e async for e in orch.investigate(session, q, adapter, MODEL)]


async def test_investigation_scopes_tests_each_hypothesis_and_reports(orch, session):
    fake = FakeAdapter(script())
    events = await collect(orch, session, fake)
    types = [e.type for e in events if e.type != "text_delta"]
    assert types[0] == "model" and types[-1] == "done"
    assert types.index("plan") < types.index("investigation") < types.index("answer")
    inv = next(e for e in events if e.type == "investigation")
    assert [h.id for h in inv.hypotheses] == ["H1", "H2", "H3"] and inv.finding == "Orders fell in the West."
    finals = {e.hypothesis.id: e.hypothesis for e in events if e.type == "hypothesis" and e.hypothesis.status == "done"}
    assert finals["H1"].verdict == "supported" and finals["H2"].verdict == "rejected"
    assert finals["H1"].impact == "most of it" and finals["H1"].detail == "Found it for H1."
    starts = [e for e in events if e.type == "step_start"]
    assert {e.hypothesis_id for e in starts} == {"scope", "H1", "H2", "H3"}
    # The report turn sees every verdict and the step labels it may cite.
    report_prompt = last_user_text([c for c in fake.calls if "messages" in c][-1]["messages"])
    assert "[H1.1] Check H1" in report_prompt and "[S1] Orders by region" in report_prompt
    assert "Verdict: rejected" in report_prompt
    rec = session.questions[-1]
    assert rec.mode == "investigate" and rec.answer.startswith("**Fewer West customers")
    assert [s.hypothesis_id for s in rec.steps] == ["scope", "H1", "H2", "H3"]
    assert rec.investigation.hypotheses[0].verdict == "supported"
    assert events[-1].steps == 4
    # The conversation keeps only the question and the report.
    assert [m.role for m in session.history] == ["user", "assistant"]


async def test_a_failed_branch_does_not_end_the_investigation(orch, session):
    events = await collect(orch, session, FakeAdapter(script(fail="H2")))
    assert events[-1].type == "done"
    h2 = [e.hypothesis for e in events if e.type == "hypothesis" and e.hypothesis.id == "H2"][-1]
    assert h2.status == "failed" and "rate limit" in h2.error


async def test_branches_run_side_by_side(settings, session):
    settings.investigate_parallel = 3
    orch = Orchestrator(default_registry(), Verifier(settings), settings)
    running = 0
    peak = 0
    inner = script()

    class Slow(FakeAdapter):
        async def stream(self, **kw):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            try:
                async for ev in super().stream(**kw):
                    yield ev
            finally:
                running -= 1

    await collect(orch, session, Slow(inner))
    assert peak >= 2


async def test_no_json_falls_back_to_the_question(orch, session):
    finding, hyps = parse_hypotheses("I could not work out hypotheses.", "Why did X fall?", 5)
    assert [h.title for h in hyps] == ["Why did X fall?"] and finding.startswith("I could not")


def test_parse_hypotheses_caps_and_reads_bare_json():
    raw = "Here: " + json.dumps({"finding": "f", "hypotheses": [{"title": f"t{i}"} for i in range(9)]})
    finding, hyps = parse_hypotheses(raw, "q", 4)
    assert finding == "f" and [h.id for h in hyps] == ["H1", "H2", "H3", "H4"]


def test_verdict_is_normalised():
    h = Hypothesis(id="H1", title="t")
    apply_verdict(h, "Write-up.\n" + fenced({"verdict": "Maybe", "confidence": "HIGH", "summary": "s"}))
    assert h.verdict == "inconclusive" and h.confidence == "high" and h.detail == "Write-up."
    h2 = Hypothesis(id="H2", title="t")
    apply_verdict(h2, "No verdict block at all.")
    assert h2.verdict == "inconclusive" and h2.summary == "No verdict block at all."


def test_step_labels():
    steps = [StepRecord(step_id=i, tool="run_sql", hypothesis_id=h)
             for i, h in [("a", "scope"), ("b", "H1"), ("c", "H1"), ("d", "H2"), ("e", "report")]]
    assert step_labels(steps) == {"a": "S1", "b": "H1.1", "c": "H1.2", "d": "H2.1", "e": "R1"}


def test_ask_route_accepts_investigate_mode():
    from adsci.app.routes.chat import AskBody

    assert AskBody(question="why?", mode="investigate").mode == "investigate"
    assert AskBody(question="why?").mode == "ask"
