"""search_context: look up the workspace's business context (metrics, rules, column notes, verified answers)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from adsci.context.models import WorkspaceContext
from adsci.context.search import format_hits, search_context
from adsci.tools.base import TextBlock, Tool, ToolContext, ToolOutput


class SearchContextInput(BaseModel):
    query: str = Field(description="Words to look for: a metric name, a column, or the question itself. "
                                   "Empty returns everything.")
    purpose: str = Field(default="", description="One short sentence: what you are looking up.")


class SearchContextTool(Tool):
    name = "search_context"
    description = (
        "Search the business context the user wrote for this workspace: metric definitions (with their SQL), "
        "rules, column notes and verified answers (with the queries that produced them). Use it before computing "
        "a business metric and when a question resembles a verified answer."
    )
    Input = SearchContextInput

    async def run(self, args: SearchContextInput, ctx: ToolContext) -> ToolOutput:
        context: WorkspaceContext = getattr(ctx.session, "context", None) or WorkspaceContext()
        hits = search_context(context, args.query)
        text = format_hits(hits)
        found = sum(len(v) for v in hits.values())
        names = [m.name for m in hits["metrics"]] + [f"verified answer {v.id}" for v in hits["verified"]]
        lead = f"Found {found} item(s) in the business context" + (f": {', '.join(names)}." if names else ".")
        return ToolOutput(
            summary=f"{lead}\n{text}",
            ui=[TextBlock(text=f"{lead}\n\n{text}", format="plain")],
            # Numbers in a verified answer were true when it was given: they must not ground today's answer.
            grounds=False,
        )
