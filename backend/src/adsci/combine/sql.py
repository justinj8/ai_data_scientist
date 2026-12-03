"""Compile recipes into SQL: a guarded pull query per database input, and the DuckDB view that combines inputs.

Every user-controlled name becomes an ``exp.Identifier`` and every value an ``exp.Literal`` in a sqlglot tree,
so neither is ever pasted into SQL text. The only SQL text parsed here is the constant bucket templates below.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

import sqlglot
from sqlglot import exp

from adsci.combine.recipe import (
    Condition,
    DatasetRef,
    GroupKey,
    Input,
    Measure,
    Recipe,
    _measure_name,
    _output_name,
    dataset_slug,
    parse_iso_date,
    parse_number,
)
from adsci.data.identifiers import dedupe, ident, normalize_identifier, table_expr
from adsci.data.sql_guard import guard_sql

DIALECTS = ("postgres", "mysql", "sqlite", "tsql", "snowflake", "bigquery", "duckdb")
VIEW_SCHEMA = "combined"
ORIGIN_COLUMN = "source_table"

_ORDERED = {">", ">=", "<", "<=", "between"}
_COMPARE = {"=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
_LIKE_ESCAPE = "!"

# Day, month and year transpile from one strftime format; sqlglot maps it to each dialect's own format.
_FORMATS = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}
# Quarter and ISO week have no portable form. ``__d__`` stands for the column cast to DATE.
_TEMPLATES: dict[str, dict[str, str]] = {
    "quarter": {
        "postgres": """TO_CHAR(__d__, 'YYYY-"Q"Q')""",
        "bigquery": "FORMAT_DATE('%Y-Q%Q', __d__)",
        "mysql": "CONCAT(YEAR(__d__), '-Q', QUARTER(__d__))",
        "tsql": "CONCAT(YEAR(__d__), '-Q', DATEPART(QUARTER, __d__))",
        "snowflake": "TO_CHAR(__d__, 'YYYY') || '-Q' || CAST(QUARTER(__d__) AS VARCHAR)",
        "duckdb": "STRFTIME(__d__, '%Y') || '-Q' || CAST(QUARTER(__d__) AS VARCHAR)",
        "sqlite": "STRFTIME('%Y', __d__) || '-Q' || ((CAST(STRFTIME('%m', __d__) AS INTEGER) + 2) / 3)",
    },
    "week": {  # ISO year and ISO week, e.g. 2021-01-03 -> 2020-W53
        "postgres": """TO_CHAR(__d__, 'IYYY-"W"IW')""",
        "bigquery": "FORMAT_DATE('%G-W%V', __d__)",
        "mysql": "DATE_FORMAT(__d__, '%x-W%v')",
        # the ISO year is the year of the date moved 26 - week days, which lands mid-January or mid-December
        "tsql": "CONCAT(YEAR(DATEADD(DAY, 26 - DATEPART(ISO_WEEK, __d__), __d__)), '-W', "
                "RIGHT(CONCAT('0', DATEPART(ISO_WEEK, __d__)), 2))",
        "snowflake": "CAST(YEAROFWEEKISO(__d__) AS VARCHAR) || '-W' || LPAD(CAST(WEEKISO(__d__) AS VARCHAR), 2, '0')",
        "duckdb": "STRFTIME(__d__, '%G-W%V')",
        # the Thursday of the date's Monday-to-Sunday week decides the ISO year and week
        "sqlite": "STRFTIME('%Y', DATE(__d__, '-3 days', 'weekday 4')) || '-W' || "
                  "PRINTF('%02d', (CAST(STRFTIME('%j', DATE(__d__, '-3 days', 'weekday 4')) AS INTEGER) - 1) / 7 + 1)",
    },
}


def _check_dialect(dialect: str) -> None:
    if dialect not in DIALECTS:
        raise ValueError(f"Unsupported dialect: {dialect}")


@cache
def _template(bucket: str, dialect: str) -> exp.Expression:
    return sqlglot.parse_one(_TEMPLATES[bucket][dialect], read=dialect)


# --- literals -------------------------------------------------------------------------------------------


def _number(v: Any) -> exp.Expression:
    f = parse_number(v)  # ValueError for anything that isn't a finite number
    if isinstance(v, int):
        return exp.convert(v)
    if isinstance(v, str) and re.fullmatch(r"[+-]?\d+", v.strip()):
        return exp.convert(int(v.strip()))
    return exp.convert(f)


def _date(v: Any) -> exp.Expression:
    return exp.cast(exp.Literal.string(parse_iso_date(v).isoformat()), "date")


def _bool(v: Any) -> exp.Expression:
    if isinstance(v, bool):
        return exp.Boolean(this=v)
    if isinstance(v, str) and v.strip().lower() in {"true", "false"}:
        return exp.Boolean(this=v.strip().lower() == "true")
    raise ValueError("not true or false")


def _text(v: Any) -> exp.Expression:
    if v is None:
        raise ValueError("a value is required")
    return exp.Literal.string(v if isinstance(v, str) else str(v))


_LITERAL = {"number": _number, "date": _date, "bool": _bool, "text": _text}


def _kind(cond: Condition, values: list[Any], col_types: dict[str, str] | None) -> str:
    """How to bind the condition's values: by the column's type when known, else by the values themselves."""
    if col_types and col_types.get(cond.column) in _LITERAL:
        return col_types[cond.column]
    if all(isinstance(v, bool) for v in values):
        return "bool"
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
        return "number"
    if cond.op in _ORDERED:  # validation allows ordered ops on number and date columns only
        try:
            for v in values:
                parse_number(v)
            return "number"
        except ValueError:
            return "date"
    return "text"


# --- filter ---------------------------------------------------------------------------------------------


def _col(name: str, quote_all: bool, table: str | None = None) -> exp.Column:
    return exp.Column(this=ident(name, quote_all), table=exp.to_identifier(table) if table else None)


def _as_text(e: exp.Expression) -> exp.Expression:
    return exp.cast(e, "text")


def _empty(c: exp.Column, kind: str | None) -> exp.Expression:
    if kind in {"number", "date", "bool"}:
        return exp.Is(this=c, expression=exp.Null())
    blank = exp.EQ(this=exp.Trim(this=_as_text(c.copy())), expression=exp.Literal.string(""))
    return exp.paren(exp.or_(exp.Is(this=c, expression=exp.Null()), blank))


def _like_pattern(v: Any, dialect: str) -> str:
    text = _text(v).this.lower()
    # SQL Server also reads [...] as a set of characters; elsewhere [ is plain text
    for ch in (_LIKE_ESCAPE, "%", "_", *(("[",) if dialect == "tsql" else ())):
        text = text.replace(ch, _LIKE_ESCAPE + ch)
    return f"%{text}%"


def _condition(cond: Condition, quote_all: bool, col_types: dict[str, str] | None,
               dialect: str = "duckdb") -> exp.Expression:
    c = _col(cond.column, quote_all)
    op, value = cond.op, cond.value
    if op in {"is_empty", "not_empty"}:
        empty = _empty(c, (col_types or {}).get(cond.column))
        return empty if op == "is_empty" else exp.Not(this=empty)
    if op == "contains":
        like = exp.Like(this=exp.Lower(this=c), expression=exp.Literal.string(_like_pattern(value, dialect)))
        return exp.Escape(this=like, expression=exp.Literal.string(_LIKE_ESCAPE))
    values = list(value) if isinstance(value, list | tuple) else [value]
    if op == "between" and len(values) != 2:
        raise ValueError(f"{cond.column}: between needs two values.")
    if op == "in" and not values:
        raise ValueError(f"{cond.column}: in needs at least one value.")
    if op not in {"between", "in"} and len(values) != 1:
        raise ValueError(f"{cond.column}: {op} needs one value.")
    kind = _kind(cond, values, col_types)
    try:
        lits = [_LITERAL[kind](v) for v in values]
    except ValueError as e:
        raise ValueError(f"{cond.column}: {values!r} can't be used as {kind}.") from e
    subject: exp.Expression = exp.cast(c, "date") if kind == "date" else c
    if op == "between":
        return exp.Between(this=subject, low=lits[0], high=lits[1])
    if op == "in":
        return exp.In(this=subject, expressions=lits)
    return _COMPARE[op](this=subject, expression=lits[0])


def _where(filters: list[Condition], quote_all: bool, col_types: dict[str, str] | None,
           dialect: str) -> exp.Expression | None:
    conds = [_condition(c, quote_all, col_types, dialect) for c in filters]
    return exp.and_(*conds) if conds else None


# --- summarize ------------------------------------------------------------------------------------------


def _bucket(c: exp.Column, bucket: str, dialect: str) -> exp.Expression:
    day = exp.cast(c, "date")
    if bucket in _FORMATS:
        return exp.TimeToStr(this=day, format=exp.Literal.string(_FORMATS[bucket]))
    tree = _template(bucket, dialect).copy()
    return tree.transform(lambda n: day.copy() if isinstance(n, exp.Column) and n.name == "__d__" else n)


def _group_expr(key: GroupKey, dialect: str, quote_all: bool) -> exp.Expression:
    c = _col(key.column, quote_all)
    return _bucket(c, key.bucket, dialect) if key.bucket else c


def _measure_expr(m: Measure, quote_all: bool) -> exp.Expression:
    if m.agg == "count":
        return exp.Count(this=exp.Star())
    c = _col(m.column, quote_all)
    return {"sum": exp.Sum, "mean": exp.Avg, "min": exp.Min, "max": exp.Max}[m.agg](this=c)


def _alias(e: exp.Expression, name: str) -> exp.Alias:
    return exp.Alias(this=e, alias=exp.to_identifier(name, quoted=True))  # quoted: keeps case on Snowflake


def _select(source: exp.Expression, inp: Input, dialect: str, quote_all: bool,
            col_types: dict[str, str] | None) -> exp.Select:
    where = _where(inp.filter, quote_all, col_types, dialect)
    s = inp.summarize
    if s is None:
        q = exp.select("*").from_(source)
    else:
        groups = [_group_expr(k, dialect, quote_all) for k in s.by]
        cols = [_alias(g, _output_name(k)) for g, k in zip(groups, s.by, strict=True)]
        cols += [_alias(_measure_expr(m, quote_all), _measure_name(m)) for m in s.measures]
        q = exp.select(*cols).from_(source)
        if groups:
            q = q.group_by(*[g.copy() for g in groups])
    return q.where(where) if where is not None else q


def pull_sql(table: str, inp: Input, dialect: str, limit: int, col_types: dict[str, str] | None = None) -> str:
    """The guarded query that pulls a database input: its filter and summary run in the database itself.

    Asks for ``limit + 1`` rows so the caller can tell the result was truncated. ``col_types`` (column ->
    ``number|text|date|bool``, as the recipe catalog reports them) binds each filter value with its column's type;
    without it the type is read from the values.
    """
    _check_dialect(dialect)
    q = _select(table_expr(table), inp, dialect, quote_all=False, col_types=col_types).limit(limit + 1)
    return guard_sql(q.sql(dialect=dialect), dialect, limit + 1)


def input_select(source_expr: exp.Expression, inp: Input, col_types: dict[str, str] | None = None) -> exp.Select:
    """The filter and summary of a file or dataset input, as a DuckDB SELECT over ``source_expr``."""
    return _select(source_expr, inp, "duckdb", quote_all=True, col_types=col_types)


# --- views ----------------------------------------------------------------------------------------------


def _label(inp: Input) -> str:
    return inp.ref.dataset if isinstance(inp.ref, DatasetRef) else inp.ref.table


def _join_plan(recipe: Recipe, input_columns: list[list[str]], right_table: str) -> list[tuple[str, exp.Expression]]:
    """(output name, expression) for each column of a join, per spec §6.7."""
    left_cols, right_cols = input_columns
    right_of = {}
    for pair in recipe.keys:
        right_of.setdefault(pair.left, pair.right)
    right_keys = {pair.right for pair in recipe.keys}

    names: list[str] = []
    exprs: list[exp.Expression] = []
    for c in left_cols:
        e: exp.Expression = _col(c, True, "l")
        if c in right_of and recipe.keep == "all":
            r: exp.Expression = _col(right_of[c], True, "r")
            if recipe.normalize:  # the two sides may differ in type; text is what they were matched as
                e, r = _as_text(e), _as_text(r)
            e = exp.Coalesce(this=e, expressions=[r])
        names.append(normalize_identifier(c))
        exprs.append(e)
    taken = set(names)
    for c in right_cols:
        if c in right_keys:
            continue
        name = normalize_identifier(c)
        if name in taken:
            name = normalize_identifier(f"{right_table}_{c}")
        taken.add(name)
        names.append(name)
        exprs.append(_col(c, True, "r"))
    return list(zip(dedupe(names), exprs, strict=True))


def _stack_names(input_columns: list[list[str]]) -> tuple[list[dict[str, str]], list[str]]:
    """Per input, raw column -> output name; and the output columns (their union, then the origin column)."""
    per_input: list[dict[str, str]] = []
    union: list[str] = []
    for cols in input_columns:
        mapping = dict(zip(cols, dedupe([normalize_identifier(c) for c in cols]), strict=True))
        per_input.append(mapping)
        union.extend(n for n in mapping.values() if n not in union)
    return per_input, dedupe([*union, ORIGIN_COLUMN])


def stack_conflicts(input_columns: list[list[str]], input_types: list[dict[str, str]]) -> list[str]:
    """Output columns of a stack whose type differs across inputs; the view casts them to text."""
    per_input, out = _stack_names(input_columns)
    seen: dict[str, set[str]] = {}
    for mapping, types in zip(per_input, input_types, strict=True):
        for raw, name in mapping.items():
            if raw in types:
                seen.setdefault(name, set()).add(types[raw])
    return [n for n in out if len(seen.get(n, ())) > 1]


def output_columns(recipe: Recipe, input_columns: list[list[str]], right_table: str) -> list[str]:
    """The combined dataset's columns, given each input's columns (after its summary) and the right table's name."""
    if recipe.kind == "join":
        return [name for name, _ in _join_plan(recipe, input_columns, right_table)]
    return _stack_names(input_columns)[1]


def _relation(side: exp.Expression, alias: str) -> exp.Expression:
    if isinstance(side, exp.Table):
        t = side.copy()
        t.set("alias", exp.TableAlias(this=exp.to_identifier(alias)))
        return t
    return exp.Subquery(this=side.copy(), alias=exp.TableAlias(this=exp.to_identifier(alias)))


def _integer_text(c: exp.Expression) -> exp.Expression:
    """A number as text, with integral values written as integers: 1.0 (an integer column that held a NULL,
    read back as a float) becomes "1", so it matches the "1" of an integer or text column."""
    integral = exp.and_(
        exp.EQ(this=c.copy(), expression=exp.Anonymous(this="TRUNC", expressions=[c.copy()])),
        exp.LT(this=exp.Abs(this=c.copy()), expression=exp.convert(10**15)),
    )
    return exp.Case(ifs=[exp.If(this=integral, true=_as_text(exp.cast(c.copy(), "bigint")))], default=_as_text(c.copy()))


def key_expr(name: str, table: str, normalize: bool, kind: str | None = None) -> exp.Expression:
    """A join key as compared: the column itself, or with ``normalize`` its trimmed lower-case text (numbers
    written without a trailing ``.0``). Empty text ('' or, normalized, blanks) becomes NULL, so it never matches.
    ``kind`` is the column's recipe type."""
    c: exp.Expression = _col(name, True, table)
    blank = exp.Literal.string("")
    if not normalize:  # an empty text key is no key: it matches nothing, like NULL
        return exp.Nullif(this=c, expression=blank) if kind == "text" else c
    text = _integer_text(c) if kind == "number" else _as_text(c)
    return exp.Nullif(this=exp.Lower(this=exp.Trim(this=text)), expression=blank)


def _join_select(recipe: Recipe, sides: list[exp.Expression], input_columns: list[list[str]], right_table: str,
                 input_types: list[dict[str, str]] | None) -> exp.Select:
    ltypes, rtypes = input_types if input_types else ({}, {})
    on = exp.and_(*[
        exp.EQ(this=key_expr(p.left, "l", recipe.normalize, ltypes.get(p.left)),
               expression=key_expr(p.right, "r", recipe.normalize, rtypes.get(p.right)))
        for p in recipe.keys
    ])
    kind = {"matches": "INNER", "left": "LEFT", "all": "FULL OUTER"}[recipe.keep]
    cols = [_alias(e, name) for name, e in _join_plan(recipe, input_columns, right_table)]
    return exp.select(*cols).from_(_relation(sides[0], "l")).join(_relation(sides[1], "r"), on=on, join_type=kind)


def _stack_select(recipe: Recipe, sides: list[exp.Expression], input_columns: list[list[str]],
                  input_types: list[dict[str, str]] | None, labels: list[str] | None) -> exp.Expression:
    per_input, out = _stack_names(input_columns)
    to_text = set(stack_conflicts(input_columns, input_types)) if input_types else set()
    arms: list[exp.Select] = []
    for i, (inp, side, mapping) in enumerate(zip(recipe.inputs, sides, per_input, strict=True)):
        cols: list[exp.Expression] = []
        for raw, name in mapping.items():
            e: exp.Expression = _col(raw, True, f"s{i}")
            cols.append(_alias(_as_text(e) if name in to_text else e, name))
        cols.append(_alias(exp.Literal.string(labels[i] if labels else _label(inp)), out[-1]))
        arms.append(exp.select(*cols).from_(_relation(side, f"s{i}")))
    union: exp.Expression = arms[0]
    for arm in arms[1:]:
        union = exp.Union(this=union, expression=arm, distinct=False, by_name=True)
    # BY NAME appends columns in first-seen order per arm; select them again in the documented order
    return exp.select(*[_col(name, True) for name in out]).from_(_relation(union, "u"))


def combine_select(recipe: Recipe, sides: list[exp.Expression], input_columns: list[list[str]], right_table: str,
                   input_types: list[dict[str, str]] | None = None, labels: list[str] | None = None) -> exp.Expression:
    """The SELECT joining or stacking ``sides`` (DuckDB tables or SELECTs), without the view around it.

    ``input_columns[i]`` are the columns of ``sides[i]`` and ``input_types[i]`` their ``number|text|date|bool``
    types: a stack casts columns whose type differs across inputs to text, and a normalized join compares numbers
    without a trailing ``.0``. ``labels[i]`` is what a stack's ``source_table`` says for input ``i`` (by default
    the table name, or the dataset id).
    """
    if len(sides) != len(recipe.inputs) or len(input_columns) != len(recipe.inputs):
        raise ValueError("view_sql needs one side and one column list per input.")
    if recipe.kind == "join":
        return _join_select(recipe, sides, input_columns, right_table, input_types)
    return _stack_select(recipe, sides, input_columns, input_types, labels)


def view_sql(recipe: Recipe, sides: list[exp.Expression], input_columns: list[list[str]], right_table: str,
             input_types: list[dict[str, str]] | None = None, labels: list[str] | None = None) -> str:
    """``CREATE OR REPLACE VIEW combined."<slug>"`` over ``combine_select`` (see there for the arguments)."""
    body = combine_select(recipe, sides, input_columns, right_table, input_types, labels)
    name = exp.Table(this=exp.to_identifier(dataset_slug(recipe.name), quoted=True),
                     db=exp.to_identifier(VIEW_SCHEMA))
    return exp.Create(this=name, kind="VIEW", replace=True, expression=body).sql(dialect="duckdb")
