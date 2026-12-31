import pytest

from adsci.agent.orchestrator import Orchestrator
from adsci.agent.verifier import CLIP_MARKER, Verifier, clip, evidence_prompt, extract_numbers, ground
from adsci.llm.fake import FakeAdapter
from adsci.llm.types import ModelInfo
from adsci.tools.base import ToolOutput, default_registry

from .conftest import call, end, text

MODEL = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")


@pytest.mark.parametrize("raw,value,pct", [
    ("Revenue was 1,234.5 dollars", 1234.5, False),
    ("a change of -3.2 points", -3.2, False),
    ("churn is 12% overall", 12.0, True),
    ("sales hit $3.4M", 3_400_000.0, False),
    ("about 1.2k orders", 1200.0, False),
    ("2.5 billion rows", 2_500_000_000.0, False),
    ("p = 0.031", 0.031, False),
])
def test_extract_numbers(raw, value, pct):
    [m] = extract_numbers(raw)
    assert m.value == pytest.approx(value) and m.is_percent is pct


def test_extract_ignores_dates_years_and_list_markers():
    text = "1. On 2025-02-10 revenue spiked.\n2. In 2024 it grew.\n- Q4 was strong."
    assert extract_numbers(text) == []  # "Q4" is a label, not a statistic


@pytest.mark.parametrize("answer,evidence,grounded", [
    ("Revenue grew 8.3%.", ["growth 0.0831"], True),
    ("West AOV is 12.4% higher.", ["ratio=1.1238"], True),
    ("Churn is 31%.", ["churn_rate 0.2"], False),
    ("The top 3 regions", ["nothing"], True),        # small integers are exempt
    ("Total was $4.66M.", ["total 4658795.4"], True),
    ("Mean spend is 61.7", ["mean=61.73"], True),
    ("Mean spend is 61.9", ["mean=61.73"], False),
    ("It fell 3.2%.", ["change -0.032"], True),
])
def test_ground(answer, evidence, grounded):
    assert (ground(answer, evidence, "question?") == []) is grounded


def test_numbers_in_question_are_exempt():
    assert ground("Over 30 days revenue rises.", [], "Forecast the next 30 days") == []


async def test_verifier_combines_grounding_and_critic(settings):
    v = Verifier(settings)
    outs = [ToolOutput(summary="churn_rate 0.2", data={"rate": 0.2})]
    fake = FakeAdapter([], json_responses=[{"issues": ["Claims causation from observational data."]}])
    r = await v.verify("q", "Churn is 20%. Tickets cause churn; churn is 31%.", outs, fake, MODEL)
    assert r.status == "warnings" and r.ungrounded == ["31%"] and r.issues == ["Claims causation from observational data."]
    assert "churn_rate 0.2" in fake.calls[-1]["prompt"]


async def test_critic_failure_is_a_note_not_a_warning(settings):
    class Failing(FakeAdapter):
        async def complete_json(self, **kw):
            raise RuntimeError("down")

    r = await Verifier(settings).verify("q", "Churn is 20%.", [ToolOutput(summary="0.2")], Failing([]), MODEL)
    assert r.status == "verified" and r.notes == ["The reviewer model was unavailable; only numbers were checked."]


async def test_orchestrator_revises_ungrounded_answer(settings, session):
    orch = Orchestrator(default_registry(), Verifier(settings), settings)
    q = {"source": "files", "query": "select count(*) as n from orders", "purpose": "count"}
    fake = FakeAdapter([
        [text("Plan: count"), call("c1", "run_sql", q), end("tool_use")],
        [text("There are 99,999 orders."), end()],
        [text("There are 71,630 orders."), end()],
    ], json_responses=[{"issues": []}, {"issues": []}])
    events = [e async for e in orch.run(session, "How many orders?", fake, MODEL)]
    answers = [e for e in events if e.type == "answer"]
    assert [a.revised for a in answers] == [False, True] and answers[-1].text == "There are 71,630 orders."
    streams = [c for c in fake.calls if "messages" in c]  # calls also records critic requests
    revision_prompt = streams[2]["messages"][-1].parts[0].text
    assert "99,999" in revision_prompt
    v = next(e for e in events if e.type == "verification")
    assert v.status == "verified" and session.questions[-1].verification.status == "verified"


async def test_failed_revision_keeps_the_first_answer(settings, session, monkeypatch):
    """A provider error during revision must not discard the answer the user already saw."""
    from adsci.agent import orchestrator
    from adsci.llm.base import ProviderUnavailable

    monkeypatch.setattr(orchestrator, "RETRY_DELAYS", (0.0, 0.0))
    orch = Orchestrator(default_registry(), Verifier(settings), settings)
    q = {"source": "files", "query": "select count(*) as n from orders", "purpose": "count"}
    fake = FakeAdapter([
        [text("Plan: count"), call("c1", "run_sql", q), end("tool_use")],
        [text("There are 99,999 orders."), end()],
        *[ProviderUnavailable("Anthropic is overloaded right now", provider="anthropic")] * 3,  # 1 + 2 retries
    ], json_responses=[{"issues": []}])
    events = [e async for e in orch.run(session, "How many orders?", fake, MODEL)]
    assert "error" not in [e.type for e in events]
    assert events[-1].type == "done" and events[-1].answer == "There are 99,999 orders."
    v = next(e for e in events if e.type == "verification")
    assert v.status == "warnings" and any("revision could not run" in n for n in v.notes)
    # History is rolled back to before the revision request, so it stays valid for the next question.
    assert session.history[-1].role == "assistant" and session.history[-1].text == "There are 99,999 orders."
    assert session.questions[-1].answer == "There are 99,999 orders."


def test_clip_keeps_head_and_tail():
    t = "HEAD" + "x" * 5000 + "TAIL"
    c = clip(t, 900)
    assert c.startswith("HEAD") and c.endswith("TAIL") and CLIP_MARKER in c and len(c) <= 900
    assert clip("short", 900) == "short"


def test_evidence_prompt_gives_every_result_a_share():
    summaries = ["A" * 20_000, "late result: total 4242"]
    p = evidence_prompt(summaries, budget=12_000)
    assert "[tool result 2]\nlate result: total 4242" in p  # a huge first result no longer hides the rest
    assert len(p) < 12_000 + 200
    many = evidence_prompt([f"r{i} " + "y" * 3000 + f" end{i}" for i in range(40)], budget=12_000)
    assert all(f"end{i}" in many for i in range(40))  # each keeps at least MIN_RESULT_CHARS, tail included


async def test_critic_sees_clipped_results_and_is_told_so(settings):
    outs = [ToolOutput(summary="A" * 20_000), ToolOutput(summary="churn_rate 0.2")]
    fake = FakeAdapter([], json_responses=[{"issues": []}])
    await Verifier(settings).verify("q", "Churn is 20%.", outs, fake, MODEL)
    assert "churn_rate 0.2" in fake.calls[-1]["prompt"] and CLIP_MARKER in fake.calls[-1]["prompt"]
    assert "clipped" in fake.calls[-1]["system"]


async def test_prior_evidence_grounds_numbers_but_is_not_shown_to_the_critic(settings):
    outs = [ToolOutput(summary="rows 12")]
    fake = FakeAdapter([], json_responses=[{"issues": []}, {"issues": []}])
    v = Verifier(settings)
    without = await v.verify("q", "Revenue was $4.66M.", outs, fake, MODEL)
    assert without.ungrounded == ["$4.66M"]
    with_prior = await v.verify("q", "Revenue was $4.66M.", outs, fake, MODEL,
                                prior_evidence=["total revenue 4658795.4"])
    assert with_prior.status == "verified" and "4658795.4" not in fake.calls[-1]["prompt"]
