"""The shape of a workspace's business context, with the limits that keep it small enough for a prompt."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

MAX_ABOUT = 4000
MAX_RULES = 50
MAX_RULE = 500
MAX_METRICS = 100
MAX_COLUMNS = 2000
MAX_VERIFIED = 200

Text = Annotated[str, StringConstraints(strip_whitespace=True)]


def _id() -> str:
    return secrets.token_hex(6)


class MetricDef(BaseModel):
    """A named business metric and how to compute it."""

    id: str = Field(default_factory=_id, max_length=40)
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    definition: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    sql: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None
    source: Annotated[str, StringConstraints(max_length=200)] | None = None  # the data source the SQL runs on
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None

    @field_validator("sql", "source", "unit", mode="after")
    @classmethod
    def _blank_is_none(cls, v: str | None) -> str | None:
        return v or None


class ColumnNote(BaseModel):
    """What one column means."""

    source: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    table: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    column: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class VerifiedQuery(BaseModel):
    source: str | None = None
    sql: str  # the step's code: SQL, or Python when ``language`` is python
    language: Literal["sql", "python"] = "sql"


class VerifiedAnswer(BaseModel):
    """An answer the user confirmed is right, kept with the queries that produced it."""

    id: str = Field(default_factory=_id)
    question: str = Field(max_length=8000)
    answer: str = Field(max_length=20_000)
    queries: list[VerifiedQuery] = Field(default_factory=list, max_length=20)
    question_id: str | None = None
    model_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ContextEdit(BaseModel):
    """The parts of the context the user edits directly (verified answers are added from Ask)."""

    about: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_ABOUT)] = ""
    rules: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_RULE)]] = Field(
        default_factory=list, max_length=MAX_RULES)
    metrics: list[MetricDef] = Field(default_factory=list, max_length=MAX_METRICS)
    columns: list[ColumnNote] = Field(default_factory=list, max_length=MAX_COLUMNS)

    @field_validator("rules", mode="after")
    @classmethod
    def _drop_blank_rules(cls, v: list[str]) -> list[str]:
        return [r for r in v if r]

    @field_validator("columns", mode="after")
    @classmethod
    def _one_note_per_column(cls, v: list[ColumnNote]) -> list[ColumnNote]:
        """Blank notes are dropped; a later note for the same column replaces an earlier one."""
        seen: dict[tuple[str, str, str], ColumnNote] = {}
        for n in v:
            if n.description:
                seen[(n.source, n.table, n.column)] = n
        return list(seen.values())

    @field_validator("metrics", mode="after")
    @classmethod
    def _unique_metric_names(cls, v: list[MetricDef]) -> list[MetricDef]:
        names = [m.name.casefold() for m in v]
        dup = next((m.name for m, n in zip(v, names, strict=True) if names.count(n) > 1), None)
        if dup is not None:
            raise ValueError(f"Two metrics are named '{dup}'. Give each metric its own name.")
        return v


class WorkspaceContext(ContextEdit):
    verified: list[VerifiedAnswer] = Field(default_factory=list, max_length=MAX_VERIFIED)
    updated_at: datetime | None = None

    @property
    def empty(self) -> bool:
        return not (self.about or self.rules or self.metrics or self.columns or self.verified)

    def note_for(self, source: str, table: str) -> dict[str, str]:
        """Column -> description for one table."""
        return {n.column: n.description for n in self.columns if n.source == source and n.table == table}
