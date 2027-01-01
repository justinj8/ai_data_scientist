"""Workspace sessions: data sources, kernel, conversation history and pinned insights."""

from __future__ import annotations

import asyncio
import logging
import secrets
import shutil
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import SecretStr, ValidationError

from adsci.app.public.connections import check_public_connection, is_sample_db, needs_secret, without_secrets
from adsci.app.store import WorkspaceRow, WorkspaceStore
from adsci.auth.store import load_store_key
from adsci.config import Settings
from adsci.context.models import WorkspaceContext
from adsci.data.base import DataSource
from adsci.data.databases import ConnectionConfig, ConnectionFailed, SQLAlchemyDataSource
from adsci.data.files import FileDataSource
from adsci.kernel.pool import KernelUserPool

REENTER_SECRET = "Passwords and keys aren't saved on the public demo. Reconnect to enter yours again."

log = logging.getLogger(__name__)

FILES_SOURCE = "files"
DEFAULT_NAME = "My workspace"
MAX_NAME = 80


def datamap_pref(wid: str) -> str:
    """The prefs key of a workspace's data map card positions."""
    return f"datamap:{wid}"


def _now() -> datetime:
    return datetime.now(UTC)


def _why(e: ValidationError) -> str:
    err = e.errors()[0]
    loc = ".".join(map(str, err["loc"])) or "row"
    return f"{e.error_count()} error(s), first at {loc}: {err['msg']}"


def _load_rows(wid: str, table: str, model: Any, rows: list[dict]) -> tuple[list[Any], list[dict]]:
    """Stored rows as models, plus the raw rows that no longer validate. Each unloadable row is logged and kept
    raw so the next replace-all save writes it back instead of erasing it."""
    good, bad = [], []
    for r in rows:
        try:
            good.append(model.model_validate(r))
        except ValidationError as e:
            log.warning("Workspace %s: %s row %r could not be loaded and is kept unchanged (%s)",
                        wid, table, r.get("id") if isinstance(r, dict) else None, _why(e))
            bad.append(r)
    return good, bad


def _load_history(wid: str, rows: list[dict]) -> tuple[list[Any], list[dict]]:
    """The longest loadable prefix of the conversation that ends on a finished answer, and the raw rest.

    Messages after the first unloadable one are kept raw (not loaded), so the conversation never has a gap; the
    prefix is also cut back to the last answer so no tool call is left without its result."""
    from adsci.llm.types import Message

    history: list[Message] = []
    for seq, r in enumerate(rows):
        try:
            history.append(Message.model_validate(r))
        except ValidationError as e:
            log.warning("Workspace %s: message seq %d could not be loaded; it and the %d message(s) after it "
                        "are kept unchanged but left out of the conversation (%s)",
                        wid, seq, len(rows) - seq - 1, _why(e))
            break
    else:
        return history, []
    end = max((i + 1 for i, m in enumerate(history) if m.role == "assistant" and not m.tool_calls), default=0)
    return history[:end], rows[end:]


def _dump(x: Any) -> Any:
    return x.model_dump(mode="json") if hasattr(x, "model_dump") else x


@dataclass
class Session:
    id: str
    dir: Path
    settings: Settings
    name: str = DEFAULT_NAME
    model_key: str | None = None
    unavailable: dict[str, str] = field(default_factory=dict)  # source name -> scrubbed error
    sources: dict[str, DataSource] = field(default_factory=dict)
    history: list[Any] = field(default_factory=list)
    insights: list[Any] = field(default_factory=list)
    questions: list[Any] = field(default_factory=list)
    # Stored rows that could not be loaded (e.g. written by another version); saved back unchanged, never erased.
    unloaded_messages: list[dict] = field(default_factory=list)
    unloaded_insights: list[dict] = field(default_factory=list)
    model_id: str | None = None
    notebook: Any = None
    kernel: Any = None
    kernel_starting: Any = None  # the asyncio.Task starting ``kernel``, while it starts
    kernel_user: str | None = None
    kernel_pool: KernelUserPool | None = None
    context: WorkspaceContext = field(default_factory=WorkspaceContext)  # the user's business context
    combine: Any = None  # CombineService: the workspace's combined datasets (set when the session is built)
    internal_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    last_active: datetime = field(default_factory=_now)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def files(self) -> FileDataSource:
        src = self.sources.get(FILES_SOURCE)
        if src is None:
            src = FileDataSource(
                FILES_SOURCE,
                self.dir / "files.duckdb",
                row_limit=self.settings.sql_row_limit,
                max_limit=self.settings.analysis_row_limit,
                timeout_s=self.settings.sql_timeout_s,
            )
            self.sources[FILES_SOURCE] = src
        return src  # type: ignore[return-value]

    def get_source(self, name: str) -> DataSource:
        try:
            return self.sources[name]
        except KeyError:
            available = ", ".join(sorted(self.sources)) or "none"
            raise KeyError(f"Unknown data source '{name}'. Available sources: {available}.") from None

    @property
    def kernel_is_new(self) -> bool:
        """True when earlier questions exist but no kernel is running (its variables are gone)."""
        return self.kernel is None and bool(self.questions)

    def touch(self) -> None:
        self.last_active = _now()

    def stop_kernel(self) -> bool:
        """Free the kernel's memory; it restarts on the next Python step (variables are lost)."""
        starting, self.kernel_starting = self.kernel_starting, None
        if starting is not None and not starting.done():
            # Called from worker threads too: cancel on the task's own loop. Its cleanup stops what it had started.
            starting.get_loop().call_soon_threadsafe(starting.cancel)
        if self.kernel is None:
            return False
        workdir = getattr(self.kernel, "workdir", None)
        try:
            self.kernel.close_sync()
        except Exception:  # noqa: BLE001 - closing is best-effort
            pass
        self.kernel = None
        if self.kernel_pool is not None:
            self.kernel_pool.release(self.kernel_user, workdir)
        self.kernel_user = None
        return True

    def close(self) -> None:
        self.stop_kernel()
        for src in self.sources.values():
            try:
                src.close()
            except Exception:  # noqa: BLE001 - closing is best-effort
                pass
        self.sources.clear()


class SessionManager:
    def __init__(self, settings: Settings, store: WorkspaceStore | None = None) -> None:
        self.settings = settings
        self.store = store or WorkspaceStore(settings.data_dir / "adsci.db", load_store_key(settings))
        self._sessions: dict[str, Session] = {}
        self.kernel_pool = KernelUserPool(settings.kernel_users)
        self._lock = threading.Lock()  # guards the session cache only
        self._names = threading.RLock()  # serialises name picking with the write that uses the name

    # -- naming ----------------------------------------------------------------------------------

    def _unique_name(self, name: str, exclude: str | None = None, owner: str | None = None) -> str:
        taken = {w.name for w in self.store.list(owner) if w.id != exclude}
        if name not in taken:
            return name
        n = 2
        while True:
            suffix = f" {n}"
            candidate = name[: MAX_NAME - len(suffix)] + suffix
            if candidate not in taken:
                return candidate
            n += 1

    def _dir(self, wid: str) -> Path:
        return self.settings.data_dir / "workspaces" / wid

    # -- lookup ----------------------------------------------------------------------------------

    def row(self, wid: str) -> WorkspaceRow:
        row = self.store.get(wid)
        if row is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")
        return row

    def peek(self, wid: str) -> Session | None:
        """The cached session, or None. Never builds one (no store read, no database connections)."""
        with self._lock:
            return self._sessions.get(wid)

    def get(self, wid: str) -> Session:
        with self._lock:
            s = self._sessions.get(wid)
        if s is None:
            built = self._build(self.row(wid))  # slow I/O: never under the cache lock
            with self._lock:
                s = self._sessions.setdefault(wid, built)
            if s is not built:
                built.close()  # another thread got there first
        s.touch()
        return s

    def _build(self, row: WorkspaceRow) -> Session:
        """A session for a stored workspace: its DuckDB files, saved database sources, conversation, question
        records and insights. Everything is restored before the session is cached, so no write-through can
        replace stored rows with empty lists."""
        from adsci.agent.orchestrator import QuestionRecord
        from adsci.app.routes.insights import Insight

        d = self._dir(row.id)
        d.mkdir(parents=True, exist_ok=True)
        s = Session(id=row.id, dir=d, settings=self.settings, name=row.name, model_key=row.model_key,
                    kernel_pool=self.kernel_pool)
        if (d / "files.duckdb").exists():
            s.files  # noqa: B018 - opens the existing database and registers it as a source
        for name, cfg in self.store.sources(row.id):
            if self.settings.public and needs_secret(cfg) and not is_sample_db(cfg, self.settings):
                s.unavailable[name] = REENTER_SECRET  # never saved here, so don't even try (and don't connect)
                continue
            try:
                s.sources[name] = self._open_source(name, cfg)
            except ConnectionFailed as e:
                s.unavailable[name] = str(e)
        self._restore_datasets(s)
        s.history, s.unloaded_messages = _load_history(row.id, self.store.load_messages(row.id))
        # Unloadable question rows simply stay in the table: questions are saved by upsert, never replace-all.
        s.questions, _ = _load_rows(row.id, "question", QuestionRecord, self.store.questions(row.id))
        s.insights, s.unloaded_insights = _load_rows(row.id, "insight", Insight, self.store.insights(row.id))
        s.context = self._load_context(row.id)
        for n, ins in enumerate(s.insights):
            ins.order = n
        return s

    def _load_context(self, wid: str) -> WorkspaceContext:
        raw = self.store.context(wid)
        if raw is None:
            return WorkspaceContext()
        try:
            return WorkspaceContext.model_validate(raw)
        except ValidationError as e:
            # Kept in the store untouched until the user saves a new context; the agent works without it meanwhile.
            log.warning("Workspace %s: business context could not be loaded (%s)", wid, _why(e))
            return WorkspaceContext()

    def save_context(self, s: Session, ctx: WorkspaceContext) -> None:
        """Write the context through, then make it the session's."""
        self.store.put_context(s.id, ctx.model_dump(mode="json"))
        s.context = ctx
        self.store.touch(s.id)

    def _restore_datasets(self, s: Session) -> None:
        """Attach the combined-dataset service, recreate missing views and register the ``combined`` source."""
        from adsci.combine.service import CombineService

        s.combine = CombineService(s, self.store)
        try:
            s.combine.restore()
        except Exception:  # noqa: BLE001 - a broken dataset must never stop the workspace opening
            log.exception("Workspace %s: combined datasets could not be restored", s.id)

    def _open_source(self, name: str, cfg: ConnectionConfig) -> SQLAlchemyDataSource:
        """Open a database source and check that it answers; raises ConnectionFailed (scrubbed) if not.
        In public mode only connections the demo allows are opened, pinned to the address checked."""
        if self.settings.public:
            cfg = check_public_connection(cfg, self.settings)
        src = SQLAlchemyDataSource(name, cfg, self.settings)
        try:
            src.test_connection()
        except ConnectionFailed:
            src.close()
            raise
        return src

    def reconnect(self, s: Session, name: str, password: str | None = None,
                  credentials_json: str | None = None) -> SQLAlchemyDataSource:
        """Reopen a saved database source, optionally with a new password. On success the source leaves
        ``unavailable`` and its config is saved; on failure nothing changes and ConnectionFailed is raised."""
        cfg = dict(self.store.sources(s.id)).get(name)
        if cfg is None:
            raise HTTPException(status_code=404, detail=f"No saved database source named '{name}'.")
        if password is not None:
            cfg = cfg.model_copy(update={"password": SecretStr(password)})
        if credentials_json is not None:
            cfg = cfg.model_copy(update={"credentials_json": SecretStr(credentials_json)})
        src = self._open_source(name, cfg)
        old = s.sources.pop(name, None)
        if old is not None:
            old.close()
        s.sources[name] = src
        s.unavailable.pop(name, None)
        self.store.put_source(s.id, name, self.storable(cfg))
        return src

    def storable(self, cfg: ConnectionConfig) -> ConnectionConfig:
        """The config to save: in public mode, a visitor's secrets stay in memory only (the sample's are public)."""
        if self.settings.public and not is_sample_db(cfg, self.settings):
            return without_secrets(cfg)
        return cfg

    # -- lifecycle -------------------------------------------------------------------------------

    def create(self, name: str = DEFAULT_NAME, owner: str | None = None) -> Session:
        with self._names:
            row = self.store.create(self._unique_name(name, owner=owner), owner=owner)
        return self.get(row.id)

    def ensure_default(self, owner: str | None = None) -> list[WorkspaceRow]:
        """All workspaces (an owner's own, in public mode); a first launch seeds exactly one "My workspace"."""
        with self._names:
            if not self.store.list(owner):
                self.store.create(DEFAULT_NAME, owner=owner)
        return self.store.list(owner)

    def rename(self, wid: str, name: str) -> WorkspaceRow:
        self.row(wid)
        with self._names:
            row = self.store.update(wid, name=self._unique_name(name, exclude=wid, owner=self.row(wid).owner))
        with self._lock:
            if wid in self._sessions:
                self._sessions[wid].name = row.name
        return row

    def set_model(self, wid: str, key: str | None) -> WorkspaceRow:
        self.row(wid)
        row = self.store.update(wid, model_key=key)
        with self._lock:
            if wid in self._sessions:
                self._sessions[wid].model_key = row.model_key
        return row

    def save_question(self, s: Session, record: Any) -> None:
        """Write through a finished question: its record and the whole conversation history."""
        self.store.put_question(s.id, record.id, record.model_dump(mode="json"))
        self._save_messages(s)
        self.store.touch(s.id)

    def save_insights(self, s: Session) -> None:
        """Write through the insights board in display order; unloadable stored rows follow, unchanged."""
        ordered = sorted(s.insights, key=lambda i: i.order)
        self.store.save_insights(s.id, [_dump(i) for i in ordered] + s.unloaded_insights)

    def _save_messages(self, s: Session) -> None:
        """Replace the stored conversation; unloadable stored messages follow, unchanged."""
        self.store.save_messages(s.id, [_dump(m) for m in s.history] + s.unloaded_messages)

    def persist(self, s: Session) -> None:
        """Write the conversation history, question records and pinned insights to the store."""
        self._save_messages(s)
        for q in s.questions:
            record = _dump(q)
            self.store.put_question(s.id, record["id"], record)
        self.save_insights(s)

    def duplicate(self, wid: str) -> Session:
        src = self.get(wid)
        self.persist(src)
        if FILES_SOURCE in src.sources:
            src.files.checkpoint()
        with self._names:
            owner = self.row(wid).owner
            new = self.store.create(self._unique_name(f"{src.name[: MAX_NAME - 5]} copy", owner=owner), owner=owner)
        try:
            shutil.copytree(src.dir, self._dir(new.id))
            self.store.copy_rows(src.id, new.id)
            layout = self.store.get_pref(datamap_pref(src.id))
            if layout is not None:
                self.store.set_pref(datamap_pref(new.id), layout)
            for name, cfg in self.store.sources(new.id):
                # A source stored inside the workspace folder (the sample SQLite file) moves with the copy.
                if cfg.engine == "sqlite" and cfg.database and cfg.database.startswith(str(src.dir)):
                    moved = cfg.database.replace(str(src.dir), str(self._dir(new.id)), 1)
                    self.store.put_source(new.id, name, cfg.model_copy(update={"database": moved}))
        except Exception:
            self.store.delete(new.id)
            self.store.delete_pref(datamap_pref(new.id))
            shutil.rmtree(self._dir(new.id), ignore_errors=True)
            raise
        copy = self.get(new.id)
        copy.combine.gc()  # the copy keeps only the snapshots its own datasets read
        return copy

    def close(self, wid: str) -> None:
        """Release the workspace's kernel and connections; its files and saved data stay."""
        with self._lock:
            s = self._sessions.pop(wid, None)
        if s is not None:
            s.close()

    def delete(self, wid: str) -> None:
        """Remove the stored row first, so a request racing the delete (a briefing poll) gets 404 instead of
        rebuilding a half-deleted session; then release the session and remove its files."""
        self.row(wid)
        self.store.delete(wid)
        self.store.delete_pref(datamap_pref(wid))
        self.close(wid)
        shutil.rmtree(self._dir(wid), ignore_errors=True)

    def close_all(self) -> None:
        for wid in list(self._sessions):
            self.close(wid)

    def reap_idle(self, now: datetime) -> int:
        """Stop the kernels of idle sessions. Sessions themselves (data, history, board) are kept."""
        cutoff = now - timedelta(minutes=self.settings.session_idle_minutes)
        with self._lock:
            idle = [s for s in self._sessions.values() if s.last_active < cutoff and not s.lock.locked()]
        return sum(s.stop_kernel() for s in idle)
