import json

import nbformat

from adsci.kernel.manager import PlotlyOutput, TableOutput, TextOutput
from adsci.kernel.notebook import NotebookRecorder


def test_notebook_roundtrip_and_no_secrets():
    rec = NotebookRecorder(session_id="abc", base_url="http://127.0.0.1:8000", token="tok", sources=["files", "shop"])
    rec.add_markdown("## Question\nWhich region sells most?")
    rec.add_sql("select region, sum(revenue) from orders group by 1", "files",
                [TableOutput(columns=["region", "sum"], rows=[["West", 1.0]], total_rows=1)])
    rec.add_python("print(1)", [TextOutput(text="1\n"), PlotlyOutput(figure={"data": [], "layout": {}})])
    raw = rec.to_ipynb()
    nb = nbformat.reads(raw, as_version=4)
    nbformat.validate(nb)
    sources = [c.source for c in nb.cells]
    assert any("sql('select region" in s and "source='files'" in s for s in sources)
    assert "hunter2" not in raw
    assert json.loads(raw)["metadata"]["adsci"]["sources"] == ["files", "shop"]


def test_live_setup_reads_the_token_from_the_environment():
    rec = NotebookRecorder(session_id="abc", base_url="http://127.0.0.1:8000", token="s3cret-live-token")
    raw = rec.to_ipynb()
    assert "s3cret-live-token" not in raw
    nb = nbformat.reads(raw, as_version=4)
    setup = next(c.source for c in nb.cells if "make_sql_client" in c.source)
    assert 'os.environ["ADSCI_TOKEN"]' in setup and "ADSCI_BASE_URL" in setup
    assert nb.cells[0].cell_type == "markdown" and "ADSCI_TOKEN" in nb.cells[0].source


def test_portable_notebook_runs_sql_from_embedded_results():
    rec = NotebookRecorder(session_id="abc", base_url="http://127.0.0.1:8000", token="tok", portable=True)
    query = "select region, n from t"
    rec.embed_result(query, "files", "region,n\nWest,3\nEast,1\n")
    rec.add_sql(query, "files", [])
    raw = rec.to_ipynb()
    assert "tok" not in raw.replace("tokens", "")
    nb = nbformat.reads(raw, as_version=4)
    nbformat.validate(nb)
    assert nb.metadata["adsci"]["portable"] is True
    assert not any("make_sql_client" in c.source for c in nb.cells)
    # Run the setup, embedded-data and SQL cells as the notebook would (without Apollo's display helpers).
    code = [c.source for c in nb.cells if c.cell_type == "code"]
    ns: dict = {}
    exec("\n".join(code[:2]), ns)  # noqa: S102
    exec(code[2].replace("\ndf", "\n"), ns)  # noqa: S102
    assert ns["df"].to_dict("list") == {"region": ["West", "East"], "n": [3, 1]}
    import pytest

    with pytest.raises(KeyError, match="No embedded result"):
        ns["sql"]("select 1")


def test_generated_cells_are_valid_python_for_awkward_sql():
    import ast

    from adsci.data.base import DataRef
    from adsci.tools.analytic_base import notebook_code
    from adsci.tools.chart_tool import CreateChartInput, chart_code

    tricky = 'select "Region", count(*) from t where name ~ \'\\d+\' group by "Region"'
    rec = NotebookRecorder(session_id="abc", base_url="http://127.0.0.1:8000", token="tok")
    rec.add_sql(tricky, "files", [])
    ast.parse(rec.cells[-1].source)
    ast.parse(notebook_code(DataRef(source="files", sql=tricky), "profile_frame(df)"))
    args = CreateChartInput(data=DataRef(source="files", sql=tricky), kind="bar", x="Region", title="It's \"quoted\"")
    ast.parse(chart_code(args))
