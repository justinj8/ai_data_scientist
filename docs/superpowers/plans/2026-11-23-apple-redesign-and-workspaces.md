# AI Data Scientist v2: Mac-app redesign, automatic briefing, saved workspaces — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn v1 into a calm Mac-app-style product: a Spotlight canvas with Briefing, Ask and Board views, plus an automatic briefing, three new analyses, streaming answers and workspaces that survive restarts.

**Architecture:** The backend gains a SQLite `WorkspaceStore`. `SessionManager` becomes a write-through cache of open workspaces on top of it. A deterministic `adsci/briefing/` planner computes findings from tested analytics, and a model may optionally reword them, checked by numeric grounding. The frontend is rebuilt on Radix primitives, Motion, cmdk and dnd-kit around a per-workspace client store. Plotly and every view are lazy-loaded.

**Tech Stack:** FastAPI, stdlib `sqlite3` (WAL), Fernet, pandas, scipy, statsmodels and scikit-learn (all already installed). React 19, Vite 8, TS 7, Tailwind 4, react-query, `@radix-ui/*`, `motion`, `cmdk`, `@dnd-kit/*`, `sonner`, `@tanstack/react-virtual`, vitest.

**Spec:** `docs/superpowers/specs/2026-11-23-apple-redesign-and-workspaces-design.md`

## Global Constraints

- Branch `feat/v2-redesign`. No attribution lines in commit messages.
- New runtime deps only: `@radix-ui/*`, `motion`, `cmdk`, `@dnd-kit/*`, `sonner`, `@tanstack/react-virtual`. **No new backend dependencies.**
- Keep all v1 security behavior: SQL guard, DuckDB `enable_external_access=False`, the kernel sandbox (per-kernel users, `/internal` token, SandboxBoundaryMiddleware), TrustedHost, `proxy_headers=False`, and secret scrubbing. The internal kernel route stays `/internal/sessions/{sid}/sql`; only the public API is renamed.
- Every v1 test keeps passing, changed only for the `/api/sessions` → `/api/workspaces` rename.
- Fonts: `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", sans-serif`. Type scale 34/41 bold, 22/28 semibold, 17/22 semibold, 15/22, 14/19, 12/16. Numbers use `font-variant-numeric: tabular-nums`.
- Light colors:
  - Background and surfaces: bg `#f5f5f7`, surface `#fff`.
  - Text: label `#1d1d1f`, secondary `#6e6e73`, tertiary `#86868b`.
  - Lines and fills: separator `rgba(0,0,0,.08)`, fill `rgba(0,0,0,.05)`.
  - Accent and status: accent `#0071e3`, green text `#1d8a3a`, green fill `#34c759`, orange `#c35d00`, red `#d70015`.
- Dark colors: bg `#000`/`#161617`, surface `#1c1c1e`, raised `#2c2c2e`, label `#f5f5f7`, secondary `#a1a1a6`, accent `#0a84ff`.
- Canvas glow: `radial-gradient(1100px 480px at 50% -12%, #edf3ff, #fff 62%)` in light mode; in dark mode, a faint blue over black.
- Materials: `backdrop-filter: blur(30px) saturate(180%)` for the sidebar, toolbar, composer and sheets.
- Radii: 18 windows and sheets, 14 cards, 10 controls, pill buttons. Borders are 0.5 px hairlines.
- Motion: springs (stiffness 400, damping 35), every animation under 300 ms, none under `prefers-reduced-motion`.
- Icons: lucide, stroke 1.75, 16–18 px.
- Copy is sentence case and verb-first. No Apple logos, product names or SF Symbols assets.
- Layout widths: Briefing max 860 px, Ask max 680 px, view max 1040 px with 40 px gutters. Below 900 px the sidebar becomes an overlay.
- Initial JS ≤ 350 kB gzipped, excluding Plotly.
- Docker stays the supported run mode: `docker compose up --build` must still work.

## Review Focus

1. **Reopening a workspace whose database is unreachable or whose password changed:** the workspace opens, and the source shows as "unavailable" with the scrubbed error and a Reconnect action, without failing the whole workspace. Pinned in Task 3 (`test_unreachable_db_restores_as_unavailable`).
2. **Two asks fired at once on one workspace:** exactly one streams and the other gets 409. The lock is released after the stream ends or the client disconnects. Pinned in Task 3 (`test_concurrent_asks_one_409`, `test_lock_released_after_disconnect`).
3. **Briefing on data that fits no finding kind** (one text column, a 3-row CSV, all-null columns, no dates): returns `status="ready"` with zero or more findings, and no exception or endless "running". Pinned in Task 9 (`test_planner_degenerate_tables`).
4. **AI rewording that changes or invents a number:** that sentence falls back to its template, and the briefing never shows an ungrounded number. Pinned in Task 10 (`test_reword_ungrounded_falls_back`).
5. **Switching workspace mid-stream:** the stream's events never land in the other workspace's thread, and the history is not cross-wired (the v1 ChatPanel race). Pinned in Task 12 (`workspace switch keeps streams separate`, `hydrate does not clobber a live thread`).

## File Structure

**Backend (`backend/src/adsci/`)**

| File | Responsibility |
|---|---|
| `app/store.py` (new) | `WorkspaceStore`: SQLite schema, CRUD, encrypted source configs, JSON blobs |
| `app/sessions.py` (modify) | `Session` gains `name`, `unavailable`, `kernel_is_new`; `SessionManager` loads and saves through the store |
| `app/routes/workspaces.py` (new) | list, create, rename, duplicate and delete workspaces |
| `app/routes/data.py`, `chat.py`, `insights.py` (modify) | `/api/workspaces/{wid}/…`; write-through after changes; briefing triggers |
| `app/routes/briefing.py` (new) | GET briefing status/result, POST regenerate |
| `exports/notebook.py` (new) | `build_notebook(session) -> str`, rebuilt from `QuestionRecord`s |
| `analytics/experiments.py` (new) | `ab_test` |
| `analytics/cohorts.py` (new) | `cohort_retention` |
| `analytics/scenarios.py` (new) | `what_if` |
| `tools/experiment_tools.py` (new) | `ABTestTool`, `CohortTool`, `WhatIfTool` |
| `briefing/models.py`, `planner.py`, `wording.py`, `runner.py` (new) | `Finding`/`Briefing` types, deterministic facts, template and AI wording, background runner |
| `agent/events.py`, `orchestrator.py`, `prompts.py` (modify) | `answer_start` event, `StepRecord.source`, headline rule, new-kernel note |
| `samples.py`, `sample_data/postgres/init.sql` (modify) | `experiment.csv` with its ground truth and seeds |

**Frontend (`frontend/src/`)**

| File | Responsibility |
|---|---|
| `styles/tokens.css` (new), `index.css` (rewrite) | design tokens, light and dark, materials, reduced motion |
| `ui/` (new) | `Button`, `IconButton`, `Sheet`, `Menu`, `Tooltip`, `Pill`, `Spinner`, `Shimmer`, `motion.ts` (springs) |
| `api/client.ts`, `api/types.ts`, `api/sse.ts` (modify) | workspace routes and types, briefing, `answer_start` |
| `state/workspaces.ts` (new) | per-workspace client store (thread, view, inspector) + `useWorkspace` |
| `shell/AppShell.tsx`, `Sidebar.tsx`, `Toolbar.tsx`, `WorkspaceMenu.tsx` (new) | Mac-app frame, tabs, 900 px collapse |
| `views/briefing/*` (new) | `BriefingView`, `FindingCard`, `FindingSheet`, `briefingState.ts` |
| `views/ask/*` (new; replaces `features/chat`) | `AskView`, `Answer`, `HowIGotThis`, `Composer`, `reducer.ts`, `headline.ts` |
| `views/board/*` (new; replaces `features/dashboard`) | `BoardView`, `BoardCard`, `reorder.ts` |
| `inspector/TableInspector.tsx` (new) | slide-in overview and a virtualized preview |
| `palette/CommandPalette.tsx`, `palette/commands.ts` (new) | ⌘K |
| `features/data/*`, `features/settings/*` (restyle) | connection dialog and provider cards in the new look |
| `components/PlotlyChart.tsx` (modify) | dynamic `import()` of Plotly, themed |
| `components/DataTable.tsx` (modify) | `@tanstack/react-virtual` rows |

---

# Part 1 — Backend

Run backend commands from `backend/`: `uv run pytest …`, `uv run ruff check .`.

### Task 1: WorkspaceStore

**Files:**
- Create: `backend/src/adsci/app/store.py`
- Test: `backend/tests/app/test_store.py`

**Interfaces:**
- Consumes: `load_store_key(settings) -> bytes` (`auth/store.py`), `ConnectionConfig` (`data/databases.py`).
- Produces:
  - `WorkspaceRow(BaseModel)`: `id: str, name: str, created_at: datetime, updated_at: datetime, model_key: str | None`
  - `WorkspaceStore(path: Path, key: bytes)` with:
    - `list() -> list[WorkspaceRow]`, ordered by `updated_at` desc
    - `create(name: str, wid: str | None = None) -> WorkspaceRow`
    - `get(wid) -> WorkspaceRow | None`
    - `update(wid, *, name: str | None = None, model_key: str | None = None) -> WorkspaceRow`
    - `touch(wid)`, `delete(wid)`
    - `copy_rows(src_wid, dst_wid)`: copies sources, messages, questions, insights and briefing
    - `put_source(wid, name, cfg: ConnectionConfig)`, `delete_source(wid, name)`, `sources(wid) -> list[tuple[str, ConnectionConfig]]`
    - `save_messages(wid, messages: list[dict])` (replace all), `load_messages(wid) -> list[dict]`
    - `put_question(wid, qid, record: dict)`, `questions(wid) -> list[dict]` (in creation order)
    - `save_insights(wid, insights: list[dict])` (replace all, `ord` = list index), `insights(wid) -> list[dict]`
    - `put_briefing(wid, fingerprint: str, data: dict)`, `briefing(wid) -> tuple[str, dict] | None`
    - `get_pref(key, default=None)`, `set_pref(key, value)`

- [ ] **Step 1: Write the failing tests**

```python
def test_crud_roundtrip(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a = st.create("Retail")
    assert [w.name for w in st.list()] == ["Retail"]
    st.update(a.id, name="Retail 2025", model_key="sonnet")
    assert st.get(a.id).name == "Retail 2025" and st.get(a.id).model_key == "sonnet"
    st.delete(a.id)
    assert st.get(a.id) is None and st.list() == []

def test_password_never_plaintext(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    w = st.create("W")
    cfg = ConnectionConfig(engine="postgresql", host="db", database="x", username="u", password="hunter2-secret")
    st.put_source(w.id, "pg", cfg)
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("adsci.db*"))
    assert b"hunter2-secret" not in raw
    [(name, back)] = st.sources(w.id)
    assert name == "pg" and back.password.get_secret_value() == "hunter2-secret"

def test_blobs_and_copy(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    a, b = st.create("A"), st.create("B")
    st.save_messages(a.id, [{"role": "user", "parts": [], "provider_state": {"k": 1}}])
    st.put_question(a.id, "q1", {"id": "q1", "question": "hi"})
    st.save_insights(a.id, [{"id": "i2"}, {"id": "i1"}])
    st.put_briefing(a.id, "fp", {"headline": "h"})
    st.copy_rows(a.id, b.id)
    assert st.load_messages(b.id)[0]["provider_state"] == {"k": 1}
    assert [i["id"] for i in st.insights(b.id)] == ["i2", "i1"]
    assert st.briefing(b.id) == ("fp", {"headline": "h"})

def test_wal_mode_and_prefs(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    assert st._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert st.get_pref("ai_briefing", True) is True
    st.set_pref("ai_briefing", False)
    assert st.get_pref("ai_briefing", True) is False
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/app/test_store.py -v`
Expected: FAIL (`ModuleNotFoundError: adsci.app.store`)

- [ ] **Step 3: Implement `WorkspaceStore` in `app/store.py`**

- One `sqlite3` connection with `check_same_thread=False`, guarded by a `threading.Lock`.
- Set `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON`.
- Use the spec §6.4 tables, plus `prefs(key TEXT PRIMARY KEY, json TEXT)`. Child tables use `ON DELETE CASCADE`.
- Serialize `config_enc` with `Fernet(key).encrypt(json.dumps(cfg.model_dump(mode="json") | {"password": cfg.password.get_secret_value() if cfg.password else None}).encode())`. A plain `model_dump(mode="json")` masks `SecretStr` and would lose the password.
- Ids are `secrets.token_hex(8)`.

- [ ] **Step 4: Run the tests again**

Run: `uv run pytest tests/app/test_store.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/adsci/app/store.py backend/tests/app/test_store.py
git commit -m "feat: add SQLite workspace store with encrypted source configs"
```

### Task 2: Workspaces API on top of the store

**Files:**
- Modify: `backend/src/adsci/app/sessions.py`, `app/main.py`, `app/routes/data.py`, `chat.py`, `insights.py`
- Create: `backend/src/adsci/app/routes/workspaces.py`
- Modify tests: every `tests/app/*` that calls `/api/sessions` (rename only)
- Test: `backend/tests/app/test_workspaces_routes.py`

**Interfaces:**
- Consumes: `WorkspaceStore` (Task 1).
- Produces:
  - `Session` gains `name: str`, `model_key: str | None`, `unavailable: dict[str, str]` (source name → scrubbed error), and the property `kernel_is_new -> bool` (`self.kernel is None and bool(self.questions)`).
  - The session directory moves to `data_dir/workspaces/<id>/`.
  - `SessionManager(settings, store)`:
    - `get(wid) -> Session` loads from the store on a cache miss; 404 "Workspace not found."
    - `create(name) -> Session`
    - `rename(wid, name)`, `set_model(wid, key)`
    - `duplicate(wid) -> Session`: runs `CHECKPOINT` on the source DuckDB, then copies the dir and rows; name `"<name> copy"`
    - `delete(wid)`: closes, removes the dir and deletes the rows
    - `persist(session)`: writes history, questions and insights
    - `reap_idle` is unchanged.
  - `app.state.store` and `app.state.sessions`.
  - Routes:
    - `GET /api/workspaces -> {"workspaces": [WorkspaceOut]}` (creates "My workspace" when empty)
    - `POST /api/workspaces {name?}`
    - `PATCH /api/workspaces/{wid} {name?, model_key?}`
    - `POST /api/workspaces/{wid}/duplicate`
    - `DELETE /api/workspaces/{wid}` → 204
    - All v1 sub-routes under `/api/workspaces/{wid}/…`
  - `WorkspaceOut`: `id, name, created_at, updated_at, model_key`.
  - Names are stripped, 1–80 chars. A clash becomes `"<name> 2"`, `"<name> 3"`, and so on.

- [ ] **Step 1: Write the failing tests**

```python
def test_first_launch_creates_my_workspace(client):
    ws = client.get("/api/workspaces").json()["workspaces"]
    assert [w["name"] for w in ws] == ["My workspace"]

def test_create_rename_duplicate_delete(client):
    w = client.post("/api/workspaces", json={"name": "Retail"}).json()
    client.post(f"/api/workspaces/{w['id']}/samples/retail")
    assert client.patch(f"/api/workspaces/{w['id']}", json={"name": "Retail 25"}).json()["name"] == "Retail 25"
    d = client.post(f"/api/workspaces/{w['id']}/duplicate").json()
    assert d["name"] == "Retail 25 copy"
    tables = client.get(f"/api/workspaces/{d['id']}/schema").json()["sources"]
    assert any(t["name"] == "orders" for s in tables for t in s["tables"])
    assert client.delete(f"/api/workspaces/{w['id']}").status_code == 204
    assert client.get(f"/api/workspaces/{w['id']}/schema").status_code == 404

def test_duplicate_names_get_suffix(client):
    client.post("/api/workspaces", json={"name": "A"})
    assert client.post("/api/workspaces", json={"name": "A"}).json()["name"] == "A 2"

def test_old_sessions_route_is_gone(client):
    assert client.post("/api/sessions").status_code in (404, 405)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/app/test_workspaces_routes.py -v`
Expected: FAIL (404 on `/api/workspaces`)

- [ ] **Step 3: Implement the manager and routes, then rename the paths in v1 routes and tests**

Async routes call `await asyncio.to_thread(sessions.get, wid)`, because a cache miss may open database connections. Keep `internal.py` at `/internal/sessions/{sid}`.

- [ ] **Step 4: Run the full backend suite**

Run: `uv run pytest -q`
Expected: PASS (all v1 tests plus the new ones)

- [ ] **Step 5: Commit**

```bash
git add -A backend
git commit -m "feat: workspaces API backed by the store; rename /api/sessions to /api/workspaces"
```

### Task 3: Persistence, restore, reorder, notebook from records, ask lock

**Files:**
- Modify: `app/sessions.py`, `app/routes/data.py`, `chat.py`, `insights.py`, `agent/orchestrator.py` (`StepRecord.source`), `exports/report.py` (if it reads the recorder)
- Create: `backend/src/adsci/exports/notebook.py`
- Test: `backend/tests/app/test_persistence.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces:
  - `StepRecord.source: str | None` (set for SQL steps).
  - `build_notebook(session) -> str` replays `session.questions` into a fresh `NotebookRecorder(session.id, settings.internal_base_url, session.internal_token, list(session.sources))`:
    - markdown for each question and each answer
    - `add_sql` for SQL steps
    - `add_python` for every other step that has code
    - blocks map to outputs: `TableBlock` → `TableOutput`, `TextBlock` → stream text, `ChartBlock` → the plotly output type already used by `NotebookRecorder`; other blocks are skipped
  - The `/export/notebook` route uses `build_notebook`, and the orchestrator stops being the notebook's source of truth.
  - `PUT /api/workspaces/{wid}/insights/order {ids: list[str]}` → 204. It rejects (422) a list that isn't a permutation of the current ids.
  - `POST /api/workspaces/{wid}/sources/{name}/reconnect {password?: str}`: on success the source moves out of `unavailable`; on failure, 400 with the scrubbed error.
  - `GET …/schema` lists unavailable sources as `{"name", "kind": "database", "status": "unavailable", "error", "tables": []}`; available sources carry `"status": "ok"`.
  - Write-through points:
    - a source added, removed or reconnected
    - a question finished: `put_question` and `save_messages` (`Message.model_dump(mode="json")`, so `provider_state` round-trips)
    - any insight create, patch, delete or reorder
    - a rename or model change
  - Ask lock: the ask route checks `session.lock.locked()` and then calls `await session.lock.acquire()` with no `await` between them. `acquire()` on a free `asyncio.Lock` takes it without yielding, so the check and the take are atomic. The SSE generator releases the lock in `finally`. A `BackgroundTask` on the response releases it if the generator never started (an early disconnect). Never release twice: guard with a `released` flag.

- [ ] **Step 1: Write the failing tests**

```python
def test_restart_restores_everything(settings, sample_dir, fake_models):
    with TestClient(create_app(settings)) as c:
        install_fake(c.app, fake_models)            # same helper test_chat_route.py uses
        wid = c.post("/api/workspaces", json={"name": "R"}).json()["id"]
        c.post(f"/api/workspaces/{wid}/files", files={"file": open(sample_dir / "orders.csv", "rb")})
        c.post(f"/api/workspaces/{wid}/connections",
               json={"name": "lite", "config": {"engine": "sqlite", "database": str(sample_dir / "retail.db")}})
        list(sse_events(c, f"/api/workspaces/{wid}/ask", {"question": "How many orders?"}))
        c.post(f"/api/workspaces/{wid}/insights", json={"title": "T", "block": {"type": "text", "text": "x"}})
    with TestClient(create_app(settings)) as c2:
        names = {s["name"] for s in c2.get(f"/api/workspaces/{wid}/schema").json()["sources"]}
        assert {"files", "lite"} <= names
        assert len(c2.get(f"/api/workspaces/{wid}/questions").json()) == 1
        assert len(c2.get(f"/api/workspaces/{wid}/insights").json()) == 1
        assert "How many orders?" in c2.get(f"/api/workspaces/{wid}/export/notebook").text
        assert c2.app.state.sessions.get(wid).history[0].role == "user"

def test_unreachable_db_restores_as_unavailable(settings, tmp_path):
    db = tmp_path / "gone.db"; sqlite3.connect(db).close()
    with TestClient(create_app(settings)) as c:
        wid = c.get("/api/workspaces").json()["workspaces"][0]["id"]
        c.post(f"/api/workspaces/{wid}/connections", json={"name": "gone", "config": {"engine": "sqlite", "database": str(db)}})
    db.unlink()
    with TestClient(create_app(settings)) as c2:
        [src] = [s for s in c2.get(f"/api/workspaces/{wid}/schema").json()["sources"] if s["name"] == "gone"]
        assert src["status"] == "unavailable" and src["error"]

def test_reorder_insights(client, wid):
    ids = [client.post(f"/api/workspaces/{wid}/insights", json={"title": t, "block": {"type": "text", "text": t}}).json()["id"] for t in "abc"]
    assert client.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[::-1]}).status_code == 204
    assert [i["id"] for i in client.get(f"/api/workspaces/{wid}/insights").json()] == ids[::-1]
    assert client.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[:2]}).status_code == 422

async def test_concurrent_asks_one_409(live_app_with_slow_fake):   # fake adapter that sleeps 1 s per turn
    statuses = await asyncio.gather(post_ask(...), post_ask(...))
    assert sorted(statuses) == [200, 409]

async def test_lock_released_after_disconnect(live_app_with_slow_fake):
    await open_ask_and_close_immediately(...)
    assert (await post_ask(...)) == 200
```

For SQLite, the unreachable case needs the read-only open mode the v1 SQLite source uses, so a missing file fails instead of being created. If v1 creates the file, make the restore path open it with `mode=ro`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/app/test_persistence.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the write-through, restore, reconnect, reorder, `build_notebook` and the ask lock**

- [ ] **Step 4: Run the full backend suite**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend
git commit -m "feat: workspaces survive restarts; notebook rebuilt from records; atomic ask lock"
```

### Task 4: `answer_start`, headline rule, new-kernel note

**Files:**
- Modify: `agent/events.py`, `agent/orchestrator.py`, `agent/prompts.py`
- Test: `backend/tests/agent/test_orchestrator.py`, `tests/agent/test_prompts.py` (new)

**Interfaces:**
- Produces:
  - `AnswerStartEvent(type="answer_start")`, added to the event union. It is emitted in `_loop` right before `run.answer = text; return` when a turn ends with text and no tool calls. It is not emitted on the step-limit or error paths.
  - `RULES` gains this line, verbatim: `- Start every final answer with a one-sentence headline in bold on its own line (for example: **The West, by about 11%.**), then the explanation.`
  - When `session.kernel_is_new`, `build_system_prompt` appends: `Note: the Python kernel was restarted since earlier questions; variables from earlier steps no longer exist, so re-create anything you need.`

- [ ] **Step 1: Write the failing tests**

```python
async def test_answer_start_precedes_answer(orchestrator, session, fake_answering):
    types = [e.type async for e in orchestrator.run(session, "q", *fake_answering)]
    assert types.index("answer_start") < types.index("answer")
    assert types.count("answer_start") == 1

async def test_no_answer_start_for_tool_turns(orchestrator, session, fake_tool_then_answer):
    evs = [e async for e in orchestrator.run(session, "q", *fake_tool_then_answer)]
    i = [e.type for e in evs].index("answer_start")
    assert all(e.type != "step_start" for e in evs[i:])

def test_prompt_has_headline_rule_and_kernel_note(session):
    assert "one-sentence headline in bold" in build_system_prompt(session, [])
    session.questions.append(object()); session.kernel = None
    assert "kernel was restarted" in build_system_prompt(session, [])
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/agent -v -k "answer_start or prompt"`
Expected: FAIL

- [ ] **Step 3: Implement the event, the prompt line and the note**

- [ ] **Step 4: Run the agent tests**

Run: `uv run pytest tests/agent -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: answer_start event, headline rule and kernel-restart note"
```

### Task 5: `experiment.csv` sample with planted A/B lift

**Files:**
- Modify: `backend/src/adsci/samples.py`, `sample_data/postgres/init.sql`, `app/routes/data.py` (`load_sample` also loads `experiment.csv`)
- Test: `backend/tests/test_sample_data.py`

**Interfaces:**
- Produces:
  - `_experiment(rng) -> pd.DataFrame` with columns `visitor_id` (1..20000), `assigned_at` (ISO dates spread over 2025-03-01..2025-04-30), `variant` ("A"/"B", exactly 10,000 each, shuffled), `device` ("desktop" 55% / "mobile" 45%) and `converted` (0/1, Bernoulli 0.100 for A and 0.115 for B).
  - It is drawn from `np.random.default_rng(seed + 1000)` **after** everything else, so existing files are byte-identical.
  - Ground-truth keys: `ab_true_rate_a = 0.100`, `ab_true_rate_b = 0.115`, `ab_true_lift_abs = 0.015`, `ab_observed_rate_a`, `ab_observed_rate_b`, `n_visitors = 20000`.
  - `retail.db` and the Postgres seed gain an `experiment` table. In `init.sql`, copy the CSV from `/seed/experiment.csv` and grant SELECT to `analyst`, as for the other tables.

- [ ] **Step 1: Write the failing tests**

```python
def test_experiment_planted(tmp_path):
    gt = generate(tmp_path)
    e = pd.read_csv(tmp_path / "experiment.csv")
    assert len(e) == 20000 and (e.variant.value_counts() == 10000).all()
    assert abs(e[e.variant == "A"].converted.mean() - 0.100) < 0.008
    assert abs(e[e.variant == "B"].converted.mean() - 0.115) < 0.008
    assert gt["ab_true_lift_abs"] == 0.015

def test_existing_files_unchanged(tmp_path):
    generate(tmp_path)
    assert sha256(tmp_path / "orders.csv") == ORDERS_SHA_V1   # record from main before the change
    assert sha256(tmp_path / "customers.csv") == CUSTOMERS_SHA_V1
```

- [ ] **Step 2: Record the v1 hashes on `main` (`git stash; uv run python -c "…"`), then run the tests to see them fail**

Run: `uv run pytest tests/test_sample_data.py -v`
Expected: FAIL (no `experiment.csv`)

- [ ] **Step 3: Implement the generator, seeds and sample loader**

Delete `sample_data/out` so it regenerates.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_sample_data.py tests/app/test_data_routes.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend sample_data && git commit -m "feat: add experiment sample with a planted A/B lift"
```

### Task 6: `ab_test`

**Files:**
- Create: `backend/src/adsci/analytics/experiments.py`; export it from `analytics/__init__.py` (the kernel and notebooks run `from adsci.analytics import *`)
- Test: `backend/tests/analytics/test_experiments.py`

**Interfaces:**
- Produces:
  - `VariantResult(BaseModel)`: `variant, n, mean, ci_low, ci_high, abs_lift, abs_lift_ci: tuple[float, float], rel_lift, p_value, p_adjusted, significant`
  - `ABTestResult(BaseModel)`: `metric_kind: Literal["binary", "continuous"], control: str, control_n: int, control_mean: float, variants: list[VariantResult], srm_p_value: float, srm_detected: bool, power: float, mde_abs: float, alpha: float, notes: list[str]`
  - `ab_test(df, variant_col, metric_col, control: str | None = None, alpha: float = 0.05) -> ABTestResult`
- Rules:
  - A metric is binary when its non-null values ⊆ {0, 1, True, False}.
  - Binary metrics: two-proportion z-test (pooled SE for p, unpooled Wald CI for the difference).
  - Continuous metrics: Welch t-test and Welch CI.
  - Default control is the level matching (case-insensitive) `a|control|ctrl|baseline`, else the most frequent level.
  - Variants: 2–4 levels; otherwise `ValueError("…needs 2 to 4 variants…")`.
  - With more than one treatment, p-values are Holm-adjusted.
  - SRM: chi-square against an equal split; `srm_detected = p < 0.001`, with a note explaining it.
  - Power is for the observed lift at the current n.
  - `mde_abs = (z_{1-α/2} + z_{0.8}) * SE_pooled`.

- [ ] **Step 1: Write the failing tests**

```python
def test_planted_ab(sample):                              # fixture: generate() into tmp
    e = pd.read_csv(sample.dir / "experiment.csv")
    r = ab_test(e, "variant", "converted")
    [b] = r.variants
    assert r.metric_kind == "binary" and r.control == "A" and b.variant == "B"
    assert b.abs_lift_ci[0] < sample.gt["ab_true_lift_abs"] < b.abs_lift_ci[1]
    assert b.p_value < 0.05 and not r.srm_detected and 0 < r.mde_abs < 0.015

def test_srm_detected():
    df = pd.DataFrame({"v": ["A"] * 6000 + ["B"] * 4000, "y": [0, 1] * 5000})
    assert ab_test(df, "v", "y").srm_detected

def test_continuous_and_holm():
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"v": np.repeat(["control", "b", "c"], 3000), "y": np.r_[rng.normal(10, 2, 3000), rng.normal(10.3, 2, 3000), rng.normal(10, 2, 3000)]})
    r = ab_test(df, "v", "y")
    assert r.metric_kind == "continuous" and r.control == "control"
    assert all(v.p_adjusted >= v.p_value for v in r.variants)
    assert {v.variant: v.significant for v in r.variants} == {"b": True, "c": False}

def test_too_many_variants():
    with pytest.raises(ValueError, match="2 to 4 variants"):
        ab_test(pd.DataFrame({"v": list("abcde"), "y": [1, 0, 1, 0, 1]}), "v", "y")
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/analytics/test_experiments.py -v`
Expected: FAIL (`ImportError`)

- [ ] **Step 3: Implement `ab_test`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/analytics/test_experiments.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: A/B test readout with lift CI, SRM, power and MDE"
```

### Task 7: `cohort_retention`

**Files:**
- Create: `backend/src/adsci/analytics/cohorts.py` (exported from `analytics/__init__.py`)
- Test: `backend/tests/analytics/test_cohorts.py`

**Interfaces:**
- Produces:
  - `CohortResult(BaseModel)`: `freq, cohorts: list[str], sizes: list[int], periods: list[int], matrix: list[list[float | None]], mean_curve: list[float | None], truncated: bool`
  - `cohort_retention(df, entity_col, date_col, freq: Literal["W", "M", "Q"] = "M", max_cohorts: int = 24, max_periods: int = 24) -> CohortResult`
- Rules:
  - A cohort is the period of an entity's first event.
  - The cell is the % of the cohort with any event in period offset k.
  - Unobserved future cells are `None`.
  - Keep the most recent `max_cohorts` cohorts and offsets `< max_periods`; set `truncated` when anything was cut.
  - `mean_curve[k]` is the size-weighted mean over cohorts that observe offset k.

- [ ] **Step 1: Write the failing tests**

```python
def test_planted_triangle():
    rows = [(u, "2025-01-05") for u in range(100)] + [(u, "2025-02-07") for u in range(50)] + [(u, "2025-03-09") for u in range(25)]
    r = cohort_retention(pd.DataFrame(rows, columns=["id", "d"]), "id", "d")
    assert r.cohorts == ["2025-01"] and r.matrix[0][:3] == [100.0, 50.0, 25.0] and r.sizes == [100]

def test_unobserved_is_none_and_cap():
    days = pd.date_range("2023-01-01", periods=30 * 30, freq="D")
    df = pd.DataFrame({"id": np.arange(len(days)) % 400, "d": days})
    r = cohort_retention(df, "id", "d")
    assert len(r.cohorts) <= 24 and len(r.periods) <= 24 and r.truncated
    assert r.matrix[-1][-1] is None

def test_on_orders(sample):
    r = cohort_retention(pd.read_csv(sample.dir / "orders.csv"), "customer_id", "order_date")
    assert all(row[0] == 100.0 for row in r.matrix)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/analytics/test_cohorts.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `cohort_retention`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/analytics/test_cohorts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: cohort retention matrix and mean curve"
```

### Task 8: `what_if` and the three agent tools

**Files:**
- Create: `backend/src/adsci/analytics/scenarios.py`, `backend/src/adsci/tools/experiment_tools.py`
- Modify: `analytics/modeling.py` (extract `fit_best`), `analytics/__init__.py`, `tools/__init__.py` (register the tools)
- Test: `backend/tests/analytics/test_scenarios.py`, `backend/tests/tools/test_analytic_tools.py`

**Interfaces:**
- Consumes: Task 6 (`ab_test`) and Task 7 (`cohort_retention`).
- Produces:
  - `fit_best(df, target, features=None, task=None, seed=0) -> FittedModel(pipeline, task, features: list[str], model_name: str, positive_class)`. `train_and_evaluate` calls it, so its v1 tests stay unchanged.
  - `WhatIfResult(BaseModel)`: `target, task, model_name, n_rows, baseline_mean, scenario_mean, delta, delta_ci: tuple[float, float], changes: dict, caveat: str`
  - `caveat` is always `"Model prediction, not a causal estimate."`
  - `what_if(df, target, changes: dict[str, dict[Literal["set", "add", "multiply"], float | str]], features=None, n_boot=500, seed=0) -> WhatIfResult`
  - For classification, use the mean predicted probability of the positive class.
  - `delta_ci` is a percentile bootstrap over rows of the per-row prediction differences.
  - Errors (`ValueError`):
    - unknown feature, with a message that lists the valid features
    - changing the target
    - `add`/`multiply` on a non-numeric feature
    - more than one operation per feature
  - Tools follow `StatsTestTool`:
    - `ABTestTool` (`name="ab_test"`): metrics block, per-variant table, bar chart of rates with CI error bars
    - `CohortTool` (`name="cohort_retention"`): heatmap and mean-curve line chart
    - `WhatIfTool` (`name="what_if"`): metrics block with the caveat text block
    - Each records notebook code through `record(ctx, data, call)`, e.g. `ab_test(df, variant_col='variant', metric_col='converted')`.

- [ ] **Step 1: Write the failing tests**

```python
def test_linear_planted_delta():
    rng = np.random.default_rng(1); x = rng.normal(0, 1, 3000)
    df = pd.DataFrame({"x": x, "z": rng.normal(0, 1, 3000), "y": 3 * x + rng.normal(0, 0.5, 3000)})
    r = what_if(df, "y", {"x": {"add": 1}})
    assert abs(r.delta - 3) < 0.6 and r.delta_ci[0] < r.delta < r.delta_ci[1]
    assert r.caveat == "Model prediction, not a causal estimate."

def test_churn_direction(sample):
    c = pd.read_csv(sample.dir / "customers.csv")
    r = what_if(c, "churned", {"last_login_days": {"multiply": 0.5}})
    assert r.scenario_mean < r.baseline_mean

@pytest.mark.parametrize("changes,msg", [({"nope": {"set": 1}}, "Unknown feature"), ({"y": {"set": 1}}, "target"), ({"cat": {"add": 1}}, "numeric")])
def test_bad_changes(changes, msg): ...

async def test_tools_registered_and_run(tool_ctx_with_samples):
    names = {t.name for t in registry_tools()}
    assert {"ab_test", "cohort_retention", "what_if"} <= names
    out = await ABTestTool().run(ABTestTool.Input(data={"source": "files", "sql": "SELECT * FROM experiment"}, variant_col="variant", metric_col="converted"), tool_ctx_with_samples)
    assert any(b.type == "chart" for b in out.blocks) and "ab_test(" in out.code
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/analytics/test_scenarios.py tests/tools -v`
Expected: FAIL

- [ ] **Step 3: Implement `fit_best`, `what_if` and the three tools**

- [ ] **Step 4: Run the full backend suite (`fit_best` touches modeling)**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: what-if scenarios and agent tools for A/B tests, cohorts and scenarios"
```

### Task 9: Briefing planner (deterministic facts)

**Files:**
- Create: `backend/src/adsci/briefing/__init__.py`, `briefing/models.py`, `briefing/planner.py`
- Test: `backend/tests/briefing/test_planner.py`

**Interfaces:**
- Consumes: `profile_frame`, `semantic_type` (profile), `compare_groups` (stats), `detect_anomalies(df, date_col=, value_col=)`, `train_and_evaluate`, `ab_test` (Task 6), `figure_to_plain`, and `ground(answer, evidence, question)` (verifier).
- Produces:
  - `TableFrame(source: str, table: str, df: pd.DataFrame, total_rows: int)` (dataclass).
  - `Finding(BaseModel)`:
    - `id: str`
    - `kind: Literal["trend", "seasonality", "anomalies", "group_difference", "drivers", "ab_test", "data_quality"]`
    - `label, value, title, text`
    - `metrics: dict[str, float | str | list]`, `evidence: dict`, `chart: dict | None` (plain Plotly JSON)
    - `importance: float`, `source, table, method: str`
    - The `id` is stable: `f"{kind}:{table}:{subject}"`.
  - `plan_findings(tables: list[TableFrame]) -> list[Finding]`, sorted by `importance` desc. It never raises: each detector runs in a `try` and is skipped on error, logged at INFO.
  - `headline_for(findings) -> tuple[str, str]` returns (headline, subtitle). The headline is the top finding's `title`. The subtitle reads `"Here's what else stands out in your <table names joined with commas and 'and'>."`. With no findings: `("Nothing stands out yet.", "Ask a question to dig in.")`.
- Column roles:
  - measure: the first numeric column whose name matches `revenue|amount|sales|total|price|value|spend`, else the first numeric non-id column
  - id-like: name ends in `id`/`_id`, or a unique ratio above 0.95 for int/text
  - date: `semantic == "datetime"`
  - categorical: 2–12 levels
- Detectors and template copy (numbers formatted as written in the template):
  - **trend:** years if ≥ 2 full calendar years, else months. Compare the last full period with the one before.
    - `label="Trend"`, `value="+8.5%"`, `title="Revenue grew 8.5% in 2025."` ("fell" when negative)
    - `text="2025 brought in $1.23M against $1.13M in 2024."`
    - `metrics`: `growth`, `growth_pct`, `current`, `previous`, `period`
  - **seasonality:** quarterly revenue share for the last full year, plus the weekday ratio (weekend vs weekday mean daily total).
    - `label="Seasonality"`, `value="31%"`, `title="Q4 is the busiest quarter."`
    - `text="31% of 2024 revenue came in Q4. Weekends run about 20% higher."` (the weekday clause only when the ratio differs by ≥ 10%)
    - `metrics`: `peak_quarter`, `peak_share`, `peak_share_pct`, `weekend_ratio`
  - **anomalies:** `detect_anomalies` on the daily total of the measure.
    - `label="Unusual days"`, `value="5"`, `title="5 days stand out from the usual pattern."`
    - `text` names the largest spike date and its size versus the typical day
    - `evidence={"dates": [...]}`
  - **group_difference:** for each categorical column, `compare_groups(measure, col)` on ≤ 50k sampled rows. Keep it when p < 0.05; keep the top 2 columns by effect size.
    - `label=f"By {col}"`, `value="+12%"`, `title="The West averages 12% more per order."`
    - `metrics`: `group_col`, `top_level`, `ratio` (top level mean ÷ mean of the rest), `ratio_pct`, `p_value`, `effect_size`
  - **drivers:** the target is a boolean or two-valued column whose name matches `churn|converted|cancel|default|fraud|attrition|subscribed`. Use `train_and_evaluate` on ≤ 20k rows, without the id columns.
    - `label="Churn"` (the title-cased target), `value="19.9%"` (the positive rate)
    - `title="19.9% of customers churned."`
    - `text="Days since last login matters most. <weak factor> makes little difference."` (the second sentence only when a categorical has p ≥ 0.05 vs the target)
    - `metrics`: `rate`, `rate_pct`, `top_drivers: list[str]`, `auc`, `baseline_auc`
  - **ab_test:** when a column matches `variant|group|arm|treatment|experiment` with 2–4 levels and a binary column exists (prefer names matching the drivers target pattern), run `ab_test`.
    - `label="A/B test"`, `value="+1.5 pts"`
    - `title="Variant B lifts conversion by 1.5 points."`
    - `text="Conversion rose from 10.0% to 11.5%. The difference is significant and traffic was split evenly."` (wording adapts to non-significance and SRM)
    - `metrics`: `abs_lift`, `abs_lift_pts`, `ci_low_pts`, `ci_high_pts`, `rate_control_pct`, `rate_variant_pct`, `p_value`, `srm_detected`
  - **data_quality:** the top 3 profile warnings across tables, combined into one finding (`label="Data quality"`, `value` = the warning count).
- Every number in `title`/`text` must appear in `metrics`/`evidence` in the same units it's written in, so `ground()` passes. This is why `*_pct` and `*_pts` metrics exist.
- Importance (weights are the builder's call): roughly the effect magnitude × significance. Data quality always ranks last unless a warning is severe (more than 30% missing).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.fixture(scope="module")
def findings(sample):
    t = lambda n: TableFrame("files", n, pd.read_csv(sample.dir / f"{n}.csv"), 0)
    return plan_findings([t("orders"), t("customers"), t("experiment")])

def by_kind(fs, k): return [f for f in fs if f.kind == k]

def test_trend(findings, sample):
    [f] = by_kind(findings, "trend")
    assert abs(f.metrics["growth"] - sample.gt["yoy_revenue_growth_2025"]) < 1e-3

def test_q4_seasonality(findings, sample):
    [f] = by_kind(findings, "seasonality")
    assert f.metrics["peak_quarter"] == "Q4" and abs(f.metrics["peak_share"] - sample.gt["q4_share_2024"]) < 5e-3

def test_west_difference(findings, sample):
    west = [f for f in by_kind(findings, "group_difference") if f.metrics["group_col"] == "region"]
    assert west and west[0].metrics["top_level"] == "West"
    assert abs(west[0].metrics["ratio"] - sample.gt["west_aov_ratio"]) < 0.01

def test_churn_driver(findings):
    [f] = by_kind(findings, "drivers")
    assert "last_login_days" in f.metrics["top_drivers"][:2]

def test_spikes(findings, sample):
    [f] = by_kind(findings, "anomalies")
    assert set(sample.gt["anomaly_spike_dates"]) <= set(f.evidence["dates"])

def test_ab(findings, sample):
    [f] = by_kind(findings, "ab_test")
    assert f.metrics["ci_low_pts"] < 1.5 < f.metrics["ci_high_pts"] and f.metrics["srm_detected"] is False

def test_templates_ground(findings):
    for f in findings:
        assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == [], f.id

@pytest.mark.parametrize("df", [
    pd.DataFrame({"note": ["a", "b", "c"]}),
    pd.DataFrame({"x": [1, 2, 3]}),
    pd.DataFrame({"a": [None] * 50, "b": [None] * 50}),
    pd.DataFrame({"d": pd.date_range("2025-01-01", periods=10), "v": range(10)}),
])
def test_planner_degenerate_tables(df):
    assert isinstance(plan_findings([TableFrame("files", "t", df, len(df))]), list)

def test_headline(findings):
    h, sub = headline_for(findings)
    assert h == findings[0].title and sub.startswith("Here's what else stands out")
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/briefing/test_planner.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `models.py` and `planner.py`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/briefing/test_planner.py -v`
Expected: PASS (the module fixture should finish in under 60 s)

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: deterministic briefing planner with grounded template findings"
```

### Task 10: Briefing wording, runner and API

**Files:**
- Create: `backend/src/adsci/briefing/wording.py`, `briefing/runner.py`, `app/routes/briefing.py`, `app/routes/preferences.py`
- Modify: `app/main.py` (`app.state.briefings`), `app/routes/data.py` (schedule after an upload, connection, sample load, source removal or reconnect)
- Test: `backend/tests/briefing/test_wording.py`, `backend/tests/app/test_briefing_routes.py`

**Interfaces:**
- Consumes: Task 9, `WorkspaceStore` pref `ai_briefing` (default `True`), `ModelRegistry.resolve(key)`, `ground`, and the identifier quoting from `data/identifiers.py`.
- Produces:
  - `Briefing(BaseModel)`: `fingerprint, created_at, headline, subtitle, findings: list[Finding], worded_by: Literal["template", "model"], model_id: str | None`
  - `async reword(findings, headline, adapter, model) -> tuple[str, dict[str, tuple[str, str]], bool]` returns `(headline, {id: (title, text)}, used_model)`:
    - It sends one request with the facts as JSON and asks for strict JSON back, `{"headline": str, "findings": {id: {"title", "text"}}}`.
    - Each finding's new title and text must pass `ground` against that finding's `metrics` and `evidence`; otherwise that finding keeps its template.
    - The headline must ground against the top finding's facts; otherwise the template headline.
    - Malformed JSON or any exception means templates for everything and `used_model=False`.
  - `fingerprint(session) -> str`: sha256 of the sorted `(source, table, row_count)` tuples from every available source's `schema()`.
  - `BriefingStatus(BaseModel)`: `state: Literal["empty", "running", "ready", "error"], briefing: Briefing | None, error: str | None`
  - `BriefingRunner(settings, models, store)`:
    - `status(session) -> BriefingStatus` returns `empty` when there are no tables.
    - `schedule(session, force=False)` starts one `asyncio` task per workspace. It does nothing if a task is running or if the stored fingerprint equals the current one and `force` is false.
    - The task loads up to 4 largest tables with `SELECT * FROM <quoted> LIMIT 200000` in a thread, runs `plan_findings` in a thread, rewords when the pref is on and a model resolves for `session.model_key` (any resolve error means templates), then stores the result with `put_briefing`.
  - Routes:
    - `GET /api/workspaces/{wid}/briefing -> BriefingStatus`. It also schedules a briefing when data exists and the stored fingerprint is stale or missing.
    - `POST /api/workspaces/{wid}/briefing/regenerate` → 202.
    - `GET /api/preferences -> {"ai_briefing": bool}`, `PATCH /api/preferences`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_reword_ungrounded_falls_back(findings, fake_adapter_returning):
    tmpl = {f.id: (f.title, f.text) for f in findings}
    adapter, model = fake_adapter_returning(json.dumps({"headline": "Revenue grew 40% in 2025.",
        "findings": {findings[0].id: {"title": "Sales jumped 99%.", "text": "Wow."}}}))
    h, worded, used = await reword(findings, findings[0].title, adapter, model)
    assert h == findings[0].title and worded[findings[0].id] == tmpl[findings[0].id]

async def test_reword_grounded_is_kept(findings, fake_adapter_returning):
    f = by_kind(findings, "ab_test")[0]
    adapter, model = fake_adapter_returning(json.dumps({"headline": findings[0].title,
        "findings": {f.id: {"title": "B converts 1.5 points better.", "text": f.text}}}))
    _, worded, used = await reword(findings, findings[0].title, adapter, model)
    assert worded[f.id][0] == "B converts 1.5 points better." and used

async def test_reword_garbage_json(findings, fake_adapter_returning):
    _, _, used = await reword(findings, "h", *fake_adapter_returning("not json"))
    assert used is False

def test_briefing_lifecycle(client):
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    assert client.get(f"/api/workspaces/{wid}/briefing").json()["state"] == "empty"
    client.post(f"/api/workspaces/{wid}/samples/retail")
    st = poll(lambda: client.get(f"/api/workspaces/{wid}/briefing").json(), until=lambda s: s["state"] == "ready", timeout=90)
    kinds = {f["kind"] for f in st["briefing"]["findings"]}
    assert {"trend", "seasonality", "ab_test", "drivers"} <= kinds and st["briefing"]["worded_by"] == "template"
    fp = st["briefing"]["fingerprint"]
    assert client.post(f"/api/workspaces/{wid}/briefing/regenerate").status_code == 202
    assert poll(...)["briefing"]["fingerprint"] == fp

def test_preferences(client):
    assert client.patch("/api/preferences", json={"ai_briefing": False}).json() == {"ai_briefing": False}
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/briefing tests/app/test_briefing_routes.py -v`
Expected: FAIL

- [ ] **Step 3: Implement wording, the runner, the routes and the triggers**

- [ ] **Step 4: Run the full backend suite and lint**

Run: `uv run pytest -q && uv run ruff check .`
Expected: PASS, no lint errors

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat: automatic briefing runner with optional grounded AI wording"
```

# Part 2 — Frontend

Run frontend commands from `frontend/`: `npx vitest run`, `npm run build`, `npm run lint`. For visual work, also load the `frontend-design` skill and check the result against `hybrid.html` (described in spec §6.3).

### Task 11: Dependencies, design tokens and UI primitives

**Files:**
- Modify: `frontend/package.json`, `src/index.css`, `src/main.tsx`, `src/hooks/useTheme.ts`
- Create: `src/styles/tokens.css`, `src/ui/{Button,IconButton,Pill,Sheet,Menu,Tooltip,Spinner,Shimmer}.tsx`, `src/ui/motion.ts`, `src/ui/ui.test.tsx`

**Interfaces:**
- Produces:
  - CSS variables on `:root` (light) and `[data-theme="dark"]`, plus `@media (prefers-color-scheme: dark)` under `:root:not([data-theme="light"])`:
    - `--bg`, `--surface`, `--raised`
    - `--label`, `--secondary`, `--tertiary`, `--separator`, `--fill`
    - `--accent`, `--green`, `--green-fill`, `--orange`, `--red`
    - `--glow`, `--material` (translucent fill), `--shadow-card`, `--shadow-float`
    - `--r-sheet: 18px`, `--r-card: 14px`, `--r-control: 10px`
  - Tailwind 4 `@theme` maps these to utilities: `bg-surface`, `text-secondary`, `rounded-card`, and so on.
  - Utility classes: `.material` (`backdrop-filter: blur(30px) saturate(180%)` + `--material`) and `.hairline` (a 0.5 px box-shadow ring).
  - `motion.ts`: `spring = { type: "spring", stiffness: 400, damping: 35 }`, `fadeSlide` variants (opacity plus a 4 px y offset), and `useReducedMotionSafe()`, which returns instant transitions when the user prefers reduced motion. A global CSS rule also zeroes durations under reduced motion.
  - `useTheme() -> { theme: "system" | "light" | "dark", setTheme }`: sets `data-theme` on `<html>`, persists in `localStorage["adsci.theme"]` (wrapped in try/catch), and defaults to `"system"`.
  - Primitives wrap Radix: `Sheet` (Dialog, slides up with a dimmed backdrop, `title` required for accessibility), `Menu` (DropdownMenu and ContextMenu variants), `Tooltip`.
  - `Button` variants: `primary` (accent pill), `secondary` (fill pill) and `plain` (text). Sizes `sm` and `md`.
- Install exactly: `npm i @radix-ui/react-dialog @radix-ui/react-dropdown-menu @radix-ui/react-context-menu @radix-ui/react-tooltip @radix-ui/react-switch @radix-ui/react-select motion cmdk @dnd-kit/core @dnd-kit/sortable @dnd-kit/utilities sonner @tanstack/react-virtual`.

- [ ] **Step 1: Write the failing tests**

```tsx
test("theme override sets data-theme and persists", () => {
  const { result } = renderHook(() => useTheme());
  act(() => result.current.setTheme("dark"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("adsci.theme")).toBe("dark");
});
test("Sheet renders an accessible dialog title", () => {
  render(<Sheet open title="Revenue" onOpenChange={() => {}}>x</Sheet>);
  expect(screen.getByRole("dialog", { name: "Revenue" })).toBeInTheDocument();
});
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/ui`
Expected: FAIL

- [ ] **Step 3: Install the packages; write the tokens, primitives and theme hook**

Remove the v1 teal tokens.

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run src/ui && npm run build`
Expected: PASS; the build succeeds

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): design tokens, theme and Radix-based primitives"
```

### Task 12: API client and per-workspace store

**Files:**
- Modify: `src/api/client.ts`, `src/api/types.ts`, `src/api/sse.ts`
- Create: `src/state/workspaces.ts`, `src/state/workspaces.test.ts`
- Delete: `src/hooks/useSession.tsx` (replaced)

**Interfaces:**
- Consumes: the Task 2, 3 and 10 routes.
- Produces:
  - Types: `Workspace`, `SourceOut` (with `status: "ok" | "unavailable"`, `error?`), `Finding`, `Briefing`, `BriefingStatus`, `Preferences`, and the `AnswerStartEvent` in the `AgentEvent` union.
  - `api` functions:
    - workspaces: `listWorkspaces`, `createWorkspace(name?)`, `updateWorkspace(id, {name?, model_key?})`, `duplicateWorkspace`, `deleteWorkspace`
    - data: `getSchema(wid)`, `uploadFile`, `addConnection`, `reconnectSource(wid, name, password?)`, `removeSource`, `loadSample(wid)`, `getOverview(wid, source, table)`
    - briefing: `getBriefing(wid)`, `regenerateBriefing(wid)`
    - questions and board: `getQuestions(wid)`, `getInsights`, `createInsight`, `patchInsight`, `deleteInsight`, `reorderInsights(wid, ids)`
    - exports: `exportUrl(wid, "notebook" | "report")`
    - preferences: `getPreferences`, `patchPreferences`
    - asking: `streamAsk(wid, question, model, signal, onEvent)`
  - The store (no new dependency; `useSyncExternalStore`):
    - `createWorkspaceStore() -> { getState(), subscribe(fn), setActive(wid), dispatch(wid, action), getWorkspace(wid) }`
    - Per-workspace state: `{ view: "briefing" | "ask" | "board", thread: ThreadState (Task 15 reducer), hydrated: boolean, streaming: AbortController | null, inspector: { source, table } | null, focusInsight: string | null }`
    - Actions: `{type: "view", view}`, `{type: "event", event: AgentEvent}`, `{type: "ask", question}`, `{type: "hydrate", questions}`, `{type: "stream", controller | null}`, `{type: "inspect", target | null}`, `{type: "focus", insightId | null}`
    - `hydrate` is ignored when `hydrated` is already true or a stream is running.
  - `useWorkspaceStore(selector)` hook and `WorkspaceStoreProvider`.
  - `lastWorkspace` read/write in `localStorage["adsci.lastWorkspace"]`, in try/catch.

- [ ] **Step 1: Write the failing tests**

```ts
test("workspace switch keeps streams separate", () => {
  const s = createWorkspaceStore();
  s.setActive("A"); s.dispatch("A", { type: "ask", question: "q" });
  s.setActive("B");
  s.dispatch("A", { type: "event", event: { type: "text_delta", text: "hello" } });
  expect(s.getWorkspace("B").thread.turns).toHaveLength(0);
  expect(s.getWorkspace("A").thread.turns[0].provisional).toBe("hello");
});
test("hydrate does not clobber a live thread", () => {
  const s = createWorkspaceStore();
  s.dispatch("A", { type: "ask", question: "q" });
  s.dispatch("A", { type: "stream", controller: new AbortController() });
  s.dispatch("A", { type: "hydrate", questions: [] });
  expect(s.getWorkspace("A").thread.turns).toHaveLength(1);
});
test("view is remembered per workspace", () => {
  const s = createWorkspaceStore();
  s.dispatch("A", { type: "view", view: "board" });
  expect(s.getWorkspace("A").view).toBe("board");
  expect(s.getWorkspace("B").view).toBe("briefing");
});
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/state src/api`
Expected: FAIL

- [ ] **Step 3: Implement the client, types and store**

The thread reducer can be a stub that Task 15 replaces. Write it as `views/ask/reducer.ts` now with the `ask`, `text_delta` and `hydrate` cases.

- [ ] **Step 4: Run the tests**

Run: `npx vitest run src/state src/api`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): workspace API client and per-workspace store"
```

### Task 13: App shell — sidebar, toolbar, tabs, canvas

**Files:**
- Create: `src/shell/{AppShell,Sidebar,Toolbar,WorkspaceMenu,DataSection,PinnedSection}.tsx`, `src/shell/shell.test.tsx`
- Modify: `src/App.tsx`, `src/features/chat/ModelPicker.tsx` (moved into the toolbar as a Radix Select)
- Delete: the v1 layout parts of `App.tsx` and `features/dashboard/DashboardPanel.tsx`

**Interfaces:**
- Consumes: Tasks 11 and 12.
- Produces:
  - `AppShell`:
    - a CSS grid of `212px 1fr`
    - the sidebar uses `.material` and a right hairline
    - the canvas has the `--glow` background, a scrollable content area of max 1040 px with 40 px gutters, and an `<Outlet>` for the active view (`React.lazy` + `Suspense` with `Shimmer`)
  - `Toolbar`:
    - quiet text tabs `Briefing · Ask · Board` (`role="tablist"`; arrow keys move between them; the active tab is `--label` weight 500, the others `--secondary`)
    - the model picker, which writes `updateWorkspace(model_key)`
    - a settings button
    - below 900 px, a sidebar toggle button
  - `Sidebar`:
    - `WorkspaceMenu` at the top: a gradient square plus the name, with the menu New workspace / Rename (inline input) / Duplicate / Delete…; Delete confirms in a `Sheet`
    - the `Workspaces` list
    - `DataSection`: a header with a + `Menu` (Upload files, Connect a database, Load sample data); each source shows its tables with row counts (`toLocaleString`); context menu Refresh schema / Remove; an unavailable source shows the tertiary "Unavailable" label and a Reconnect action
    - `PinnedSection`: dispatches `view: "board"` and `focus`
  - Below 900 px (`matchMedia`), the sidebar is a `Sheet`-like overlay from the left.
  - Keyboard shortcuts: ⌘1/⌘2/⌘3 switch tabs (Ctrl on other platforms).

- [ ] **Step 1: Write the failing tests**

```tsx
test("tabs switch the view and support arrow keys", async () => {
  renderShell();
  await user.click(screen.getByRole("tab", { name: "Board" }));
  expect(screen.getByRole("tab", { name: "Board" })).toHaveAttribute("aria-selected", "true");
  await user.keyboard("{ArrowLeft}");
  expect(screen.getByRole("tab", { name: "Ask" })).toHaveFocus();
});
test("unavailable source shows Reconnect", async () => {
  renderShell({ schema: [{ name: "pg", status: "unavailable", error: "timeout", tables: [] }] });
  expect(await screen.findByText("Unavailable")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /reconnect/i })).toBeInTheDocument();
});
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/shell`
Expected: FAIL

- [ ] **Step 3: Implement the shell**

The upload and connection dialogs reuse `features/data` and are restyled in Task 17.

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): Mac-app shell with quiet sidebar, toolbar tabs and glow canvas"
```

### Task 14: Briefing view

**Files:**
- Create: `src/views/briefing/{BriefingView,FindingCard,FindingSheet,AskBar}.tsx`, `src/views/briefing/briefingState.ts`, `briefingState.test.ts`

**Interfaces:**
- Consumes: `getBriefing`, `regenerateBriefing`, `createInsight` (Task 12), `PlotlyChart`.
- Produces:
  - `briefingPhase(status: BriefingStatus | undefined, hasData: boolean) -> "nodata" | "reading" | "ready" | "error"`
  - `visibleFindings(findings, expanded: boolean) -> Finding[]` (the first 3 unless expanded)
  - `moreLabel(n) -> string` (`"Show 4 more findings"`; singular for 1; empty for 0)
  - react-query polls `getBriefing` every 1.5 s while the state is `running`, and invalidates on any data change.
  - Layout per spec §6.3:
    - the pill caption `Written when you loaded the data · Regenerate`
    - an `h1` at 46 px bold with letter-spacing -0.032em
    - the subtitle
    - `AskBar`: a translucent 620 px bar showing "Ask anything about your data" with a ⌘K `kbd`; it opens the palette (Task 18)
    - a 3-column card grid at max 860 px (1 column below 700 px)
    - "Show N more findings"
    - the footer "✓ Every number checked against your data"
  - `FindingCard` is a button with the label (12 px tertiary), the value (34 px bold, tabular-nums) and the text (13.5 px secondary).
  - `FindingSheet` shows the chart, a metrics list, a method line, and the buttons "Ask a follow-up" (switches to Ask and prefills "Tell me more about: <title>") and "Pin to Board" (creates an insight with the chart block and the text as its note, then shows a toast).
  - The "reading" state shows `Reading your data…` with 3 `Shimmer` cards. The "nodata" state shows `Add data to get a briefing` with Upload / Connect / Load sample buttons.

- [ ] **Step 1: Write the failing tests**

```ts
test("phases", () => {
  expect(briefingPhase(undefined, false)).toBe("nodata");
  expect(briefingPhase({ state: "running" } as any, true)).toBe("reading");
  expect(briefingPhase({ state: "empty" } as any, true)).toBe("reading");
  expect(briefingPhase({ state: "ready", briefing: b } as any, true)).toBe("ready");
});
test("three cards then more", () => {
  expect(visibleFindings(seven, false)).toHaveLength(3);
  expect(visibleFindings(seven, true)).toHaveLength(7);
  expect(moreLabel(4)).toBe("Show 4 more findings");
  expect(moreLabel(1)).toBe("Show 1 more finding");
});
```

Add a render test: a ready briefing shows the headline as the `h1`, and clicking a card opens a dialog titled with the finding title.

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/briefing`
Expected: FAIL

- [ ] **Step 3: Implement the view, cards and sheet**

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): Spotlight-style briefing with finding cards and detail sheet"
```

### Task 15: Ask view with streaming

**Files:**
- Create: `src/views/ask/{AskView,Answer,HowIGotThis,Composer,FollowUps}.tsx`, `src/views/ask/reducer.ts` (full), `reducer.test.ts`, `headline.ts`, `headline.test.ts`
- Delete: `src/features/chat/{ChatPanel,QuestionThread,reducer,reducer.test}.ts(x)`. `StepCard`, `VerificationBadge` and `labels.ts` move into `views/ask` and are restyled.

**Interfaces:**
- Consumes: the Task 12 store and `streamAsk`.
- Produces:
  - `Turn`: `{ id, question, provisional: string, final: boolean, answer: string | null, plan: string | null, notes: string[], steps: Step[], verification, error, startedAt: number, durationS: number | null, model }`
  - `threadReducer(state, action)` handles:
    - `text_delta`: appends to `provisional`
    - `plan`, `note`: store the text and set `provisional = ""`
    - `step_start`, `step_output`: as in v1
    - `answer_start`: `final = true`
    - `answer`: `answer = text` (replaces it when `revised`); `provisional = ""`
    - `verification`, `error`, `done` (sets `durationS`)
    - `hydrate`: builds turns from `QuestionRecord`s
  - `splitHeadline(md) -> { headline: string | null, body: string }`: takes the first non-empty line; strips a leading `#`s and surrounding `**`/`__`; returns `headline` null when the line is longer than 160 chars or the text has only one line.
  - `AskView` renders:
    - a centered 680 px column
    - user bubbles right-aligned (`#0071e3`, radius `18px 18px 4px 18px`)
    - the answer area: while streaming and not final, the provisional text in a muted style with a caret; then `Answer` with the headline (22 px semibold), the body markdown, the first chart block, `✓ Verified` (or a "Checked with notes" popover), and the `HowIGotThis` pill `How I got this · N steps · 4.2s`, which expands to the plan, notes and steps (each step expands to its code and output)
    - `FollowUps` pills taken from the answer's last list of suggestions, plus "Pin to Board"
  - `Composer`:
    - floats at the bottom with `.material` and radius 18
    - Enter sends, Shift+Enter adds a newline
    - the send button becomes Stop (an abort) while streaming
    - autofocus when the view opens or a palette "Ask" arrives
  - The stream captures `wid` when it starts and always dispatches to that `wid`.
  - The thread hydrates from `getQuestions(wid)` the first time a workspace opens.

- [ ] **Step 1: Write the failing tests**

```ts
test("tool turn text becomes a note and clears provisional", () => {
  let s = run(ask("q"), delta("Let me check"), { type: "note", text: "Let me check" });
  expect(last(s).provisional).toBe(""); expect(last(s).notes).toEqual(["Let me check"]);
});
test("answer_start marks streamed text final", () => {
  const s = run(ask("q"), delta("**The West.**\nBecause…"), { type: "answer_start" });
  expect(last(s).final).toBe(true); expect(last(s).provisional).toContain("The West");
});
test("revised answer replaces", () => {
  const s = run(ask("q"), { type: "answer", text: "a" }, { type: "answer", text: "b", revised: true });
  expect(last(s).answer).toBe("b");
});
test("splitHeadline", () => {
  expect(splitHeadline("**The West, by about 11%.**\nWest orders…")).toEqual({ headline: "The West, by about 11%.", body: "West orders…" });
  expect(splitHeadline("Just one line").headline).toBeNull();
  expect(splitHeadline("x".repeat(200) + "\nbody").headline).toBeNull();
});
```

Add a render test: streaming deltas appear before `done`, and Stop aborts the controller.

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/ask src/state`
Expected: FAIL

- [ ] **Step 3: Implement the reducer, headline split and components**

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): streaming Ask view with headline answers and How I got this"
```

### Task 16: Board

**Files:**
- Create: `src/views/board/{BoardView,BoardCard,ExportMenu}.tsx`, `src/views/board/reorder.ts`, `reorder.test.ts`
- Delete: `src/features/dashboard/{InsightCard,OverviewView}.tsx` (the overview moves to the inspector in Task 17)

**Interfaces:**
- Consumes: `getInsights`, `patchInsight`, `deleteInsight`, `createInsight`, `reorderInsights`, `exportUrl`.
- Produces:
  - `reorder(ids: string[], activeId: string, overId: string) -> string[]` (wraps `arrayMove`; returns the same array instance when nothing moves)
  - `BoardView`:
    - a CSS-columns masonry layout (`columns: 320px`, gap 16)
    - `@dnd-kit/sortable` with `KeyboardSensor` + `PointerSensor` (activation distance 6 px) and screen-reader announcements
    - optimistic reorder, then `reorderInsights`; on failure it rolls back and shows a toast
  - `BoardCard`:
    - a title editable in place (Enter or blur saves; Escape cancels)
    - the block (chart, table, text or answer)
    - a note field
    - a "…" `Menu`: Remove (toast "Removed from Board · Undo" recreates the insight at the same position) and Download PNG (charts only, via `Plotly.downloadImage`)
  - `focusInsight` scrolls the card into view and flashes it with an accent ring for 1 s.
  - `ExportMenu` offers Notebook (.ipynb) and Report (.md), as links to `exportUrl`.
  - The empty state reads `Pin answers and findings to build your board.`

- [ ] **Step 1: Write the failing tests**

```ts
test("reorder moves and keeps identity when unchanged", () => {
  expect(reorder(["a", "b", "c"], "a", "c")).toEqual(["b", "c", "a"]);
  const ids = ["a", "b"]; expect(reorder(ids, "a", "a")).toBe(ids);
});
```

Add a render test: with three cards, pressing space on a drag handle, then ArrowRight, then space, calls `reorderInsights` with the new order.

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/board`
Expected: FAIL

- [ ] **Step 3: Implement the board**

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): sortable masonry board with inline editing, undo and export"
```

### Task 17: Table inspector, virtualized tables, restyled dialogs

**Files:**
- Create: `src/inspector/TableInspector.tsx`, `src/inspector/inspector.test.tsx`
- Modify: `src/components/DataTable.tsx` (virtualized), `src/features/data/ConnectionDialog.tsx`, `src/features/settings/{SettingsDialog,ProviderCard}.tsx`
- Modify (backend): `app/overview.py` gains `preview: {columns, rows}` (≤ 200 rows) in `build_overview`; `backend/tests/app/test_insights_exports.py` asserts it

**Interfaces:**
- Consumes: `getOverview`, `reconnectSource`, `getPreferences`, `patchPreferences`, `useTheme`.
- Produces:
  - `TableInspector`:
    - slides in from the right (420 px, `.material`, spring), opened from a sidebar table or the palette; Escape and the close button dismiss it
    - sections: the metrics row, quality warnings (orange), distributions (small charts), the correlation heatmap, and a Preview `DataTable` of 200 rows
  - `DataTable({ columns, rows, height })` virtualizes rows with `@tanstack/react-virtual` (row height 32) and keeps a sticky header.
  - Settings is a `Sheet` with:
    - the provider cards restyled
    - a "Write briefing with AI" `@radix-ui/react-switch` bound to preferences, with the hint "Uses your selected model; numbers are always checked."
    - Appearance: System / Light / Dark
  - The connection dialog is a `Sheet` using the same form logic (`connectionForm.ts` unchanged). It also has a Reconnect mode (prefilled name, password-only field).

- [ ] **Step 1: Write the failing tests**

```python
def test_overview_has_preview(client, wid_with_sample):
    o = client.get(f"/api/workspaces/{wid_with_sample}/overview", params={"source": "files", "table": "orders"}).json()
    assert len(o["preview"]["rows"]) == 200 and "revenue" in o["preview"]["columns"]
```
```tsx
test("DataTable renders only visible rows", () => {
  render(<DataTable columns={["a"]} rows={Array.from({ length: 1000 }, (_, i) => [i])} height={320} />);
  expect(screen.getAllByRole("row").length).toBeLessThan(40);
});
test("AI briefing switch patches preferences", async () => { /* toggle → patchPreferences({ai_briefing:false}) */ });
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/app/test_insights_exports.py -q` and `npx vitest run src/inspector src/components src/features`
Expected: FAIL

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run both suites**

Run: `uv run pytest -q` and `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend backend && git commit -m "feat(ui): table inspector, virtualized tables, restyled settings and connections"
```

### Task 18: Command palette and toasts

**Files:**
- Create: `src/palette/{CommandPalette.tsx,commands.ts,commands.test.ts}`
- Modify: `src/App.tsx` (mount `<Toaster />` from sonner and the palette; global ⌘K / Ctrl+K)

**Interfaces:**
- Consumes: the store, `listWorkspaces`, `getSchema`, the models list, `useTheme`, `exportUrl`.
- Produces:
  - `Command`: `{ id, group: "Ask" | "Actions" | "Workspaces" | "Tables" | "Models", title, keywords?: string[], run: () => void }`
  - `scoreCommand(cmd, query) -> number`: 0 means no match. A title prefix scores highest, then a word prefix, then an in-order subsequence (fuzzy); keywords also count.
  - `filterCommands(cmds, query) -> Command[]`:
    - sorted by score, then group order Actions, Workspaces, Tables, Models
    - when `query.trim()` is non-empty, the last item is always `{ group: "Ask", title: \`Ask: ${query}\` }`, which switches to Ask and sends the query
  - `buildCommands(ctx) -> Command[]`:
    - actions: New workspace, Upload files, Connect a database, Load sample data, Regenerate briefing, Export notebook, Export report, Toggle appearance, Open settings
    - one command per workspace ("Switch to …"), per table ("Open orders" opens the inspector) and per model ("Use Claude Sonnet …")
  - `CommandPalette` is cmdk `Command.Dialog` with `shouldFilter={false}` and `filterCommands` as the filter (so it's testable). Centered at 620 px, `.material`, radius 18. Arrow keys and Enter work; Escape closes.
  - Toasts: sonner, bottom-center, styled with the tokens. They are used for pins, removals (with Undo), exports and errors.

- [ ] **Step 1: Write the failing tests**

```ts
test("prefix beats fuzzy and Ask is last", () => {
  const r = filterCommands([cmd("Open orders"), cmd("Export report"), cmd("Toggle appearance")], "or");
  expect(r[0].title).toBe("Open orders");
  expect(r.at(-1)!.title).toBe("Ask: or");
});
test("empty query lists actions without Ask", () => {
  expect(filterCommands([cmd("New workspace")], "").some(c => c.group === "Ask")).toBe(false);
});
test("fuzzy subsequence matches", () => {
  expect(scoreCommand(cmd("Regenerate briefing"), "rgb")).toBeGreaterThan(0);
  expect(scoreCommand(cmd("Regenerate briefing"), "zzz")).toBe(0);
});
```

Add a render test: ⌘K opens the dialog, typing then Enter runs the top command, and Escape closes it.

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/palette`
Expected: FAIL

- [ ] **Step 3: Implement the palette, commands and toasts**

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): command palette and toasts"
```

### Task 19: Lazy Plotly, code splitting, bundle budget

**Files:**
- Modify: `src/components/PlotlyChart.tsx`, `src/App.tsx` (lazy views), `frontend/package.json` (`"size"` script), `.github/workflows/*.yml` (run `npm run size` after the build)
- Create: `frontend/scripts/check-bundle.mjs`, `src/components/PlotlyChart.test.tsx`

**Interfaces:**
- Produces:
  - `PlotlyChart` loads Plotly with `const Plotly = (await import("plotly.js-dist-min")).default` in an effect, caching the module promise. It shows a `Shimmer` of the chart's height until the import resolves.
  - It themes the layout from CSS variables (transparent paper and plot, `--secondary` axis text, `--separator` grid, the system font) and re-themes when `data-theme` changes.
  - Views (`BriefingView`, `AskView`, `BoardView`), `SettingsSheet`, `TableInspector` and `CommandPalette` load through `React.lazy`.
  - `check-bundle.mjs`:
    - reads `dist/index.html`
    - collects the entry script and every `modulepreload` link
    - gzips each file with `zlib.gzipSync`
    - fails (exit 1) when the sum exceeds 350 × 1024 bytes or when any of them contains `plotly`
    - prints a table of the sizes

- [ ] **Step 1: Write the failing test**

```tsx
test("plotly is imported lazily", async () => {
  const spy = vi.fn(); vi.doMock("plotly.js-dist-min", () => { spy(); return { default: { react: vi.fn(), purge: vi.fn() } }; });
  const { default: PlotlyChart } = await import("./PlotlyChart");
  expect(spy).not.toHaveBeenCalled();
  render(<PlotlyChart figure={{ data: [], layout: {} }} />);
  await waitFor(() => expect(spy).toHaveBeenCalled());
});
```

- [ ] **Step 2: Run the test and the size check to see them fail**

Run: `npx vitest run src/components/PlotlyChart.test.tsx && npm run build && npm run size`
Expected: the test FAILs, or the size check fails because Plotly is in the entry

- [ ] **Step 3: Implement lazy loading and the size script**

- [ ] **Step 4: Run the tests, build and size check**

Run: `npx vitest run && npm run build && npm run size`
Expected: PASS, with an entry total of ≤ 350 kB gzipped

- [ ] **Step 5: Commit**

```bash
git add -A frontend .github && git commit -m "perf(ui): lazy Plotly and views with a 350 kB entry budget"
```

### Task 20: Docs, Docker persistence and browser verification

**Files:**
- Modify: `README.md` (new screenshots section, the features list, the §9 known limits verbatim in meaning), `docs/demo-script.md` (a briefing-first walkthrough), `Dockerfile` (only if the frontend build needs it)

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Update the README and demo script**

- [ ] **Step 2: Run the full suites**

Run: `cd backend && uv run pytest -q && uv run ruff check .` and `cd frontend && npx vitest run && npm run lint && npm run build && npm run size`
Expected: all PASS

- [ ] **Step 3: Check Docker persistence**

Run:
- `docker compose up --build -d`
- load the sample through the UI, ask one question (if no key is configured, check the error path) and pin a finding
- `docker compose restart app`
- reload the browser

Expected: the same workspace, data, briefing and board, with Postgres reachable as before.

- [ ] **Step 4: Check in the browser pane**

Open `http://127.0.0.1:8000`. For each view (Briefing, Ask, Board, inspector, settings, palette), check light and dark mode, and take screenshots.

Then check:
- the 900 px collapse (`resize_window` 880×900)
- the palette with the keyboard only (⌘K, type, arrows, Enter, Escape)
- tabs with arrow keys
- board reorder with the keyboard (space, arrows, space)
- emulated reduced motion (no transforms animate)
- no console errors
- the network panel shows the Plotly chunk fetched only when the first chart renders

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "docs: v2 README, demo script and known limits"
```

---

## Self-review notes

- **Spec coverage:**

  | Spec section | Task(s) |
  |---|---|
  | §6.1 visual language | 11 |
  | §6.2 layout and 900 px collapse | 13 |
  | §6.3 Briefing | 14 |
  | §6.3 Ask | 15 |
  | §6.3 Board | 16 |
  | §6.3 Sidebar | 13 |
  | §6.3 Settings | 17 |
  | §6.3 Palette and toasts | 18 |
  | §6.4 workspaces | 1–3 |
  | §6.5 briefing | 9–10 |
  | §6.6 tools and sample | 5–8 |
  | §6.7 streaming | 4, 15 |
  | §6.8 performance | 17 (virtualization), 19 |
  | §8 tests | across tasks; Docker and browser checks in 20 |
  | §9 known limits | 4 (kernel note), 3 (unavailable sources), 20 (README) |
  | §10 races | 3 (409), 12 and 15 (history race) |

- **Builder additions beyond the spec:**
  - a `prefs` table and `/api/preferences` (where the "Write briefing with AI" toggle lives)
  - `PUT …/insights/order` (atomic board reorder)
  - `…/sources/{name}/reconnect`
  - `preview` in the overview (inspector rows)
  - `StepRecord.source` (needed to rebuild SQL cells)
  - `fit_best` extracted from `train_and_evaluate` (`what_if` needs the fitted model)
- **Grounding units:** templates write percentages and points, so the planner stores `*_pct` and `*_pts` metrics alongside the fractions. This sidesteps the deferred verifier minors ("3.5x", sign) rather than fixing them.
