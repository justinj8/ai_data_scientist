"""SQLite persistence for saved workspaces.

Holds workspace metadata, database-source configs (Fernet-encrypted), conversation history, question records,
insights, briefings, combined-dataset recipes, snapshot metadata, business context and app preferences. One connection is shared across threads behind a lock.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from pydantic import BaseModel

from adsci.data.databases import ConnectionConfig

_SECRET_FIELDS = ("password", "credentials_json", "url")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, model_key TEXT);
CREATE TABLE IF NOT EXISTS sources(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL, kind TEXT NOT NULL, config_enc BLOB NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, name));
CREATE TABLE IF NOT EXISTS messages(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, json TEXT NOT NULL, PRIMARY KEY (workspace_id, seq));
CREATE TABLE IF NOT EXISTS questions(
    id TEXT NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL, json TEXT NOT NULL, PRIMARY KEY (workspace_id, id));
CREATE TABLE IF NOT EXISTS insights(
    id TEXT NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL, json TEXT NOT NULL, PRIMARY KEY (workspace_id, ord));
CREATE TABLE IF NOT EXISTS briefings(
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL, created_at TEXT NOT NULL, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, json TEXT);
CREATE TABLE IF NOT EXISTS datasets(
    id TEXT NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL, json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, id));
CREATE TABLE IF NOT EXISTS contexts(
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    key TEXT NOT NULL, json TEXT NOT NULL, taken_at TEXT NOT NULL, PRIMARY KEY (workspace_id, key));
"""


_COLS = "id, name, created_at, updated_at, model_key, owner"


class WorkspaceRow(BaseModel):
    id: str
    name: str
    created_at: datetime
    updated_at: datetime
    model_key: str | None = None
    owner: str | None = None  # the visitor id in public mode; None in local mode


def _split_dataset(raw: str) -> tuple[Any, dict]:
    """A stored dataset's (recipe, meta). Rows written before meta existed hold the bare recipe."""
    obj = json.loads(raw)
    if isinstance(obj, dict) and set(obj) == {"recipe", "meta"}:
        return obj["recipe"], obj["meta"] or {}
    return obj, {}


def _now() -> str:
    return datetime.now(UTC).isoformat()


class WorkspaceStore:
    def __init__(self, path: Path, key: bytes):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = Fernet(key)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        if "owner" not in {r[1] for r in self._conn.execute("PRAGMA table_info(workspaces)")}:
            self._conn.execute("ALTER TABLE workspaces ADD COLUMN owner TEXT")
        self._conn.commit()

    # -- helpers ---------------------------------------------------------------------------------

    def _run(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, params)

    def _all(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _one(self, sql: str, params: tuple = ()) -> tuple | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    @staticmethod
    def _row(r: tuple) -> WorkspaceRow:
        return WorkspaceRow(id=r[0], name=r[1], created_at=r[2], updated_at=r[3], model_key=r[4],
                            owner=r[5])

    # -- workspaces ------------------------------------------------------------------------------

    def list(self, owner: str | None = None) -> list[WorkspaceRow]:
        """All workspaces, or only the ones this owner holds."""
        where, params = ("WHERE owner = ?", (owner,)) if owner is not None else ("", ())
        rows = self._all(
            f"SELECT {_COLS} FROM workspaces {where} ORDER BY updated_at DESC, rowid DESC", params
        )
        return [self._row(r) for r in rows]

    def count_owned(self, owner: str) -> int:
        return self._one("SELECT COUNT(*) FROM workspaces WHERE owner = ?", (owner,))[0]  # type: ignore[index]

    def idle_since(self, cutoff: datetime) -> list[str]:
        """Ids of workspaces last updated before the cutoff."""
        rows = self._all("SELECT id FROM workspaces WHERE updated_at < ?", (cutoff.astimezone(UTC).isoformat(),))
        return [r[0] for r in rows]

    def create(self, name: str, wid: str | None = None, owner: str | None = None) -> WorkspaceRow:
        wid = wid or secrets.token_hex(8)
        now = _now()
        self._run(
            "INSERT INTO workspaces(id, name, created_at, updated_at, model_key, owner) VALUES (?, ?, ?, ?, NULL, ?)",
            (wid, name, now, now, owner),
        )
        return self.get(wid)  # type: ignore[return-value]

    def get(self, wid: str) -> WorkspaceRow | None:
        r = self._one(f"SELECT {_COLS} FROM workspaces WHERE id = ?", (wid,))
        return self._row(r) if r else None

    def update(self, wid: str, *, name: str | None = None, model_key: str | None = None) -> WorkspaceRow:
        if self.get(wid) is None:
            raise KeyError(wid)
        if name is not None:
            self._run("UPDATE workspaces SET name = ? WHERE id = ?", (name, wid))
        if model_key is not None:
            self._run("UPDATE workspaces SET model_key = ? WHERE id = ?", (model_key, wid))
        self.touch(wid)
        return self.get(wid)  # type: ignore[return-value]

    def touch(self, wid: str) -> None:
        self._run("UPDATE workspaces SET updated_at = ? WHERE id = ?", (_now(), wid))

    def delete(self, wid: str) -> None:
        self._run("DELETE FROM workspaces WHERE id = ?", (wid,))

    def copy_rows(self, src_wid: str, dst_wid: str) -> None:
        """Copy sources, messages, questions, insights, the briefing, datasets, snapshot metadata and the business
        context; the destination
        must already exist."""
        with self._lock, self._conn:
            for table, cols in (
                ("sources", "name, kind, config_enc, created_at"),
                ("messages", "seq, json"),
                ("questions", "id, created_at, json"),
                ("insights", "id, ord, json"),
                ("briefings", "fingerprint, created_at, json"),
                ("datasets", "id, name, json, created_at, updated_at"),
                ("snapshots", "key, json, taken_at"),
                ("contexts", "json, updated_at"),
            ):
                self._conn.execute(
                    f"INSERT INTO {table} (workspace_id, {cols}) SELECT ?, {cols} FROM {table} "
                    "WHERE workspace_id = ? ORDER BY rowid",
                    (dst_wid, src_wid),
                )

    # -- sources ---------------------------------------------------------------------------------

    def put_source(self, wid: str, name: str, cfg: ConnectionConfig) -> None:
        payload = cfg.model_dump(mode="json")
        for field in _SECRET_FIELDS:  # model_dump masks SecretStr, so write the real values back
            secret = getattr(cfg, field)
            payload[field] = secret.get_secret_value() if secret else None
        enc = self._fernet.encrypt(json.dumps(payload).encode())
        self._run(
            "INSERT INTO sources VALUES (?, ?, ?, ?, ?) ON CONFLICT(workspace_id, name) DO UPDATE SET "
            "kind = excluded.kind, config_enc = excluded.config_enc",
            (wid, name, cfg.engine, enc, _now()),
        )

    def delete_source(self, wid: str, name: str) -> None:
        self._run("DELETE FROM sources WHERE workspace_id = ? AND name = ?", (wid, name))

    def sources(self, wid: str) -> list[tuple[str, ConnectionConfig]]:
        rows = self._all("SELECT name, config_enc FROM sources WHERE workspace_id = ? ORDER BY rowid", (wid,))
        return [
            (n, ConnectionConfig.model_validate(json.loads(self._fernet.decrypt(enc)))) for n, enc in rows
        ]

    # -- conversation, questions, insights, briefing ---------------------------------------------

    def save_messages(self, wid: str, messages: list[dict]) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM messages WHERE workspace_id = ?", (wid,))
            self._conn.executemany(
                "INSERT INTO messages VALUES (?, ?, ?)",
                [(wid, i, json.dumps(m)) for i, m in enumerate(messages)],
            )

    def load_messages(self, wid: str) -> list[dict]:
        rows = self._all("SELECT json FROM messages WHERE workspace_id = ? ORDER BY seq", (wid,))
        return [json.loads(r[0]) for r in rows]

    def put_question(self, wid: str, qid: str, record: dict) -> None:
        self._run(
            "INSERT INTO questions VALUES (?, ?, ?, ?) ON CONFLICT(workspace_id, id) DO UPDATE SET "
            "json = excluded.json",
            (qid, wid, _now(), json.dumps(record)),
        )

    def questions(self, wid: str) -> list[dict]:
        rows = self._all("SELECT json FROM questions WHERE workspace_id = ? ORDER BY rowid", (wid,))
        return [json.loads(r[0]) for r in rows]

    def save_insights(self, wid: str, insights: list[dict]) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM insights WHERE workspace_id = ?", (wid,))
            self._conn.executemany(
                "INSERT INTO insights VALUES (?, ?, ?, ?)",
                [(str(i.get("id", idx)), wid, idx, json.dumps(i)) for idx, i in enumerate(insights)],
            )

    def insights(self, wid: str) -> list[dict]:
        rows = self._all("SELECT json FROM insights WHERE workspace_id = ? ORDER BY ord", (wid,))
        return [json.loads(r[0]) for r in rows]

    def put_briefing(self, wid: str, fingerprint: str, data: dict) -> None:
        self._run(
            "INSERT INTO briefings VALUES (?, ?, ?, ?) ON CONFLICT(workspace_id) DO UPDATE SET "
            "fingerprint = excluded.fingerprint, created_at = excluded.created_at, json = excluded.json",
            (wid, fingerprint, _now(), json.dumps(data)),
        )

    def briefing(self, wid: str) -> tuple[str, dict] | None:
        r = self._one("SELECT fingerprint, json FROM briefings WHERE workspace_id = ?", (wid,))
        return (r[0], json.loads(r[1])) if r else None

    # -- combined datasets and snapshots ---------------------------------------------------------

    def put_dataset(self, wid: str, id: str, name: str, recipe: dict, meta: dict | None = None) -> None:  # noqa: A002 - the column's name
        """Upsert a dataset. ``meta`` (row count, column types...) is kept beside the recipe, never inside it."""
        now = _now()
        self._run(
            "INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(workspace_id, id) DO UPDATE SET "
            "name = excluded.name, json = excluded.json, updated_at = excluded.updated_at",
            (id, wid, name, json.dumps({"recipe": recipe, "meta": meta or {}}), now, now),
        )

    def set_dataset_meta(self, wid: str, id: str, meta: dict) -> None:  # noqa: A002
        """Replace a dataset's meta only (a refresh): the recipe and ``updated_at`` stay."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT json FROM datasets WHERE workspace_id = ? AND id = ?", (wid, id)
            ).fetchone()
            if row is None:
                return
            recipe, _ = _split_dataset(row[0])
            self._conn.execute("UPDATE datasets SET json = ? WHERE workspace_id = ? AND id = ?",
                               (json.dumps({"recipe": recipe, "meta": meta}), wid, id))

    def datasets(self, wid: str) -> list[dict]:
        rows = self._all(
            "SELECT id, name, json, created_at, updated_at FROM datasets WHERE workspace_id = ? ORDER BY rowid", (wid,)
        )
        out = []
        for i, n, j, c, u in rows:
            recipe, meta = _split_dataset(j)
            out.append({"id": i, "name": n, "recipe": recipe, "meta": meta, "created_at": c, "updated_at": u})
        return out

    def delete_dataset(self, wid: str, id: str) -> None:  # noqa: A002
        self._run("DELETE FROM datasets WHERE workspace_id = ? AND id = ?", (wid, id))

    def put_snapshot(self, wid: str, key: str, meta: dict, taken_at: datetime | str) -> None:
        stamp = taken_at.isoformat() if isinstance(taken_at, datetime) else taken_at
        self._run(
            "INSERT INTO snapshots VALUES (?, ?, ?, ?) ON CONFLICT(workspace_id, key) DO UPDATE SET "
            "json = excluded.json, taken_at = excluded.taken_at",
            (wid, key, json.dumps(meta), stamp),
        )

    def snapshots(self, wid: str) -> dict[str, dict]:
        """Snapshot key -> its metadata, with ``taken_at`` as stored."""
        rows = self._all("SELECT key, json, taken_at FROM snapshots WHERE workspace_id = ? ORDER BY rowid", (wid,))
        return {k: {**json.loads(j), "taken_at": t} for k, j, t in rows}

    def delete_snapshot(self, wid: str, key: str) -> None:
        self._run("DELETE FROM snapshots WHERE workspace_id = ? AND key = ?", (wid, key))

    # -- business context ------------------------------------------------------------------------

    def put_context(self, wid: str, data: dict) -> None:
        self._run(
            "INSERT INTO contexts VALUES (?, ?, ?) ON CONFLICT(workspace_id) DO UPDATE SET "
            "json = excluded.json, updated_at = excluded.updated_at",
            (wid, json.dumps(data), _now()),
        )

    def context(self, wid: str) -> dict | None:
        r = self._one("SELECT json FROM contexts WHERE workspace_id = ?", (wid,))
        return json.loads(r[0]) if r else None

    # -- prefs -----------------------------------------------------------------------------------

    def get_pref(self, key: str, default: Any = None) -> Any:
        r = self._one("SELECT json FROM prefs WHERE key = ?", (key,))
        return json.loads(r[0]) if r else default

    def delete_pref(self, key: str) -> None:
        self._run("DELETE FROM prefs WHERE key = ?", (key,))

    def set_pref(self, key: str, value: Any) -> None:
        self._run(
            "INSERT INTO prefs VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET json = excluded.json",
            (key, json.dumps(value)),
        )
