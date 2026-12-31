import json

import nbformat

from adsci.llm.fake import FakeAdapter
from adsci.llm.types import ModelInfo, TextDelta, ToolCallEvent, ToolCallPart, TurnEnd, Usage

from .test_chat_route import SAMPLE, parse_sse

MODEL = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")
U = Usage(input_tokens=1, output_tokens=1)


def _session(client):
    sid = client.post("/api/workspaces").json()["id"]
    with open(SAMPLE / "orders.csv", "rb") as f:
        client.post(f"/api/workspaces/{sid}/files", files={"file": ("orders.csv", f, "text/csv")})
    return sid


def _ask(client, sid):
    fake = FakeAdapter([
        [TextDelta(text="Plan: count"), ToolCallEvent(call=ToolCallPart(id="c", name="run_sql", arguments={
            "source": "files", "query": "select region, count(*) as n from orders group by 1 order by 1",
            "purpose": "count by region"})), TurnEnd(stop_reason="tool_use", usage=U)],
        [TextDelta(text="Orders are spread across 4 regions."), TurnEnd(stop_reason="end_turn", usage=U)],
    ], json_responses=[{"issues": []}])

    async def resolve(key):
        return fake, MODEL

    client.app.state.models.resolve = resolve
    return parse_sse(client.post(f"/api/workspaces/{sid}/ask", json={"question": "How are orders spread by region?"}).text)


def test_overview(client):
    sid = _session(client)
    o = client.get(f"/api/workspaces/{sid}/overview", params={"source": "files", "table": "orders"}).json()
    labels = {m["label"]: m["value"] for m in o["metrics"]}
    assert labels["Rows"] == "71,630" and "Columns" in labels
    assert len(o["distributions"]) >= 1 and o["distributions"][0]["type"] == "chart"
    assert o["correlation"]["type"] == "chart"
    assert client.get(f"/api/workspaces/{sid}/overview", params={"source": "files", "table": "nope"}).status_code == 404


def test_overview_has_preview(client):
    sid = _session(client)
    o = client.get(f"/api/workspaces/{sid}/overview", params={"source": "files", "table": "orders"}).json()
    preview = o["preview"]
    assert len(preview["rows"]) == 200 and "revenue" in preview["columns"]
    assert all(len(r) == len(preview["columns"]) for r in preview["rows"])
    # JSON-safe values: dates as ISO strings, missing values as null.
    row = dict(zip(preview["columns"], preview["rows"][0], strict=True))
    assert row["order_date"].startswith("2023-01-01")


def test_overview_preview_is_json_safe_and_capped():
    import math

    import pandas as pd

    from adsci.app.overview import build_overview

    df = pd.DataFrame({
        "x": [1.5, math.nan] * 150,
        "when": [pd.Timestamp("2024-02-03"), pd.NaT] * 150,
    })
    preview = build_overview(df)["preview"]
    assert preview["columns"] == ["x", "when"] and len(preview["rows"]) == 200
    assert preview["rows"][1] == [None, None]
    assert preview["rows"][0][1].startswith("2024-02-03")
    json.dumps(preview, allow_nan=False)


def test_insights_pin_patch_unpin(client):
    sid = _session(client)
    block = {"type": "text", "text": "West leads", "format": "plain"}
    created = client.post(f"/api/workspaces/{sid}/insights", json={"title": "Finding", "block": block}).json()
    second = client.post(f"/api/workspaces/{sid}/insights", json={"title": "Two", "block": block}).json()
    assert [i["id"] for i in client.get(f"/api/workspaces/{sid}/insights").json()["insights"]] == [created["id"], second["id"]]
    client.patch(f"/api/workspaces/{sid}/insights/{second['id']}", json={"order": 0, "note": "check Q4"})
    items = client.get(f"/api/workspaces/{sid}/insights").json()["insights"]
    assert [i["id"] for i in items] == [second["id"], created["id"]] and items[0]["note"] == "check Q4"
    assert client.delete(f"/api/workspaces/{sid}/insights/{created['id']}").status_code == 204
    assert len(client.get(f"/api/workspaces/{sid}/insights").json()["insights"]) == 1


def test_exports_after_a_question(client):
    sid = _session(client)
    events = _ask(client, sid)
    assert events[-1]["type"] == "done"
    nb_resp = client.get(f"/api/workspaces/{sid}/export/notebook")
    assert "attachment" in nb_resp.headers["content-disposition"]
    nb = nbformat.reads(nb_resp.text, as_version=4)
    nbformat.validate(nb)
    assert any("group by 1" in c.source for c in nb.cells)
    report = client.get(f"/api/workspaces/{sid}/export/report").text
    assert "How are orders spread by region?" in report and "Verified" in report and "```sql" in report
    client.post(f"/api/workspaces/{sid}/insights", json={"title": "Pinned table", "block": {
        "type": "table", "columns": ["a"], "rows": [[1]], "total_rows": 1}})
    assert "Pinned table" in client.get(f"/api/workspaces/{sid}/export/report").text
    assert json.loads(client.get(f"/api/workspaces/{sid}/questions").text)["questions"][0]["answer"].startswith("Orders")


def test_notebook_export_carries_no_token_and_portable_embeds_results(client):
    sid = _session(client)
    _ask(client, sid)
    token = client.app.state.sessions.get(sid).internal_token
    live = client.get(f"/api/workspaces/{sid}/export/notebook").text
    assert token not in live and "ADSCI_TOKEN" in live
    resp = client.get(f"/api/workspaces/{sid}/export/notebook?portable=true")
    assert "attachment" in resp.headers["content-disposition"] and token not in resp.text
    nb = nbformat.reads(resp.text, as_version=4)
    nbformat.validate(nb)
    data = next(c.source for c in nb.cells if c.source.startswith("# The recorded results"))
    assert "group by 1" in data and "region,n" in data


def test_portable_notebook_caps_embedded_rows(client, monkeypatch):
    import pandas as pd

    from adsci.exports import notebook as nb_export

    monkeypatch.setattr(nb_export, "PORTABLE_ROW_CAP", 3)
    sid = _session(client)
    _ask(client, sid)
    s = client.app.state.sessions.get(sid)
    monkeypatch.setattr(type(s.get_source("files")), "query",
                        lambda self, sql, limit=None: pd.DataFrame({"x": range(limit)}))
    raw = nb_export.build_notebook(s, portable=True)
    nb = nbformat.reads(raw, as_version=4)
    assert any("Only the first 3 rows" in c.source for c in nb.cells)
    assert any(r"x\n0\n1\n2\n'" in c.source for c in nb.cells)


def test_html_report_embeds_charts_and_escapes_text(client):
    sid = _session(client)
    _ask(client, sid)
    client.post(f"/api/workspaces/{sid}/insights", json={"title": "<script>alert(1)</script>", "block": {
        "type": "chart", "title": "Bars", "figure": {"data": [{"type": "bar", "x": ["a"], "y": [1]}], "layout": {}}}})
    client.post(f"/api/workspaces/{sid}/insights", json={"title": "Pinned table", "block": {
        "type": "table", "columns": ["a<b"], "rows": [["<i>x</i>"]], "total_rows": 1}})
    resp = client.get(f"/api/workspaces/{sid}/export/report.html")
    assert resp.headers["content-type"].startswith("text/html")
    assert 'filename="ai-data-scientist-report.html"' in resp.headers["content-disposition"]
    body = resp.text
    assert "How are orders spread by region?" in body and "Verified" in body
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "<th>a&lt;b</th>" in body and "<td>&lt;i&gt;x&lt;/i&gt;</td>" in body
    assert "cdn.plot.ly" in body and "Plotly.newPlot" in body


def test_html_report_requires_an_owned_workspace(client):
    assert client.get("/api/workspaces/nope/export/report.html").status_code == 404


def test_report_table_cells_cannot_break_the_table():
    from adsci.exports.report import _table_md

    md = _table_md(["a|b", "c"], [["x|y", "line1\nline2"]], 1)
    assert md.splitlines()[2] == r"| x\|y | line1<br>line2 |"


def test_html_report_neutralizes_script_links():
    from adsci.exports.report import _safe_urls

    out = _safe_urls('<a href="javascript:alert(1)">x</a><a href="JaVa&#x09;script:alert(1)">y</a>'
                     '<img src="data:text/html;base64,AAAA"><a href="https://ok.example/a:b">ok</a>'
                     '<a href="#top">t</a><a href="mailto:a@b.c">m</a>')
    assert 'javascript' not in out.lower() and "data:" not in out
    assert 'href="https://ok.example/a:b"' in out and 'href="#top"' in out and 'href="mailto:a@b.c"' in out


def test_overview_histograms_are_counted_on_the_server():
    import numpy as np
    import pandas as pd

    from adsci.app.overview import build_overview

    rng = np.random.default_rng(0)
    df = pd.DataFrame({"units": rng.integers(1, 6, 60_000), "price": rng.gamma(2.0, 30.0, 60_000)})
    df.loc[::7, "price"] = np.nan
    o = build_overview(df)
    hists = {d["title"]: d["figure"]["data"][0] for d in o["distributions"]}
    units, price = hists["units"], hists["price"]
    # Counts, not 60,000 raw values: the whole overview stays small.
    assert len(json.dumps(o)) < 60_000
    assert units["type"] == "histogram" and units["histfunc"] == "sum"
    assert units["x"] == [1.0, 2.0, 3.0, 4.0, 5.0] and sum(units["y"]) == 60_000  # whole numbers, one bin each
    assert units["xbins"]["size"] == 1.0 and units["xbins"]["start"] == 0.5
    assert sum(price["y"]) == df["price"].notna().sum() and len(price["x"]) <= 40
    bins = price["xbins"]
    assert all(bins["start"] <= x <= bins["end"] for x in price["x"])
