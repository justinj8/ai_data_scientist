import pandas as pd
import pytest
from pydantic import ValidationError

from adsci.agent.prompts import CONTEXT_BUDGET, context_section, definitions_text
from adsci.context.draft import draft_descriptions
from adsci.context.models import (
    ColumnNote,
    ContextEdit,
    MetricDef,
    VerifiedAnswer,
    VerifiedQuery,
    WorkspaceContext,
)
from adsci.context.search import format_hits, search_context


def ctx(**kw) -> WorkspaceContext:
    base = dict(
        about="An online retailer selling outdoor gear in four regions.",
        rules=["Exclude cancelled orders from every revenue figure.", "Weeks start on Monday."],
        metrics=[MetricDef(name="Net revenue", definition="Revenue minus refunds, excluding cancelled orders.",
                           sql="sum(revenue) - sum(refund)", source="files", unit="USD"),
                 MetricDef(name="Active customer", definition="A customer with an order in the last 90 days.")],
        columns=[ColumnNote(source="files", table="orders", column="status",
                            description="Order status; 'X' means cancelled.")],
        verified=[VerifiedAnswer(question="What was net revenue by region last quarter?", answer="West led.",
                                 queries=[VerifiedQuery(source="files", sql="select region, 1 from orders")])],
    )
    base.update(kw)
    return WorkspaceContext(**base)


def test_empty_context_adds_nothing_to_the_prompt():
    assert context_section(WorkspaceContext()) == ""
    assert context_section(None) == ""
    assert definitions_text(WorkspaceContext()) == ""


def test_context_section_lists_every_part():
    text = context_section(ctx())
    assert "outdoor gear" in text
    assert "- Exclude cancelled orders" in text
    assert "- Net revenue (USD): Revenue minus refunds" in text and "SQL on source files: sum(revenue)" in text
    assert "files.orders: status: Order status" in text
    assert "What was net revenue by region last quarter?" in text


def test_context_section_stays_within_budget():
    many = [MetricDef(name=f"Metric {i}", definition="x" * 900) for i in range(40)]
    text = context_section(ctx(metrics=many))
    assert len(text) <= CONTEXT_BUDGET
    assert "search_context" in text


def test_definitions_text_is_metrics_and_rules():
    text = definitions_text(ctx())
    assert "Metric Net revenue" in text and "Rule: Weeks start on Monday." in text
    assert "outdoor gear" not in text


def test_edit_drops_blank_rules_and_notes_and_keeps_the_last_note_per_column():
    e = ContextEdit(rules=["  ", "Keep this"], columns=[
        ColumnNote(source="s", table="t", column="c", description="first"),
        ColumnNote(source="s", table="t", column="c", description="second"),
        ColumnNote(source="s", table="t", column="d", description="  "),
    ])
    assert e.rules == ["Keep this"]
    assert [(n.column, n.description) for n in e.columns] == [("c", "second")]


def test_metric_names_must_be_unique():
    with pytest.raises(ValidationError, match="Two metrics are named"):
        ContextEdit(metrics=[MetricDef(name="Revenue", definition="a"), MetricDef(name="revenue", definition="b")])


def test_blank_sql_becomes_none():
    assert MetricDef(name="A", definition="b", sql="  ", unit="").sql is None


def test_search_finds_by_shared_words_best_first():
    hits = search_context(ctx(), "net revenue by region")
    assert [m.name for m in hits["metrics"]] == ["Net revenue"]
    assert hits["verified"] and hits["verified"][0].question.startswith("What was net revenue")
    assert hits["rules"][0].startswith("Exclude cancelled orders")  # shares "revenue"
    assert not search_context(ctx(), "shipping weight")["metrics"]


def test_search_plural_matches_singular():
    assert search_context(ctx(), "customers")["metrics"][0].name == "Active customer"


def test_empty_query_returns_everything():
    hits = search_context(ctx(), "")
    assert len(hits["metrics"]) == 2 and len(hits["rules"]) == 2


def test_format_hits_shows_queries_and_a_miss():
    text = format_hits(search_context(ctx(), "net revenue region"))
    assert "Query on source files: select region, 1 from orders" in text
    assert format_hits(search_context(WorkspaceContext(), "x")).startswith("Nothing in the workspace")


def test_draft_descriptions_are_computed_from_values():
    df = pd.DataFrame({
        "order_id": range(1, 101),
        "order_date": pd.date_range("2024-01-01", periods=100, freq="D"),
        "region": ["North", "South", "East", "West"] * 25,
        "revenue": [float(i) for i in range(100)],
        "is_member": [True, False] * 50,
        "note": [None] * 60 + [f"free text number {i}" for i in range(40)],
    })
    d = draft_descriptions(df)
    assert d["order_id"] == "Identifier (unique per row)."
    assert d["order_date"] == "Date, 2024-01-01 to 2024-04-09."
    assert d["region"].startswith("Category, 4 values (most common:")
    assert d["revenue"] == "Number, 0 to 99 (median 49.5)."
    assert d["is_member"].startswith("Yes/no flag")
    assert d["note"].endswith("; 60% missing.")


def test_draft_of_an_empty_table():
    assert draft_descriptions(pd.DataFrame({"a": []})) == {"a": "No rows to describe yet."}
