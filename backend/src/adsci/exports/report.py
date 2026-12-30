"""A Markdown (or HTML) report of a session: questions, answers, verification, code and pinned insights."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime


def _cell(v) -> str:
    """A value that can't break the table: a ``|`` would start a new column and a newline a new row."""
    if v is None:
        return ""
    return str(v).replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")


def _table_md(columns: list, rows: list, total: int, limit: int = 20) -> str:
    head = "| " + " | ".join(_cell(c) for c in columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    body = ["| " + " | ".join(_cell(v) for v in r) + " |" for r in rows[:limit]]
    more = [f"\n_{total - limit} more rows not shown._"] if total > limit else []
    return "\n".join([head, sep, *body, *more])


def block_md(block: dict) -> str:
    t = block.get("type")
    if t == "table":
        return _table_md(block["columns"], block["rows"], block.get("total_rows", len(block["rows"])))
    if t == "text":
        return block["text"] if block.get("format") == "markdown" else f"```\n{block['text']}\n```"
    if t == "metrics":
        return "\n".join(f"- **{m['label']}:** {m['value']}" + (f" ({m['detail']})" if m.get("detail") else "")
                         for m in block["items"])
    if t == "chart":
        return f"_Chart: {block.get('title') or 'untitled'} (interactive in the app)._"
    if t == "error":
        return f"> Error: {block['message']}"
    return ""


def build_report(session) -> str:
    out = ["# Apollo report", f"_Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC._", ""]
    out.append("**Data sources:** " + (", ".join(f"`{n}` ({s.dialect})" for n, s in session.sources.items()) or "none"))
    for q in session.questions:
        out += ["", f"## {q.question}", f"_Model: {q.model_id}_", ""]
        v = q.verification
        if v is not None and v.status == "verified":
            out.append("✅ **Verified**: every number in the answer was found in the analysis results.")
        elif v is not None:
            problems = [f"number {n} not found in results" for n in v.ungrounded] + v.issues
            out.append("⚠️ **Needs review**: " + "; ".join(problems))
        out += ["", q.answer, "", "<details><summary>Analysis steps</summary>", ""]
        if q.plan:
            out += [q.plan, ""]
        for i, s in enumerate(q.steps, start=1):
            out.append(f"**Step {i}: {s.tool}**" + (f" — {s.purpose}" if s.purpose else ""))
            if s.code:
                out += [f"```{s.language or ''}", s.code, "```"]
            for b in s.blocks:
                md = block_md(b)
                if md:
                    out += [md, ""]
        out += ["</details>"]
    if session.insights:
        out += ["", "## Pinned insights"]
        for ins in sorted(session.insights, key=lambda i: i.order):
            out += ["", f"### {ins.title}", block_md(ins.block.model_dump())]
            if ins.note:
                out += ["", f"_Note: {ins.note}_"]
    return "\n".join(out) + "\n"


# --- HTML report: the same content, with charts embedded as interactive Plotly figures. ---

_HTML_STYLE = """
body{font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:960px;margin:2rem auto;
padding:0 1rem;color:#1d1d1f}
table{border-collapse:collapse;margin:.75rem 0;font-size:13px}th,td{border:1px solid #d2d2d7;padding:4px 8px;
text-align:left;vertical-align:top}th{background:#f5f5f7}pre{background:#f5f5f7;padding:.75rem;overflow:auto}
.ok{color:#1a7f37}.warn{color:#9a6700}.muted{color:#6e6e73}blockquote{color:#b42318;margin:.5rem 0}
"""


def _md_html(text: str) -> str:
    """Answer markdown as HTML: through the ``markdown`` package when installed, else escaped paragraphs."""
    try:
        import markdown  # type: ignore[import-not-found]
    except ImportError:
        return "\n".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>"
                         for p in text.replace("\r\n", "\n").split("\n\n") if p.strip())
    return _safe_urls(markdown.markdown(html.escape(text), extensions=["tables", "fenced_code"]))


_URL_ATTR = re.compile(r'\b(href|src)\s*=\s*"([^"]*)"', re.IGNORECASE)
_SAFE_SCHEMES = ("http:", "https:", "mailto:")


def _safe_urls(fragment: str) -> str:
    """Neutralize link and image URLs that could run code (``javascript:``, ``data:``, ``vbscript:``...).

    Escaping the text first stops raw HTML, but Markdown still turns ``[x](javascript:...)`` into a live link,
    and answer text can carry values copied from the analysed data. Only web and mail links, and links without
    a scheme (relative paths, ``#anchors``), are kept.
    """
    def fix(m: re.Match) -> str:
        url = "".join(ch for ch in html.unescape(m.group(2)) if ch.isprintable() and not ch.isspace()).lower()
        scheme = url.split("/", 1)[0]
        ok = ":" not in scheme or url.startswith(_SAFE_SCHEMES)
        return m.group(0) if ok else f'{m.group(1)}="#"'

    return _URL_ATTR.sub(fix, fragment)


def _table_html(columns: list, rows: list, total: int, limit: int = 20) -> str:
    def cell(v) -> str:
        return "" if v is None else html.escape(str(v))

    head = "<tr>" + "".join(f"<th>{cell(c)}</th>" for c in columns) + "</tr>"
    body = "".join("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in r) + "</tr>" for r in rows[:limit])
    more = f'<p class="muted"><em>{total - limit} more rows not shown.</em></p>' if total > limit else ""
    return f"<table><thead>{head}</thead><tbody>{body}</tbody></table>{more}"


def _chart_html(block: dict) -> str:
    title = html.escape(block.get("title") or "untitled")
    try:
        import plotly.graph_objects as go
        import plotly.io as pio

        return pio.to_html(go.Figure(block["figure"]), include_plotlyjs="cdn", full_html=False)
    except Exception:  # noqa: BLE001 - a figure plotly can't rebuild still gets a placeholder
        return f'<p class="muted"><em>Chart: {title} (could not be rendered).</em></p>'


def block_html(block: dict) -> str:
    t = block.get("type")
    if t == "table":
        return _table_html(block["columns"], block["rows"], block.get("total_rows", len(block["rows"])))
    if t == "text":
        if block.get("format") == "markdown":
            return _md_html(block["text"])
        return f"<pre>{html.escape(block['text'])}</pre>"
    if t == "metrics":
        items = "".join(
            f"<li><strong>{html.escape(str(m['label']))}:</strong> {html.escape(str(m['value']))}"
            + (f" ({html.escape(str(m['detail']))})" if m.get("detail") else "") + "</li>"
            for m in block["items"])
        return f"<ul>{items}</ul>"
    if t == "chart":
        return _chart_html(block)
    if t == "error":
        return f"<blockquote>Error: {html.escape(str(block['message']))}</blockquote>"
    return ""


def build_html_report(session) -> str:
    e = html.escape
    out = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           f"<title>Apollo report</title><style>{_HTML_STYLE}</style></head><body>",
           "<h1>Apollo report</h1>", f'<p class="muted"><em>Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC.</em></p>']
    srcs = ", ".join(f"<code>{e(n)}</code> ({e(str(s.dialect))})" for n, s in session.sources.items()) or "none"
    out.append(f"<p><strong>Data sources:</strong> {srcs}</p>")
    for q in session.questions:
        out += [f"<h2>{e(q.question)}</h2>", f'<p class="muted"><em>Model: {e(str(q.model_id))}</em></p>']
        v = q.verification
        if v is not None and v.status == "verified":
            out.append('<p class="ok">✅ <strong>Verified</strong>: every number in the answer was found in the '
                       "analysis results.</p>")
        elif v is not None:
            problems = [f"number {n} not found in results" for n in v.ungrounded] + v.issues
            out.append(f'<p class="warn">⚠️ <strong>Needs review</strong>: {e("; ".join(map(str, problems)))}</p>')
        out += [_md_html(q.answer or ""), "<details><summary>Analysis steps</summary>"]
        if q.plan:
            out.append(_md_html(q.plan))
        for i, s in enumerate(q.steps, start=1):
            out.append(f"<p><strong>Step {i}: {e(s.tool)}</strong>" + (f" — {e(s.purpose)}" if s.purpose else "")
                       + "</p>")
            if s.code:
                out.append(f'<pre><code class="language-{e(s.language or "")}">{e(s.code)}</code></pre>')
            out += [h for h in (block_html(b) for b in s.blocks) if h]
        out.append("</details>")
    if session.insights:
        out.append("<h2>Pinned insights</h2>")
        for ins in sorted(session.insights, key=lambda i: i.order):
            out += [f"<h3>{e(ins.title)}</h3>", block_html(ins.block.model_dump())]
            if ins.note:
                out.append(f'<p class="muted"><em>Note: {e(ins.note)}</em></p>')
    out.append("</body></html>")
    return "\n".join(out) + "\n"
