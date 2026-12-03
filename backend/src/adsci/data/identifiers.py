"""Turn arbitrary file/sheet/column names into safe, unquoted SQL identifiers, and quote table names."""

from __future__ import annotations

import re
import unicodedata

from sqlglot import exp

# SQL keywords, plus the functions called without parentheses (current_timestamp, session_user...): a column named
# like one must be quoted, or it reads as the function.
RESERVED = {
    "all", "analyse", "analyze", "and", "any", "array", "as", "asc", "between", "both", "by", "case", "cast",
    "check", "collate", "column", "constraint", "create", "current_date", "current_role", "current_time",
    "current_timestamp", "current_user", "default", "delete", "desc", "distinct", "do", "drop", "else", "end",
    "except", "false", "fetch", "for", "foreign", "from", "grant", "group", "having", "in", "insert",
    "intersect", "into", "is", "join", "lateral", "leading", "like", "limit", "localtime", "localtimestamp",
    "not", "null", "offset", "on", "only", "or", "order", "primary", "references", "returning", "select",
    "session_user", "some", "table", "then", "to", "trailing", "true", "union", "unique", "update", "user",
    "using", "values", "when", "where", "window", "with",
}


def normalize_identifier(raw: str) -> str:
    text = unicodedata.normalize("NFKD", str(raw)).encode("ascii", "ignore").decode()
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text.strip())
    text = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()
    text = re.sub(r"_+", "_", text)
    if not text:
        return "col"
    if text[0].isdigit():
        text = "_" + text
    if text in RESERVED:
        text += "_"
    return text


def dedupe(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for name in names:
        if name in seen:
            seen[name] += 1
            candidate = f"{name}_{seen[name]}"
            while candidate in seen:
                seen[name] += 1
                candidate = f"{name}_{seen[name]}"
            seen[candidate] = 1
            out.append(candidate)
        else:
            seen[name] = 1
            out.append(name)
    return out


_PLAIN = re.compile(r"^[a-z_][a-z0-9_]*$")


def ident(name: str, quote_all: bool = False) -> exp.Identifier:
    """An identifier for ``name``: quoted when ``quote_all`` or when it is not a plain lower-case, non-reserved name."""
    return exp.to_identifier(name, quoted=quote_all or name in RESERVED or not _PLAIN.match(name))


def table_expr(name: str, quote_all: bool = False) -> exp.Table:
    """A table reference for ``name`` ("table", "schema.table" or "catalog.schema.table").

    With ``quote_all`` every part is quoted (DuckDB file tables, whose names are exact). Otherwise only parts
    that are not plain lower-case identifiers are quoted: SQLAlchemy reports case-insensitive names in lower
    case, which must stay unquoted on case-folding databases (Snowflake, Oracle), while any other name (or a reserved word)
    needs quotes to be found.
    """
    raw = name.split(".")
    if len(raw) > 3:  # a dot inside a name: treat the whole name as one identifier
        raw = [name]
    parts = [ident(p, quote_all) for p in raw]
    this, db, catalog = parts[-1], parts[-2] if len(parts) > 1 else None, parts[-3] if len(parts) > 2 else None
    return exp.Table(this=this, db=db, catalog=catalog)


def select_all_sql(name: str, dialect: str, limit: int, quote_all: bool = False) -> str:
    """``SELECT * FROM <quoted name> LIMIT <limit>`` in ``dialect``."""
    return exp.select("*").from_(table_expr(name, quote_all)).limit(limit).sql(dialect=dialect)
