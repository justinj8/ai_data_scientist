"""Find the parts of a workspace's context that bear on a question, by shared words."""

from __future__ import annotations

import re

from adsci.context.models import WorkspaceContext

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by did do does for from has have how i in is it its last me my of on or our per "
    "show tell than that the their this to was we were what when where which who why with you your".split()
)
MAX_HITS = 8


def _words(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(text.lower()):
        if w in _STOP:
            continue
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)  # "orders" finds "order"
    return out


def _score(query: set[str], text: str) -> float:
    words = _words(text)
    if not words or not query:
        return 0.0
    return len(query & words) / len(query)


def search_context(ctx: WorkspaceContext, query: str) -> dict:
    """The metrics, rules, column notes and verified answers that share words with ``query``, best first.

    An empty query returns everything (up to the hit limit per kind)."""
    q = _words(query)
    every = not q

    def pick(items, text_of):
        scored = [(1.0 if every else _score(q, text_of(i)), n, i) for n, i in enumerate(items)]
        return [i for s, _, i in sorted((t for t in scored if t[0] > 0), key=lambda t: (-t[0], t[1]))][:MAX_HITS]

    return {
        "metrics": pick(ctx.metrics, lambda m: f"{m.name} {m.definition} {m.unit or ''}"),
        "rules": pick(ctx.rules, lambda r: r),
        "columns": pick(ctx.columns, lambda c: f"{c.table} {c.column} {c.description}"),
        "verified": pick(ctx.verified, lambda v: v.question),
    }


def format_hits(hits: dict) -> str:
    """The search result as text for the model."""
    lines: list[str] = []
    if hits["metrics"]:
        lines.append("Metric definitions:")
        for m in hits["metrics"]:
            unit = f" ({m.unit})" if m.unit else ""
            lines.append(f"- {m.name}{unit}: {m.definition}")
            if m.sql:
                lines.append(f"  SQL{f' on source {m.source}' if m.source else ''}: {m.sql}")
    if hits["rules"]:
        lines.append("Rules:")
        lines += [f"- {r}" for r in hits["rules"]]
    if hits["columns"]:
        lines.append("Column notes:")
        lines += [f"- {c.source}.{c.table}.{c.column}: {c.description}" for c in hits["columns"]]
    if hits["verified"]:
        lines.append("Verified answers (the user confirmed these were right when they were given):")
        for v in hits["verified"]:
            lines.append(f"- [{v.id}] Q: {v.question}")
            lines.append(f"  Answer given {v.created_at:%Y-%m-%d}: {v.answer[:1500]}")
            for qy in v.queries:
                kind = "Python" if qy.language == "python" else "Query"
                lines.append(f"  {kind}{f' on source {qy.source}' if qy.source else ''}: {qy.sql}")
    return "\n".join(lines) or "Nothing in the workspace's business context matches that."
