import json

import pandas as pd
import pytest

from adsci.briefing import TableFrame, plan_findings
from adsci.briefing.wording import reword
from adsci.llm.base import ProviderUnavailable


@pytest.fixture(scope="module")
def findings(sample):
    def t(n):
        return TableFrame("files", n, pd.read_csv(sample.dir / f"{n}.csv"), 0)

    return plan_findings([t("orders"), t("customers"), t("experiment")])


def by_kind(fs, k):
    return [f for f in fs if f.kind == k]


async def test_reword_ungrounded_falls_back(findings, fake_adapter_returning):
    tmpl = {f.id: (f.title, f.text) for f in findings}
    adapter, model = fake_adapter_returning(json.dumps({"headline": "Revenue grew 40% in 2025.",
        "findings": {findings[0].id: {"title": "Sales jumped 99%.", "text": "Wow."}}}))
    h, worded, used = await reword(findings, findings[0].title, adapter, model)
    assert h == findings[0].title and worded[findings[0].id] == tmpl[findings[0].id]
    assert worded == tmpl and used is False


async def test_reword_grounded_is_kept(findings, fake_adapter_returning):
    # The observed lift is 0.96 points ("1.0 points"); 1.5 is the planted true lift, which is not in the facts.
    f = by_kind(findings, "ab_test")[0]
    adapter, model = fake_adapter_returning(json.dumps({"headline": findings[0].title,
        "findings": {f.id: {"title": "B converts 1.0 points better.", "text": f.text}}}))
    _, worded, used = await reword(findings, findings[0].title, adapter, model)
    assert worded[f.id][0] == "B converts 1.0 points better." and used
    others = [g for g in findings if g.id != f.id]
    assert all(worded[g.id] == (g.title, g.text) for g in others)


async def test_reword_number_not_in_the_facts_is_rejected(findings, fake_adapter_returning):
    f = by_kind(findings, "ab_test")[0]
    adapter, model = fake_adapter_returning(json.dumps({"headline": findings[0].title,
        "findings": {f.id: {"title": "B converts 1.5 points better.", "text": f.text}}}))
    _, worded, used = await reword(findings, findings[0].title, adapter, model)
    assert worded[f.id] == (f.title, f.text) and used is False


async def test_reword_sends_facts_once_and_asks_for_strict_json(findings, fake_adapter_returning):
    adapter, model = fake_adapter_returning(json.dumps({"headline": "h", "findings": {}}))
    await reword(findings, "h", adapter, model)
    [call] = adapter.calls
    facts = json.loads(call["prompt"][call["prompt"].index("{"):])
    assert [x["id"] for x in facts["findings"]] == [f.id for f in findings]
    assert "metrics" in facts["findings"][0] and "chart" not in facts["findings"][0]
    schema = call["schema"]
    assert schema["required"] == ["headline", "findings"] and schema["additionalProperties"] is False
    assert set(schema["properties"]["findings"]["properties"]) == {f.id for f in findings}


async def test_reword_garbage_json(findings, fake_adapter_returning):
    _, _, used = await reword(findings, "h", *fake_adapter_returning("not json"))
    assert used is False


async def test_reword_wrong_shape_and_errors_keep_templates(findings, fake_adapter_returning):
    tmpl = {f.id: (f.title, f.text) for f in findings}
    for text in ('["a list"]', '{"headline": 3, "findings": []}', '{"findings": {"x": "y"}}'):
        h, worded, used = await reword(findings, "h", *fake_adapter_returning(text))
        assert (h, worded, used) == ("h", tmpl, False)

    class Down:
        async def complete_json(self, **kw):
            raise ProviderUnavailable("down", "fake")

    _, model = fake_adapter_returning("{}")
    assert await reword(findings, "h", Down(), model) == ("h", tmpl, False)


async def test_reword_no_findings(fake_adapter_returning):
    adapter, model = fake_adapter_returning("{}")
    assert await reword([], "Nothing stands out yet.", adapter, model) == ("Nothing stands out yet.", {}, False)
    assert adapter.calls == []
