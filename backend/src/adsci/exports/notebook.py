"""A runnable notebook rebuilt from a workspace's question records."""

from __future__ import annotations

from datetime import UTC

from adsci.kernel.manager import Output, PlotlyOutput, TableOutput, TextOutput
from adsci.kernel.notebook import PORTABLE_ROW_CAP, NotebookRecorder


def _outputs(blocks: list) -> list[Output]:
    """Tables, text and charts become notebook outputs; other blocks (images, errors, metrics) are skipped."""
    out: list[Output] = []
    for b in blocks:
        b = b if isinstance(b, dict) else b.model_dump()
        t = b.get("type")
        if t == "table":
            out.append(TableOutput(columns=b["columns"], rows=b["rows"], total_rows=b["total_rows"]))
        elif t == "text":
            out.append(TextOutput(text=b["text"]))
        elif t == "chart":
            out.append(PlotlyOutput(figure=b["figure"]))
    return out


def _snapshot_notes(session) -> list[str]:
    """For the setup cell: when each combined dataset's database snapshot was taken (its oldest one)."""
    svc = getattr(session, "combine", None)
    if svc is None:
        return []
    names = {d.slug: d.name for d in svc.list()}
    notes = [f'combined."{slug}" ({names.get(slug, slug)}) reads a database snapshot taken '
             f'{(t.astimezone(UTC) if t.tzinfo else t).strftime("%Y-%m-%d %H:%M UTC")}.'
             for slug, t in sorted(svc.snapshot_times().items())]
    if notes:
        notes.append("Those datasets show the rows of that moment. Refresh them in the app for newer data.")
    return notes


def _recorded_csv(blocks: list) -> tuple[str, bool] | None:
    """The step's own table block as CSV, when re-running the query isn't possible."""
    import pandas as pd

    for b in blocks:
        b = b if isinstance(b, dict) else b.model_dump()
        if b.get("type") == "table":
            rows = b["rows"][:PORTABLE_ROW_CAP]
            return pd.DataFrame(rows, columns=b["columns"]).to_csv(index=False), b["total_rows"] > len(rows)
    return None


def _result_csv(session, query: str, source: str, blocks: list) -> tuple[str, bool] | None:
    """A SQL step's result as CSV (at most PORTABLE_ROW_CAP rows) and whether it was cut short."""
    try:
        df = session.get_source(source).query(query, limit=PORTABLE_ROW_CAP + 1)
    except Exception:  # noqa: BLE001 - a source gone or failing: fall back to what the step recorded
        return _recorded_csv(blocks)
    df.columns = [str(c) for c in df.columns]
    return df.head(PORTABLE_ROW_CAP).to_csv(index=False), len(df) > PORTABLE_ROW_CAP


def build_notebook(session, portable: bool = False) -> str:
    """Replay the workspace's questions: each question and answer as markdown, each step that has code as a cell.

    ``portable`` embeds each SQL step's result so the notebook runs without the server."""
    nb = NotebookRecorder(session.id, session.settings.internal_base_url, session.internal_token,
                          list(session.sources), notes=_snapshot_notes(session), portable=portable)
    for q in session.questions:
        nb.add_markdown(f"## {q.question}")
        for step in q.steps:
            if not step.code:
                continue
            outputs = _outputs(step.blocks)
            if step.language == "sql" and step.source:
                if portable and (found := _result_csv(session, step.code, step.source, step.blocks)):
                    csv, capped = found
                    nb.embed_result(step.code, step.source, csv)
                    if capped:
                        nb.add_markdown(f"_Only the first {PORTABLE_ROW_CAP:,} rows of this result are embedded._")
                nb.add_sql(step.code, step.source, outputs)
            elif step.language == "sql":  # recorded before steps carried their source
                nb.add_markdown(f"```sql\n{step.code}\n```")
            else:
                nb.add_python(step.code, outputs)
        if q.answer:
            nb.add_markdown(q.answer)
    return nb.to_ipynb()
