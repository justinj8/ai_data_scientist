"""Builds each workspace's briefing in the background, once per version of its data.

A briefing is keyed by a fingerprint of the workspace's tables (source, table, row count, upload time) and of its combined
datasets (recipe, snapshot times). ``schedule`` starts at most one asyncio task per workspace, and none when the
stored briefing already matches the data. The task loads combined datasets first, then the largest tables, in a thread, plans findings in a thread, optionally rewords them with the workspace's model
(only grounded wording is kept) and stores the result. A failure is recorded as a user-readable error for that
fingerprint, so the state is never left at "running" and a failing run is not retried until the data changes or
the user asks again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from concurrent.futures import Future
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import ValidationError
from threadpoolctl import threadpool_limits

from adsci.briefing.models import Briefing, BriefingStatus, TableFrame
from adsci.briefing.wording import reword
from adsci.combine.recipe import dataset_slug
from adsci.combine.source import COMBINED_SOURCE
from adsci.data.files import coerce_date_columns
from adsci.data.identifiers import select_all_sql

if TYPE_CHECKING:
    from adsci.app.sessions import Session
    from adsci.app.store import WorkspaceStore
    from adsci.config import Settings
    from adsci.llm.registry import ModelRegistry

log = logging.getLogger(__name__)

PREF_AI_BRIEFING = "ai_briefing"
MAX_TABLES = 4
LOAD_ROWS = 200_000
REWORD_TIMEOUT_S = 60.0  # a slow or hung provider falls back to templates instead of holding "running"
MAX_ERROR_CHARS = 300
# Native threads (OpenMP, BLAS) the briefing's models may use. Planning runs in a worker thread next to the server, on
# a machine whose few (often shared) CPUs it can't own; with one thread per worker it ran about twice as fast as with
# the libraries' default of one per core, which oversubscribes the CPUs and makes the threads wait on each other.
BACKGROUND_THREADS = 1

TableKey = tuple[str, str, int | None]  # (source, table, row count)


def scan_tables(session: Session) -> tuple[list[TableKey], dict[tuple[str, str], str]]:
    """Every table of the session's available sources, sorted, and each uploaded table's load stamp
    ((source, table) -> ISO time). A source whose schema cannot be read is skipped."""
    out: list[TableKey] = []
    stamps: dict[tuple[str, str], str] = {}
    for name, src in list(session.sources.items()):
        try:
            infos = src.schema()
        except Exception as e:  # noqa: BLE001 - one broken source must not hide the others
            log.info("briefing: schema of source %s skipped: %s", name, e)
            continue
        for t in infos:
            out.append((name, t.name, t.row_count))
            if getattr(t, "loaded_at", None) is not None:
                stamps[(name, t.name)] = t.loaded_at.isoformat()
    return sorted(out, key=lambda k: (k[0], k[1], -1 if k[2] is None else k[2])), stamps


def list_tables(session: Session) -> list[TableKey]:
    """Every table of the session's available sources, sorted. A source whose schema cannot be read is skipped."""
    return scan_tables(session)[0]


def dataset_state(session: Session) -> list:
    """Each combined dataset's id, recipe and snapshot times (empty without datasets). A store read only."""
    svc = getattr(session, "combine", None)
    return svc.state() if svc is not None else []


def dataset_inputs(session: Session) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """("combined", view) -> the (source, table) of each of that dataset's direct inputs."""
    svc = getattr(session, "combine", None)
    if svc is None:
        return {}
    return {(COMBINED_SOURCE, view): refs for view, refs in svc.inputs_by_view().items()}


def _fingerprint(tables: list[TableKey], datasets: list | None = None,
                 stamps: dict[tuple[str, str], str] | None = None) -> str:
    payload: object = sorted(tables, key=str)
    # Without datasets or load stamps the fingerprint is what it always was, so no briefing is rebuilt needlessly.
    if datasets or stamps:
        payload = {"tables": payload, "datasets": datasets or []}
        if stamps:  # a re-upload with the same row count is new data too
            payload["loaded"] = sorted([s, t, at] for (s, t), at in stamps.items())
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def fingerprint(session: Session) -> str:
    """sha256 of the sorted (source, table, row_count) tuples of every available source, each uploaded table's
    load time, and each combined dataset's recipe and snapshot times, so a re-upload, an edit or a refresh
    builds a new briefing."""
    tables, stamps = scan_tables(session)
    return _fingerprint(tables, dataset_state(session), stamps)


def pick_tables(tables: list[TableKey],
                inputs: dict[tuple[str, str], list[tuple[str, str]]] | None = None) -> list[TableKey]:
    """At most ``MAX_TABLES`` tables: combined datasets first, then the largest tables.

    A picked dataset's direct inputs (``inputs``: ("combined", view) -> its inputs) are skipped: the dataset
    already holds them. Datasets that another dataset reads come after their readers, so a chain is briefed once,
    at its end. A table with the same name and row count as one already picked is taken to be a copy (the sample
    data is both uploaded files and a SQLite database) and is skipped."""
    inputs = inputs or {}
    read = {ref for refs in inputs.values() for ref in refs}
    by_size = sorted(tables, key=lambda k: -(k[2] or 0))  # stable: ties keep source order ("files" first)
    combined = sorted((k for k in by_size if k[0] == COMBINED_SOURCE), key=lambda k: (k[0], k[1]) in read)
    seen: set[tuple[str, int | None]] = set()
    skip: set[tuple[str, str]] = set()
    out: list[TableKey] = []
    for key in combined + [k for k in by_size if k[0] != COMBINED_SOURCE]:
        if (key[0], key[1]) in skip:
            continue
        ident = (key[1].rsplit(".", 1)[-1].lower(), key[2])
        if ident in seen:
            continue
        seen.add(ident)
        out.append(key)
        skip.update(inputs.get((key[0], key[1]), ()))
        if len(out) == MAX_TABLES:
            break
    return out


def _readable(e: BaseException) -> str:
    first = (str(e).strip().splitlines() or [type(e).__name__])[0]
    return f"The briefing could not be built: {first}"[:MAX_ERROR_CHARS]


def plan_findings(frames: list[TableFrame]):
    """The planner's ``plan_findings``, imported on first use: it pulls in plotly, sklearn and statsmodels, which
    would otherwise slow down every server start."""
    from adsci.briefing.planner import plan_findings as plan

    return plan(frames)


def headline_for(findings, labels=None) -> tuple[str, str]:
    from adsci.briefing.planner import headline_for as headline

    return headline(findings, labels)


def _plan_in_background(frames: list[TableFrame]):
    """Plan in this worker thread with native thread pools capped (the OpenMP cap is per thread, so it must be set
    here, not on the event loop's thread)."""
    with threadpool_limits(limits=BACKGROUND_THREADS):
        return plan_findings(frames)


class BriefingRunner:
    def __init__(self, settings: Settings, models: ModelRegistry, store: WorkspaceStore) -> None:
        self.settings = settings
        self.models = models
        self.store = store
        self._tasks: dict[str, asyncio.Task] = {}
        self._errors: dict[str, tuple[str, str]] = {}  # wid -> (fingerprint that failed, message)
        # A schedule that arrived during a build (the data changed again): rerun when the build ends.
        self._pending: dict[str, tuple[Session, bool]] = {}
        self._closing = False
        self._reruns: set[asyncio.Task] = set()  # strong references to the rerun schedules
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- scheduling ------------------------------------------------------------------------------

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """The event loop that sync (threadpool) routes schedule onto; set at app startup."""
        self._loop = loop

    def running(self, wid: str) -> bool:
        task = self._tasks.get(wid)
        return task is not None and not task.done()

    async def schedule(self, session: Session, force: bool = False) -> bool:
        """Start building the briefing unless one is being built, there is no data, or (without ``force``) the
        stored briefing or the last failure is for the current data. Returns whether a build started. A call that
        arrives during a build is remembered and run (with its ``force``) when that build ends."""
        self._loop = self._loop or asyncio.get_running_loop()
        wid = session.id
        if self._closing:
            return False
        if self.running(wid):
            prev = self._pending.get(wid)
            self._pending[wid] = (session, force or (prev is not None and prev[1]))
            return False
        try:
            (tables, stamps), datasets, stored = await asyncio.to_thread(
                lambda: (scan_tables(session), dataset_state(session), self.store.briefing(wid)))
        except Exception as e:  # noqa: BLE001 - scheduling is best-effort; a later request retries
            log.warning("briefing: could not check workspace %s: %s", wid, e)
            return False
        if self.running(wid):  # another schedule started while we read the tables
            prev = self._pending.get(wid)
            self._pending[wid] = (session, force or (prev is not None and prev[1]))
            return False
        if not tables or self._closing:
            return False
        fp = _fingerprint(tables, datasets, stamps)
        if stored is not None and self._load_briefing(wid, stored[1]) is None:
            stored = None  # unreadable (another version wrote it): rebuild it as if missing
        if not force and ((stored and stored[0] == fp) or self._errors.get(wid, ("",))[0] == fp):
            return False
        self._errors.pop(wid, None)
        task = asyncio.create_task(self._run(session, tables, fp), name=f"briefing:{wid}")
        self._tasks[wid] = task
        task.add_done_callback(lambda t: self._finished(wid, t))
        return True

    def _finished(self, wid: str, task: asyncio.Task) -> None:
        if self._tasks.get(wid) is task:
            self._tasks.pop(wid, None)
        pending = self._pending.pop(wid, None)
        if pending is not None and not self._closing and not task.cancelled():
            rerun = asyncio.ensure_future(self.schedule(*pending))
            self._reruns.add(rerun)
            rerun.add_done_callback(self._reruns.discard)

    def schedule_soon(self, session: Session, force: bool = False) -> Future | None:
        """``schedule`` from a sync route (a threadpool thread): hands it to the app's event loop."""
        if self._loop is None or self._loop.is_closed():
            return None
        return asyncio.run_coroutine_threadsafe(self.schedule(session, force), self._loop)

    def cancel(self, wid: str) -> None:
        """Stop a workspace's build (it is being deleted) and forget its state."""
        self._pending.pop(wid, None)
        task = self._tasks.pop(wid, None)
        if task is not None:
            task.cancel()
        self._errors.pop(wid, None)

    async def shutdown(self) -> None:
        self._closing = True
        self._pending.clear()
        tasks = [*self._tasks.values(), *self._reruns]
        self._tasks.clear()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # -- status ----------------------------------------------------------------------------------

    def status(self, session: Session) -> BriefingStatus:
        """The workspace's briefing state. Blocking (reads schemas and the store): call it in a thread."""
        if not list_tables(session):
            return BriefingStatus(state="empty")
        briefing = self._stored(session.id)
        if self.running(session.id):
            return BriefingStatus(state="running", briefing=briefing)
        failed = self._errors.get(session.id)
        if failed is not None:
            return BriefingStatus(state="error", briefing=briefing, error=failed[1])
        if briefing is not None:
            return BriefingStatus(state="ready", briefing=briefing)
        return BriefingStatus(state="empty")

    def _stored(self, wid: str) -> Briefing | None:
        row = self.store.briefing(wid)
        return None if row is None else self._load_briefing(wid, row[1])

    @staticmethod
    def _load_briefing(wid: str, data: dict) -> Briefing | None:
        try:
            return Briefing.model_validate(data)
        except ValidationError as e:  # written by another version: schedule treats it as missing and rebuilds
            log.warning("briefing: stored briefing of %s could not be loaded: %s", wid, e)
            return None

    # -- the build -------------------------------------------------------------------------------

    def _load(self, session: Session, tables: list[TableKey]) -> list[TableFrame]:
        picked = pick_tables(tables, dataset_inputs(session))
        partial, names = self._combined(session) if any(k[0] == COMBINED_SOURCE for k in picked) else (set(), {})
        frames: list[TableFrame] = []
        for source, table, rows in picked:
            src = session.sources.get(source)
            if src is None:
                continue
            sql = select_all_sql(table, src.dialect, LOAD_ROWS, quote_all=src.kind in ("file", "combined"))
            try:
                df = src.query(sql, limit=LOAD_ROWS)
                if src.kind != "file":  # uploaded files already have typed dates
                    coerce_date_columns(df)
            except Exception as e:  # noqa: BLE001 - one unreadable table must not sink the briefing
                log.info("briefing: table %s.%s skipped: %s", source, table, e)
                continue
            # A frame that hit the limit while the reported count is missing or no larger (an estimate, or an
            # engine without counts) is cut short: the planner must treat it as a sample of unknown size.
            truncated = len(df) >= LOAD_ROWS and (rows is None or rows <= len(df))
            # A dataset over a cut snapshot is a sample too, however many rows it has.
            truncated = truncated or (source == COMBINED_SOURCE and table in partial)
            label = names.get(table) if source == COMBINED_SOURCE else None
            frames.append(TableFrame(source, table, df, 0 if truncated else (rows or 0), truncated=truncated,
                                     label=label))
        if picked and not frames:
            raise RuntimeError("none of the tables could be read.")
        return frames

    @staticmethod
    def _combined(session: Session) -> tuple[set[str], dict[str, str]]:
        """(views of datasets built on a truncated snapshot, view -> dataset name)."""
        svc = getattr(session, "combine", None)
        if svc is None:
            return set(), {}
        try:
            datasets = svc.list()
        except Exception as e:  # noqa: BLE001 - statuses and names are a refinement; the briefing still runs
            log.info("briefing: combined datasets skipped: %s", e)
            return set(), {}
        return ({dataset_slug(d.name) for d in datasets if d.status == "partial"},
                {dataset_slug(d.name): d.name for d in datasets})

    async def _resolve(self, key: str | None):
        try:
            return await self.models.resolve(key)
        except Exception as e:  # noqa: BLE001 - no usable model means template wording
            log.info("briefing: no model for rewording (%s): %s", key, e)
            return None

    async def _run(self, session: Session, tables: list[TableKey], fp: str) -> None:
        wid = session.id
        try:
            frames = await asyncio.to_thread(self._load, session, tables)
            findings = await asyncio.to_thread(_plan_in_background, frames)
            headline, subtitle = headline_for(findings, {(f.source, f.table): f.label for f in frames if f.label})
            worded_by, model_id = "template", None
            if findings and not self.settings.public and await asyncio.to_thread(self.store.get_pref, PREF_AI_BRIEFING, True):
                resolved = await self._resolve(session.model_key)
                if resolved is not None:
                    adapter, model = resolved
                    try:
                        headline, worded, used = await asyncio.wait_for(
                            reword(findings, headline, adapter, model), REWORD_TIMEOUT_S)
                    except TimeoutError:
                        log.info("briefing: model rewording timed out after %ss; using templates", REWORD_TIMEOUT_S)
                        worded, used = {}, False
                    if used:
                        findings = [f.model_copy(update={"title": worded[f.id][0], "text": worded[f.id][1]})
                                    for f in findings]
                        worded_by, model_id = "model", model.id
            briefing = Briefing(fingerprint=fp, created_at=datetime.now(UTC), headline=headline, subtitle=subtitle,
                                findings=findings, worded_by=worded_by, model_id=model_id)

            def save() -> None:
                if self.store.get(wid) is not None:  # the workspace may have been deleted meanwhile
                    self.store.put_briefing(wid, fp, briefing.model_dump(mode="json"))

            await asyncio.to_thread(save)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - recorded as the briefing's error state
            log.exception("briefing: build failed for workspace %s", wid)
            self._errors[wid] = (fp, _readable(e))
