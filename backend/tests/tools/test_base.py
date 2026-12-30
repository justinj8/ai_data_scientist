import numpy as np
import pandas as pd
from pydantic import BaseModel

from adsci.tools.base import Tool, ToolOutput, ToolRegistry, summarize_frame


class EchoInput(BaseModel):
    text: str
    times: int


class Echo(Tool):
    name = "echo"
    description = "Echo text."
    Input = EchoInput

    async def run(self, args, ctx):
        return ToolOutput(summary=args.text * args.times)


class Boom(Tool):
    name = "boom"
    description = "Always fails."
    Input = EchoInput

    async def run(self, args, ctx):
        raise RuntimeError("kaboom")


async def test_registry_validation_error_names_fields(ctx):
    reg = ToolRegistry([Echo()])
    out = await reg.execute("echo", {"text": "a"}, ctx)
    assert out.is_error and "times" in out.summary


async def test_registry_unknown_tool(ctx):
    out = await ToolRegistry([Echo()]).execute("nope", {}, ctx)
    assert out.is_error and "echo" in out.summary


async def test_registry_exception_becomes_error_output(ctx):
    out = await ToolRegistry([Boom()]).execute("boom", {"text": "a", "times": 1}, ctx)
    assert out.is_error and "kaboom" in out.summary


async def test_registry_success_and_specs(ctx):
    reg = ToolRegistry([Echo()])
    assert (await reg.execute("echo", {"text": "ab", "times": 2}, ctx)).summary == "abab"
    [spec] = reg.specs()
    assert spec.name == "echo" and spec.parameters["required"] == ["text", "times"]


def test_summarize_huge_frame_stays_small():
    df = pd.DataFrame(np.random.default_rng(0).normal(size=(100_000, 300)), columns=[f"c{i}" for i in range(300)])
    text = summarize_frame(df)
    assert len(text) < 4000 and "100000 rows" in text and "300 columns" in text


def test_summarize_small_frame_lists_rows():
    text = summarize_frame(pd.DataFrame({"region": ["West", "East"], "aov": [80.5, 70.25]}))
    assert "West" in text and "80.5" in text


async def test_invalid_json_arguments_become_a_correctable_error(settings):
    from adsci.llm.openai_adapter import _parse_arguments
    from adsci.tools.base import ToolContext, default_registry

    args = _parse_arguments('{"source": "files", "query": "select')
    out = await default_registry().execute("run_sql", args, ToolContext(session=None, settings=settings))
    assert out.is_error and "not valid JSON" in out.summary
    assert _parse_arguments('{"a": 1}') == {"a": 1} and _parse_arguments(None) == {}


async def test_load_samples_a_large_result_at_random(ctx, settings):
    from adsci.data.base import DataRef

    settings.analysis_row_limit = 1_000
    df, warns = await ctx.load(DataRef(source="files", sql="SELECT * FROM orders ORDER BY order_date;"))
    assert len(df) == 1_000
    assert warns == ["Analysed a random sample of 1,000 rows (the query returned more than 1,000)."]
    first = await ctx.query("files", "SELECT * FROM orders ORDER BY order_date", 1_000)
    assert df["order_date"].max() > first["order_date"].max()  # not just the earliest orders


async def test_load_keeps_a_result_under_the_limit(ctx, settings):
    from adsci.data.base import DataRef

    settings.analysis_row_limit = 1_000
    df, warns = await ctx.load(DataRef(source="files", sql="SELECT * FROM orders LIMIT 999"))
    assert len(df) == 999 and warns == []


async def test_load_falls_back_to_the_first_rows_when_sampling_fails(ctx, settings, monkeypatch):
    import adsci.tools.base as base_mod
    from adsci.data.base import DataRef

    def broken(*a, **k):
        raise ValueError("no random here")

    monkeypatch.setattr(base_mod, "random_sample_sql", broken)
    settings.analysis_row_limit = 1_000
    df, warns = await ctx.load(DataRef(source="files", sql="SELECT * FROM orders"))
    assert len(df) == 1_000 and "truncated at 1,000 rows" in warns[0]
