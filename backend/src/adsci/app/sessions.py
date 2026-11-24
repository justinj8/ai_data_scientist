"""Workspace sessions: data sources, kernel, conversation history and pinned insights."""

from __future__ import annotations

import asyncio
import secrets
import shutil
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import SecretStr, ValidationError

from adsci.app.store import WorkspaceRow, WorkspaceStore
from adsci.auth.store import load_store_key
from adsci.config import Settings
from adsci.data.base import DataSource
from adsci.data.databases import ConnectionConfig, ConnectionFailed, SQLAlchemyDataSource
from adsci.data.files import FileDataSource
from adsci.kernel.pool import KernelUserPool

FILES_SOURCE = "files"
DEFAULT_NAME = "My workspace"
MAX_NAME = 80


def _now() -> datetime:
    return datetime.now(UTC)


def _validated(model: Any, rows: list[dict]) -> list[Any]:
    """Stored rows as models; a row that no longer validates is skipped rather than blocking the workspace."""
    out = []
    for r in rows:
        try:
            out.append(model.model_validate(r))
        except ValidationError:
            continue
    return out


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
    model_id: str | None = None
    notebook: Any = None
    kernel: Any = None
    kernel_user: str | None = None
    kernel_pool: KernelUserPool | None = None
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
        if self.kernel is None:
            return False
        try:
            self.kernel.close_sync()
        except Exception:  # noqa: BLE001 - closing is best-effort
            pass
        self.kernel = None
        if self.kernel_pool is not None:
            self.kernel_pool.release(self.kernel_user)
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

    def _unique_name(self, name: str, exclude: str | None = None) -> str:
        taken = {w.name for w in self.store.list() if w.id != exclude}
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
        from adsci.llm.types import Message

        d = self._dir(row.id)
        d.mkdir(parents=True, exist_ok=True)
        s = Session(id=row.id, dir=d, settings=self.settings, name=row.name, model_key=row.model_key,
                    kernel_pool=self.kernel_pool)
        if (d / "files.duckdb").exists():
            s.files  # noqa: B018 - opens the existing database and registers it as a source
        for name, cfg in self.store.sources(row.id):
            try:
                s.sources[name] = self._open_source(name, cfg)
            except ConnectionFailed as e:
                s.unavailable[name] = str(e)
        history = self.store.load_messages(row.id)
        s.history = _validated(Message, history)
        if len(s.history) != len(history):
            s.history = []  # a gap would leave tool calls without results; start the conversation afresh
        s.questions = _validated(QuestionRecord, self.store.questions(row.id))
        s.insights = _validated(Insight, self.store.insights(row.id))
        for n, ins in enumerate(s.insights):
            ins.order = n
        return s

    def _open_source(self, name: str, cfg: ConnectionConfig) -> SQLAlchemyDataSource:
        """Open a database source and check that it answers; raises ConnectionFailed (scrubbed) if not."""
        src = SQLAlchemyDataSource(name, cfg, self.settings)
        try:
            src.test_connection()
        except ConnectionFailed:
            src.close()
            raise
        return src

    def reconnect(self, s: Session, name: str, password: str | None = None) -> SQLAlchemyDataSource:
        """Reopen a saved database source, optionally with a new password. On success the source leaves
        ``unavailable`` and its config is saved; on failure nothing changes and ConnectionFailed is raised."""
        cfg = dict(self.store.sources(s.id)).get(name)
        if cfg is None:
            raise HTTPException(status_code=404, detail=f"No saved database source named '{name}'.")
        if password is not None:
            cfg = cfg.model_copy(update={"password": SecretStr(password)})
        src = self._open_source(name, cfg)
        old = s.sources.pop(name, None)
        if old is not None:
            old.close()
        s.sources[name] = src
        s.unavailable.pop(name, None)
        self.store.put_source(s.id, name, cfg)
        return src

    # -- lifecycle -------------------------------------------------------------------------------

    def create(self, name: str = DEFAULT_NAME) -> Session:
        with self._names:
            row = self.store.create(self._unique_name(name))
        return self.get(row.id)

    def ensure_default(self) -> list[WorkspaceRow]:
        """All workspaces; a first launch seeds exactly one "My workspace"."""
        with self._names:
            if not self.store.list():
                self.store.create(DEFAULT_NAME)
        return self.store.list()

    def rename(self, wid: str, name: str) -> WorkspaceRow:
        self.row(wid)
        with self._names:
            row = self.store.update(wid, name=self._unique_name(name, exclude=wid))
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
        self.store.save_messages(s.id, [m.model_dump(mode="json") for m in s.history])
        self.store.touch(s.id)

    def save_insights(self, s: Session) -> None:
        """Write through the insights board, in display order."""
        ordered = sorted(s.insights, key=lambda i: i.order)
        self.store.save_insights(s.id, [i.model_dump(mode="json") for i in ordered])

    def persist(self, s: Session) -> None:
        """Write the conversation history, question records and pinned insights to the store."""

        def dump(x: Any) -> Any:
            return x.model_dump(mode="json") if hasattr(x, "model_dump") else x

        self.store.save_messages(s.id, [dump(m) for m in s.history])
        for q in s.questions:
            record = dump(q)
            self.store.put_question(s.id, record["id"], record)
        self.store.save_insights(s.id, [dump(i) for i in s.insights])

    def duplicate(self, wid: str) -> Session:
        src = self.get(wid)
        self.persist(src)
        if FILES_SOURCE in src.sources:
            src.files.checkpoint()
        with self._names:
            new = self.store.create(self._unique_name(f"{src.name[: MAX_NAME - 5]} copy"))
        try:
            shutil.copytree(src.dir, self._dir(new.id))
            self.store.copy_rows(src.id, new.id)
            for name, cfg in self.store.sources(new.id):
                # A source stored inside the workspace folder (the sample SQLite file) moves with the copy.
                if cfg.engine == "sqlite" and cfg.database and cfg.database.startswith(str(src.dir)):
                    moved = cfg.database.replace(str(src.dir), str(self._dir(new.id)), 1)
                    self.store.put_source(new.id, name, cfg.model_copy(update={"database": moved}))
        except Exception:
            self.store.delete(new.id)
            shutil.rmtree(self._dir(new.id), ignore_errors=True)
            raise
        return self.get(new.id)

    def close(self, wid: str) -> None:
        """Release the workspace's kernel and connections; its files and saved data stay."""
        with self._lock:
            s = self._sessions.pop(wid, None)
        if s is not None:
            s.close()

    def delete(self, wid: str) -> None:
        self.row(wid)
        self.close(wid)
        shutil.rmtree(self._dir(wid), ignore_errors=True)
        self.store.delete(wid)

    def close_all(self) -> None:
        for wid in list(self._sessions):
            self.close(wid)

    def reap_idle(self, now: datetime) -> int:
        """Stop the kernels of idle sessions. Sessions themselves (data, history, board) are kept."""
        cutoff = now - timedelta(minutes=self.settings.session_idle_minutes)
        with self._lock:
            idle = [s for s in self._sessions.values() if s.last_active < cutoff and not s.lock.locked()]
        return sum(s.stop_kernel() for s in idle)
