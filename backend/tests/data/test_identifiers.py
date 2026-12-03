import pytest

from adsci.data.identifiers import dedupe, normalize_identifier


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Order Date", "order_date"),
        ("order", "order_"),
        ("2024 Sales", "_2024_sales"),
        ("Café №", "cafe_no"),
        ("", "col"),
        ("  Revenue ($) ", "revenue"),
        ("camelCaseName", "camel_case_name"),
    ],
)
def test_normalize_identifier(raw, expected):
    assert normalize_identifier(raw) == expected


def test_dedupe():
    assert dedupe(["a", "a", "b", "a"]) == ["a", "a_2", "b", "a_3"]


def test_select_all_sql_quotes_per_dialect():
    from adsci.data.identifiers import select_all_sql

    assert select_all_sql("orders", "duckdb", 200000, quote_all=True) == 'SELECT * FROM "orders" LIMIT 200000'
    assert select_all_sql("orders", "sqlite", 5) == "SELECT * FROM orders LIMIT 5"
    assert select_all_sql("order", "sqlite", 5) == 'SELECT * FROM "order" LIMIT 5'
    assert select_all_sql("public.Orders", "postgres", 5) == 'SELECT * FROM public."Orders" LIMIT 5'
    assert select_all_sql("My Table", "mysql", 5) == "SELECT * FROM `My Table` LIMIT 5"
    assert select_all_sql("orders", "tsql", 5) == "SELECT TOP 5 * FROM orders"


@pytest.mark.parametrize("name", ["current_timestamp", "current_date", "current_time", "session_user", "current_user",
                                  "current_role", "localtime", "localtimestamp"])
def test_niladic_function_names_are_always_quoted(name):
    """A column named like a function that takes no parentheses would otherwise read as that function."""
    from adsci.data.identifiers import ident, select_all_sql

    assert ident(name).quoted
    assert select_all_sql(name, "postgres", 5) == f'SELECT * FROM "{name}" LIMIT 5'
