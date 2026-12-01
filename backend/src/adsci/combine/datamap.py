"""The data map: every table of a workspace as a card, combined datasets as cards linked to their inputs.

Built from schemas the sources already cache and from the datasets' saved state. Nothing here queries table data,
so the map stays quick on large databases; "key-like" columns are guessed from names and types.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from adsci.analytics.measures import ID_NAME, name_tokens
from adsci.combine.recipe import DatasetRef, Input, TableRef, _output_name, dataset_slug
from adsci.combine.service import DatasetOut
from adsci.combine.snapshots import SnapshotInfo, dtype_kind
from adsci.combine.source import COMBINED_SOURCE
from adsci.data.databases import DIALECTS

if TYPE_CHECKING:
    from adsci.app.sessions import Session
    from adsci.app.store import WorkspaceStore

log = logging.getLogger(__name__)

# Name tokens of columns that usually group or match rows (dimensions), shown as likely keys.
_DIMENSIONS = {
    "region", "country", "state", "city", "zip", "postcode", "segment", "category", "channel", "month", "quarter",
    "year", "week", "day", "date", "type", "status", "group", "code", "key", "sku", "product", "store", "plan",
    "tier", "variant", "department", "team", "brand",
}


class MapColumn(BaseModel):
    name: str
    type: str  # number | text | date | bool
    key_like: bool


class MapCard(BaseModel):
    source: str
    kind: Literal["file", "database", "combined"]
    dialect: str
    table: str
    name: str  # what to show: the dataset's name for a combined card, else the table
    rows: int | None
    columns: list[MapColumn]
    snapshot: SnapshotInfo | None = None  # the oldest snapshot taken of this table (or that a dataset reads)
    dataset_id: str | None = None
    status: Literal["ok", "partial", "broken", "unavailable"] = "ok"
    problem: str | None = None


class MapEndpoint(BaseModel):
    source: str
    table: str
    column: str | None = None  # the card's column the line attaches to (None: the card itself)
    key: str | None = None  # the key's name in the recipe (``order_date_month`` for a summarized ``order_date``)


class MapLink(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    dataset_id: str
    from_: MapEndpoint = Field(alias="from")
    to: MapEndpoint
    kind: Literal["input", "key"]  # input: an input card to its dataset's card; key: a join's key columns


class DataMap(BaseModel):
    cards: list[MapCard]
    links: list[MapLink]
    layout: dict


def key_like(name: str, kind: str) -> bool:
    """Ids, dates and dimension-like text (region, category, month...): the columns tables are usually joined on."""
    if kind == "date" or ID_NAME.search(name):
        return True
    return kind in ("text", "bool") and bool(set(name_tokens(name)) & _DIMENSIONS)


def _columns(types: dict[str, str]) -> list[MapColumn]:
    return [MapColumn(name=c, type=t, key_like=key_like(c, t)) for c, t in types.items()]


def _oldest(snaps: list[SnapshotInfo]) -> SnapshotInfo | None:
    return min(snaps, key=lambda s: s.taken_at) if snaps else None


def _card_column(inp: Input, key: str) -> str:
    """The input table's column a key comes from: a summarized date key (``order_date_month``) is ``order_date``."""
    if inp.summarize is not None:
        for g in inp.summarize.by:
            if _output_name(g) == key:
                return g.column
    return key


def build_datamap(session: Session, store: WorkspaceStore, layout: dict) -> DataMap:
    svc = session.combine
    datasets: list[DatasetOut] = svc.list() if svc is not None else []
    snaps: dict[tuple[str, str], list[SnapshotInfo]] = {}
    for d in datasets:
        for s in d.snapshots:
            snaps.setdefault((s.source, s.table), []).append(s)

    cards: list[MapCard] = []
    for name, src in list(session.sources.items()):
        if name == COMBINED_SOURCE:
            continue  # datasets get their own cards below, broken ones included
        try:
            tables = src.schema()
        except Exception as e:  # noqa: BLE001 - one unreadable source must not hide the map
            log.info("datamap: schema of source %s skipped: %s", name, e)
            continue
        for t in tables:
            cards.append(MapCard(
                source=name, kind=src.kind, dialect=src.dialect, table=t.name, name=t.name, rows=t.row_count,
                columns=_columns({c.name: dtype_kind(c.dtype) for c in t.columns}),
                snapshot=_oldest(snaps.get((name, t.name), []))))

    # An unavailable database can't list its tables; show the ones datasets read, from what they recorded.
    configs = dict(store.sources(session.id)) if session.unavailable else {}
    for name, error in session.unavailable.items():
        cfg = configs.get(name)
        tables = sorted({i.ref.table for d in datasets for i in d.recipe.inputs
                         if isinstance(i.ref, TableRef) and i.ref.source == name})
        for table in tables:
            types = svc.stored_types(TableRef(source=name, table=table)) or {}
            cards.append(MapCard(
                source=name, kind="database", dialect=DIALECTS.get(cfg.engine, cfg.engine) if cfg else "", table=table,
                name=table, rows=None, columns=_columns(types), snapshot=_oldest(snaps.get((name, table), [])),
                status="unavailable", problem=error))

    combined = session.sources.get(COMBINED_SOURCE)
    views = {t.name: t for t in combined.schema()} if combined is not None and datasets else {}
    for d in datasets:
        slug = dataset_slug(d.name)
        view = views.get(slug) if d.status != "broken" else None
        cols = _columns({c.name: dtype_kind(c.dtype) for c in view.columns}) if view else []
        cards.append(MapCard(
            source=COMBINED_SOURCE, kind="combined", dialect="duckdb", table=slug, name=d.name, rows=d.rows,
            columns=cols, snapshot=_oldest(d.snapshots), dataset_id=d.id, status=d.status, problem=d.problem))

    return DataMap(cards=cards, links=_links(datasets, {(c.source, c.table) for c in cards}), layout=layout)


def _links(datasets: list[DatasetOut], present: set[tuple[str, str]]) -> list[MapLink]:
    """Lines from each input card to its dataset's card, and between a join's key columns. A line whose card is
    gone (a removed source) is left out."""
    slugs = {d.id: dataset_slug(d.name) for d in datasets}
    links: list[MapLink] = []
    for d in datasets:
        target = MapEndpoint(source=COMBINED_SOURCE, table=slugs[d.id])
        ends: list[tuple[str, str] | None] = []
        for inp in d.recipe.inputs:
            ref = inp.ref
            if isinstance(ref, DatasetRef):
                end = (COMBINED_SOURCE, slugs[ref.dataset]) if ref.dataset in slugs else None
            else:
                end = (ref.source, ref.table)
            end = end if end in present else None
            ends.append(end)
            if end is not None:
                links.append(MapLink(dataset_id=d.id, from_=MapEndpoint(source=end[0], table=end[1]), to=target,
                                     kind="input"))
        if d.recipe.kind == "join" and ends[0] is not None and ends[1] is not None:
            left, right = d.recipe.inputs
            for pair in d.recipe.keys:
                links.append(MapLink(
                    dataset_id=d.id, kind="key",
                    from_=MapEndpoint(source=ends[0][0], table=ends[0][1], column=_card_column(left, pair.left),
                                      key=pair.left),
                    to=MapEndpoint(source=ends[1][0], table=ends[1][1], column=_card_column(right, pair.right),
                                   key=pair.right)))
    return links
