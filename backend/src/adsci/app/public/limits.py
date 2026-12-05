"""Caps for the public demo: workspaces per visitor, bytes per file and per workspace, and an idle sweep."""

from __future__ import annotations

import logging
from collections.abc import Callable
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


def board_bytes(insights) -> int:
    """What a workspace's pinned charts take in the store."""
    return sum(len(i.model_dump_json()) for i in insights)


def used_bytes(session) -> int:
    """A public workspace's share of the volume: its files plus its pinned charts (kept in the shared store)."""
    return workspace_bytes(session.dir) + board_bytes(session.insights)


FULL = "This workspace is full ({mb} MB). Remove a file or a pinned chart, or start a new workspace."


def sweep_idle(
    sessions: SessionManager,
    store: WorkspaceStore,
    now: datetime,
    cancel_briefing: Callable[[str], None] | None = None,
) -> int:
    """Delete owned workspaces idle past the TTL, with their files. Local (ownerless) rows are never swept.
    ``cancel_briefing`` stops a workspace's briefing build first, as deleting it from the UI does."""
    swept = 0
    for wid in store.idle_since(now - IDLE_TTL):
        row = store.get(wid)
        if row is None or row.owner is None:
            continue
        try:
            if cancel_briefing is not None:
                cancel_briefing(wid)
            sessions.delete(wid)
        except Exception:  # noqa: BLE001 - one bad workspace must not stop the rest
            log.warning("could not sweep workspace %s", wid, exc_info=True)
            continue
        swept += 1
    return swept
