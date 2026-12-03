"""Combined-dataset recipes: the saved JSON shape and its validation against a catalog of known tables."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal, Protocol

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from adsci.analytics.profile import semantic_type
from adsci.data.identifiers import normalize_identifier

ColType = Literal["number", "text", "date", "bool"]
Op = Literal["=", "!=", ">", ">=", "<", "<=", "between", "in", "contains", "is_empty", "not_empty"]
Bucket = Literal["day", "week", "month", "quarter", "year"]
Agg = Literal["sum", "mean", "count", "min", "max"]

MAX_IN_VALUES = 200


class _Model(BaseModel):
    """Recipes are saved, hashed and written by UI/LLM code: an unknown key is an error, never silently dropped."""

    model_config = ConfigDict(extra="forbid")


class TableRef(_Model):
    source: str
    table: str


class DatasetRef(_Model):
    dataset: str


Ref = TableRef | DatasetRef


Scalar = str | int | float | bool | None  # JSON scalars only, so a recipe round-trips through JSON unchanged


class Condition(_Model):
    column: str
    op: Op
    value: Scalar | list[Scalar] = None


class GroupKey(_Model):
    column: str
    bucket: Bucket | None = None


class Measure(_Model):
    column: str
    agg: Agg


class Summarize(_Model):
    by: list[GroupKey] = []
    measures: list[Measure] = []


class Input(_Model):
    ref: Ref
    filter: list[Condition] = []
    summarize: Summarize | None = None


class KeyPair(_Model):
    left: str
    right: str


class Recipe(_Model):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]  # " orders" is "orders"
    kind: Literal["join", "stack"]
    inputs: list[Input] = Field(min_length=2, max_length=8)
    keys: list[KeyPair] = []
    keep: Literal["matches", "left", "all"] = "left"
    normalize: bool = False

    @model_validator(mode="after")
    def _shape(self) -> Recipe:
        if self.kind == "join":
            if len(self.inputs) != 2:
                raise ValueError("A join takes exactly two inputs.")
            if not self.keys:
                raise ValueError("A join needs at least one key pair.")
        elif self.keys:
            raise ValueError("Stack doesn't use key pairs.")
        return self


class Catalog(Protocol):
    def columns(self, ref: Ref) -> dict[str, str] | None:
        """Normalized column name -> ``number|text|date|bool``, or None when the ref doesn't exist."""

    def dataset_inputs(self, dataset_id: str) -> list[Ref]:
        """The inputs of a saved combined dataset (empty when unknown)."""

    # Optional: ``label(ref) -> str`` names a ref in messages (a dataset's name rather than its id).


def dataset_slug(name: str) -> str:
    return normalize_identifier(name)


def recipe_type(series: pd.Series) -> ColType:
    """Map a column to the recipe's four types (via the profiler's semantic type)."""
    sem = semantic_type(series)
    if sem == "datetime":
        return "date"
    if sem == "boolean":
        return "bool"
    if sem == "numeric" or (sem == "id" and pd.api.types.is_numeric_dtype(series)):
        return "number"
    return "text"


def _label(ref: Ref, catalog: Catalog | None = None) -> str:
    """How messages name a ref: the catalog's label when it has one (datasets by name), else the table or id."""
    label = getattr(catalog, "label", None)
    if label is not None:
        return label(ref)
    return ref.table if isinstance(ref, TableRef) else ref.dataset


_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?")


def parse_number(v: Any) -> float:
    """A finite number from an int/float or a plain decimal string. Rejects bools, separators ("1,000", "1_000"), nan, inf."""
    if isinstance(v, bool):
        raise ValueError("not a number")
    try:
        if isinstance(v, int | float):
            out = float(v)
        elif isinstance(v, str) and _NUMBER.fullmatch(v.strip()):
            out = float(v.strip())
        else:
            raise ValueError("not a number")
    except OverflowError as e:  # float(10**400)
        raise ValueError("not a finite number") from e
    if not math.isfinite(out):
        raise ValueError("not a finite number")
    return out


def parse_iso_date(v: Any) -> date:
    """The date of ``YYYY-MM-DD`` or a full ISO datetime. Rejects compact (20240101) and week (2024-W01-1) forms."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and _ISO_DATE.fullmatch(v.strip()):
        return date.fromisoformat(v.strip()[:10])  # ValueError for impossible dates
    raise ValueError("not an ISO date")


def _is_number(v: Any) -> bool:
    try:
        parse_number(v)
        return True
    except ValueError:
        return False


def _is_iso_date(v: Any) -> bool:
    try:
        parse_iso_date(v)
        return True
    except ValueError:
        return False


def _is_bool(v: Any) -> bool:
    return isinstance(v, bool) or (isinstance(v, str) and v.strip().lower() in {"true", "false"})


_PARSES = {"number": _is_number, "date": _is_iso_date, "bool": _is_bool, "text": lambda v: isinstance(v, str)}
_PARSE_HINT = {"number": "a number", "date": "a date like 2025-01-31", "bool": "true or false", "text": "text"}
_ORDERED_OPS = {">", ">=", "<", "<=", "between"}


def _bad_value(where: str, ctype: str, values: list, hint: str, prefix: str) -> list[str]:
    msg = f"{where}: {prefix} {hint}."
    if ctype == "number" and any(isinstance(v, str) and re.fullmatch(r"[+-]?[\d,_ ]+(\.\d+)?", v.strip()) for v in values):
        msg += " Use 1000 without separators."
    return [msg]


def _check_condition(label: str, cond: Condition, cols: dict[str, str]) -> list[str]:
    col = cond.column
    if col not in cols:
        return [f"Column {col} not found in {label}."]
    ctype, op, value = cols[col], cond.op, cond.value
    where = f"{label}.{col}"
    if op in {"is_empty", "not_empty"}:
        return [f"{where}: {op} takes no value."] if value is not None else []
    if op in _ORDERED_OPS and ctype not in {"number", "date"}:
        return [f"{where} is {ctype}, so {op} doesn't apply. Use a number or date column."]
    if op == "contains" and ctype != "text":
        return [f"{where} is {ctype}, so contains only works on text columns."]
    parses, hint = _PARSES[ctype], _PARSE_HINT[ctype]
    if op == "between":
        if not isinstance(value, list | tuple) or len(value) != 2:
            return [f"{where}: between needs two values."]
        return [] if all(parses(v) for v in value) else _bad_value(where, ctype, list(value), hint, "both values must be")
    if op == "in":
        if not isinstance(value, list | tuple) or not 1 <= len(value) <= MAX_IN_VALUES:
            return [f"{where}: in needs 1 to {MAX_IN_VALUES} values."]
        return [] if all(parses(v) for v in value) else _bad_value(where, ctype, list(value), hint, "every value must be")
    if value is None or isinstance(value, list | tuple):
        return [f"{where}: {op} needs one value."]
    return [] if parses(value) else _bad_value(where, ctype, [value], hint, f"{value!r} isn't")


def _output_name(key: GroupKey) -> str:
    return f"{key.column}_{key.bucket}" if key.bucket else key.column


def _measure_name(m: Measure) -> str:
    if m.agg == "count":
        return "row_count"
    return m.column if m.agg == "sum" else f"{m.column}_{m.agg}"


def _summarize_output(label: str, s: Summarize, cols: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Output columns of a summarized input, plus any problems with the summary itself."""
    problems: list[str] = []
    out: dict[str, str] = {}
    if not s.by and not s.measures:
        return out, [f"{label}: summarize needs a group or a measure."]

    def add(name: str, ctype: str) -> None:
        if name in out:
            problems.append(f"{label}: summarize would produce {name} twice.")
        out[name] = ctype

    for key in s.by:
        if key.column not in cols:
            problems.append(f"Column {key.column} not found in {label}.")
        elif key.bucket and cols[key.column] != "date":
            problems.append(f"{label}.{key.column} isn't a date, so it can't be grouped by {key.bucket}.")
        else:
            add(_output_name(key), "text" if key.bucket else cols[key.column])
    for m in s.measures:
        if m.column not in cols:
            problems.append(f"Column {m.column} not found in {label}.")
            continue
        ctype = cols[m.column]
        allowed = {"sum": {"number"}, "mean": {"number"}, "min": {"number", "date"}, "max": {"number", "date"}}
        if m.agg != "count" and ctype not in allowed[m.agg]:
            problems.append(f"{label}.{m.column} is {ctype}, so it can't use {m.agg}.")
            continue
        add(_measure_name(m), "number" if m.agg in {"count", "sum", "mean"} else ctype)
    return out, problems


def output_types(inp: Input, cols: dict[str, str]) -> dict[str, str]:
    """Column -> type of an input after its summary (its own columns when it isn't summarized)."""
    if inp.summarize is None:
        return dict(cols)
    return _summarize_output("", inp.summarize, cols)[0]


def columns_read(recipe: Recipe, i: int) -> set[str]:
    """The columns of input ``i`` the recipe names: its filter, its summary, and (unsummarized) its join keys. A
    column the input passes through without naming it isn't read: the view is rebuilt from what is there."""
    inp = recipe.inputs[i]
    out = {c.column for c in inp.filter}
    if inp.summarize is not None:
        out |= {k.column for k in inp.summarize.by} | {m.column for m in inp.summarize.measures if m.agg != "count"}
    elif recipe.kind == "join" and i < 2:
        out |= {p.left if i == 0 else p.right for p in recipe.keys}
    return out


def _reaches(catalog: Catalog, start: str, target: str) -> bool:
    seen: set[str] = set()
    stack = [start]
    while stack:
        current = stack.pop()
        if current == target:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(r.dataset for r in catalog.dataset_inputs(current) if isinstance(r, DatasetRef))
    return False


_PHRASE = {"number": "a number", "date": "a date", "text": "text", "bool": "a yes/no column"}


def validate_recipe(recipe: Recipe, catalog: Catalog, self_id: str | None = None) -> list[str]:
    """Human messages for everything wrong with ``recipe``; empty when it is valid."""
    msgs: list[str] = []
    outputs: list[dict[str, str] | None] = []
    for inp in recipe.inputs:
        label = _label(inp.ref, catalog)
        if self_id is not None and isinstance(inp.ref, DatasetRef) and _reaches(catalog, inp.ref.dataset, self_id):
            msg = "A combined dataset can't include itself"
            if msg not in msgs:
                msgs.append(msg)
            outputs.append(None)
            continue
        cols = catalog.columns(inp.ref)
        if cols is None:
            msgs.append(f"Missing input: {label}")
            outputs.append(None)
            continue
        for cond in inp.filter:
            msgs.extend(_check_condition(label, cond, cols))
        if inp.summarize is None:
            outputs.append(cols)
        else:
            out, problems = _summarize_output(label, inp.summarize, cols)
            msgs.extend(problems)
            outputs.append(None if problems else out)

    if recipe.kind == "join" and len(recipe.inputs) == 2 and all(o is not None for o in outputs):
        left, right = outputs
        lname, rname = _label(recipe.inputs[0].ref, catalog), _label(recipe.inputs[1].ref, catalog)
        for pair in recipe.keys:
            missing = False
            for side, name, key in ((left, lname, pair.left), (right, rname, pair.right)):
                if key not in side:
                    msgs.append(f"Join key {key} not found in {name}.")
                    missing = True
            if missing:
                continue
            ltype, rtype = left[pair.left], right[pair.right]
            if ltype == rtype or recipe.normalize:  # a bucketed date key is already text, so it meets text keys
                continue
            date_side, other = (lname, pair.right) if ltype == "date" else (rname, pair.left)
            msgs.append(
                f'{lname}.{pair.left} is {_PHRASE[ltype]} and {rname}.{pair.right} is {_PHRASE[rtype]}. '
                f'Turn on "Ignore case and spaces" or group {date_side} by {other}.'
                if "date" in (ltype, rtype)
                else f'{lname}.{pair.left} is {_PHRASE[ltype]} and {rname}.{pair.right} is {_PHRASE[rtype]}. '
                f'Turn on "Ignore case and spaces" to compare them as text.'
            )
    return msgs
