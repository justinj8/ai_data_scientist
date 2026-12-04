"""Caps for the public demo: workspaces per visitor, bytes per file and per workspace, and an idle sweep."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from adsci.app.sessions import SessionManager
from adsci.app.store import WorkspaceStore

MAX_WORKSPACES = 3
PUBLIC_FILE_BYTES = 25 * 1024 * 1024
PUBLIC_WORKSPACE_BYTES = 100 * 1024 * 1024
LOCAL_FILE_BYTES = 200 * 1024 * 1024
IDLE_TTL = timedelta(hours=24)
SWEEP_INTERVAL_S = 900

log = logging.getLogger(__name__)


def max_upload_bytes(settings) -> int:
    return PUBLIC_FILE_BYTES if settings.public else LOCAL_FILE_BYTES


def workspace_bytes(session_dir: Path) -> int:
    """Total size of every file under a workspace's directory."""
    if not session_dir.exists():
        return 0
    return sum(p.stat().st_size for p in session_dir.rglob("*") if p.is_file())


def sweep_idle(sessions: SessionManager, store: WorkspaceStore, now: datetime) -> int:
    """Delete owned workspaces idle past the TTL, with their files. Local (ownerless) rows are never swept."""
    swept = 0
    for wid in store.idle_since(now - IDLE_TTL):
        row = store.get(wid)
        if row is None or row.owner is None:
            continue
        try:
            sessions.delete(wid)
        except Exception:  # noqa: BLE001 - one bad workspace must not stop the rest
            log.warning("could not sweep workspace %s", wid, exc_info=True)
            continue
        swept += 1
    return swept
