# Public Hosting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Behind one setting, turn the single-user app into a public demo. Each visitor gets private, temporary workspaces. Ask runs on the visitor's own model key. Analysis code can't reach the network.

**Architecture:**
- **Visitors:** a signed visitor cookie identifies each visitor. Workspaces gain an `owner`, and one FastAPI dependency gates every `{wid}` route.
- **Off switches:** a `public` flag on `Settings` switches off database connections, stored credentials, OAuth and server-wide preferences.
- **Keys and limits:** Ask takes the key from request headers. Rate limits and caps live in a small `adsci.app.public` package.
- **Network:** a root entrypoint installs iptables owner rules for the kernel users, then drops to `adsci`.
- **Deploy:** Fly.io runs the existing Docker image.

**Tech Stack:** FastAPI, SQLite (`WorkspaceStore`), itsdangerous (cookie signing, already a Starlette dependency), iptables/ip6tables, Fly.io, React 19 + react-query.

**Spec:** `docs/superpowers/specs/2026-12-03-public-hosting-design.md`

**Branch:** `feat/public-hosting`, cut from `feat/polish`. PR #4 is still open, and this work builds on its UI. Rebase is not allowed, so if `feat/polish` changes, merge it in.

## Global Constraints

- **Setting:**
  - Everything is behind `ADSCI_PUBLIC` (default `false`).
  - With it off, the existing suite passes unchanged and no behaviour changes.
- **Visitor cookie:** `adsci_visitor`, a random 128-bit id signed with the app secret. Flags: `HttpOnly`, `Secure`, `SameSite=Lax`, 30-day `Max-Age`.
- **Isolation:** a workspace the caller doesn't own answers **404**, never 403.
- **Caps per visitor:** 3 workspaces, 25 MB per uploaded file, 100 MB of files per workspace. Local mode keeps 200 MB per file.
- **Expiry:** workspaces idle for 24 h are deleted (row, files, kernel); the sweep runs every 15 min.
- **Rate limits per visitor:** 30 asks/hour, 30 uploads/hour, 10 new workspaces/day.
  - Per-IP limits, using only `Fly-Client-IP`: 120 asks/hour, 120 uploads/hour, 30 new workspaces/day.
  - Over a limit → 429 with a plain message.
- **Kernel pool exhausted** → 503 `"Busy, try again in a minute."`
- **Key headers:** `X-Model-Provider` (`anthropic` | `openai` | `xai`) and `X-Model-Key`.
  - The key is never written to disk, logs, error text or `localStorage`.
  - It is used only for the request that carries it.
- **Off in public mode** (404): `/api/credentials*`, `/api/auth/*`, `/auth/callback`, `/api/connections/test`, `/api/workspaces/{wid}/connections`, `/api/workspaces/{wid}/sources/{name}/reconnect`, `PATCH /api/preferences`.
- **Kernel egress:** uids 2000–2015 may only open TCP to `127.0.0.1:<app port>`. Everything else is rejected, IPv4 and IPv6, DNS included.
- **Fly:** shared-cpu-2x, 4 GB, one machine, one region, 10 GB volume at `/app/data`, `auto_stop_machines`, HTTPS on `<app>.fly.dev`.
- **House rules:**
  - Run `uv run ruff check .`, never `ruff format`.
  - Commit with explicit paths, and no attribution lines.
  - Never push without the owner asking.

## Review Focus

1. **A visitor whose cookie is blocked or cleared** gets a fresh empty workspace, not an error loop.
   - Test: `test_visitor_without_cookie_gets_new_id_and_workspace` (Task 2).
2. **A tampered or foreign cookie** (a bad signature, or another deployment's secret) is treated as no cookie, never trusted.
   - Test: `test_tampered_cookie_is_replaced` (Task 2).
3. **An Ask whose provider rejects the key**: the error the visitor sees and the server log never contain the key, even when the provider echoes it back.
   - Test: `test_provider_error_echoing_key_is_scrubbed` (Task 5).
4. **The sweep deleting a workspace while that visitor has it open**: the next request answers 404, and the frontend creates a new workspace rather than breaking.
   - Backend test: `test_swept_workspace_answers_404` (Task 4).
   - Frontend test: `recovers_when_current_workspace_404s` (Task 8).
5. **Uploads that grow past 100 MB across several files**: the file that crosses the cap is refused, and the files before it stay.
   - Test: `test_workspace_byte_cap_counts_existing_files` (Task 4).

---

### Task 1: Fly spike (owner-assisted, throwaway)

Blocks only Tasks 7 and 9. Tasks 2–6 and 8 can go ahead while it waits.

**Files:** none committed. Notes go into the "Spike findings" section at the end of this plan.

- [ ] **Step 1:** The owner creates a Fly account, installs flyctl and runs `fly auth login`. These are the owner's steps, not the agent's.
- [ ] **Step 2:** Launch a throwaway machine from `debian:bookworm-slim`, using `fly machine run` with `--vm-memory 512` and the command `sleep inf`. Then `fly ssh console` into it.
- [ ] **Step 3: Check the firewall.**
  - Run `apt-get install -y iptables`.
  - Add `iptables -A OUTPUT -m owner --uid-owner 2000 -j REJECT`.
  - `useradd -u 2000 t`, then `su t -c "getent hosts example.com"`.
  - Expected: the lookup fails, and the same lookup as root succeeds.
  - Repeat with `ip6tables`.
- [ ] **Step 4: Check the proxy source address.**
  - Run `python3 -m http.server 8000` with an `[http_service]` on internal port 8000.
  - Request it from a laptop. The server log shows the peer address; it should be a 172.x or fdaa:: proxy address, not loopback.
  - Record whether `Fly-Client-IP` is present.
- [ ] **Step 5:** Destroy the spike app (`fly apps destroy`). Ask the owner first, since this deletes it permanently. Record the findings.

### Task 2: Public setting, visitor identity, ownership

**Files:**
- Modify: `backend/src/adsci/config.py`: add `public: bool = False` and `cookie_secure: bool = True`.
- Create: `backend/src/adsci/app/public/__init__.py` and `backend/src/adsci/app/public/visitor.py`.
- Modify: `backend/src/adsci/app/store.py`
  - Add an `owner TEXT` column through an idempotent migration: `ALTER TABLE` when `PRAGMA table_info` lacks the column.
  - `WorkspaceRow.owner: str | None`.
  - `create(name, wid=None, owner=None)`.
  - `list(owner: str | None = None)`, which filters when an owner is given.
  - `count_owned(owner) -> int`.
  - `idle_since(cutoff: datetime) -> list[str]`.
- Modify: `backend/src/adsci/app/sessions.py`
  - `create(name, owner=None)`.
  - `ensure_default(owner=None)`: in public mode, ensures this owner has at least one workspace.
- Modify: `backend/src/adsci/app/main.py`
  - Add `VisitorMiddleware` when `settings.public` is on.
  - Add `GET /api/config` → `{"public": settings.public}`.
- Modify: every router with `{wid}`: `workspaces.py`, `data.py`, `datasets.py`, `chat.py`, `insights.py`, `briefing.py`, `dashboard.py`. Each gets `dependencies=[Depends(owned_workspace)]` on its `{wid}` routes, or on the router for `datasets.py`, whose prefix carries `{wid}`.
- Test: `backend/tests/app/test_public_isolation.py`. Add a `public_client` fixture to `backend/tests/app/conftest.py`: `settings.public=True`, `cookie_secure=False`, with two `TestClient`s sharing one app.

**Interfaces (Produces):**
- `adsci.app.public.visitor.VISITOR_COOKIE = "adsci_visitor"`.
- `class VisitorMiddleware`, a pure-ASGI middleware:
  - It reads and verifies the cookie with `itsdangerous.URLSafeSerializer(secret, salt="visitor")`.
  - When the cookie is missing or invalid, it mints `secrets.token_hex(16)` and sets the cookie on the response.
  - It stores the id in `scope["state"]["visitor"]`.
- `def visitor_id(request: Request) -> str | None`: `None` in local mode.
- `def owned_workspace(request: Request, wid: str) -> None`. It raises 404 `"Workspace not found."` when the store row's `owner` is not `visitor_id(request)`, and does nothing in local mode.
- The secret comes from the existing `load_store_key(settings)` bytes, so there is no new secret file.

- [ ] **Step 1: Write the failing tests.**
  - `test_config_reports_public_flag`: `GET /api/config` returns `{"public": True}` here; the local `client` returns `False`.
  - `test_visitor_without_cookie_gets_new_id_and_workspace`: a fresh client calls `GET /api/workspaces`. Expect a `set-cookie` for `adsci_visitor` and exactly 1 workspace.
  - `test_tampered_cookie_is_replaced`: set the cookie to `"abc.def"`. The response sets a new cookie, and the list holds only a new workspace.
  - `test_list_shows_only_own`: visitors A and B each see only their own workspace ids.
  - `test_other_visitors_workspace_is_404_on_every_route`. It is parametrized over a route table built from `app.routes`: every `APIRoute` whose path contains `{wid}`, with each method.
    - Fill `{wid}` with A's id and other path params with `"x"`. Call as B and assert `status_code == 404`.
    - Add a guard assertion: the table has at least 30 entries, so an empty table can't pass.
  - `test_internal_bridge_not_cookie_gated`: `/internal/` routes are excluded from the table and keep their token check.
- [ ] **Step 2:** Run `cd backend && uv run pytest tests/app/test_public_isolation.py -v`. Expected: FAIL, because `/api/config` and the cookie don't exist yet.
- [ ] **Step 3:** Implement the settings, the middleware, the store migration, the `owned_workspace` dependency, owner-aware list and create, and `/api/config`.
  - `GET /api/workspaces` in public mode calls `ensure_default(owner)`, then `list(owner)`.
  - `POST /api/workspaces` passes `owner=visitor_id(request)`.
- [ ] **Step 4:** Run the isolation tests, then the full suite with `uv run pytest -q`. Expected: all pass, and local mode is unchanged.
- [ ] **Step 5:** Commit `feat(public): visitor cookie and per-visitor workspaces behind ADSCI_PUBLIC`.

### Task 3: Off switches

**Files:**
- Create: `backend/src/adsci/app/public/guards.py`.
- Modify:
  - `routes/models.py`: the credentials routes.
  - `routes/auth.py`.
  - `routes/data.py`: the connection routes, including reconnect.
  - `routes/preferences.py`.
  - `briefing/runner.py`: take a `public: bool` flag, never call `models.resolve` when it is set, and keep the deterministic briefing.
- Test: `backend/tests/app/test_public_off_switches.py`.

**Interfaces:**
- Consumes: `Settings.public` from Task 2.
- Produces: `def local_only(request: Request) -> None`, which raises 404 `"Not found."` when `settings.public` is on. It is used as a route dependency.

- [ ] **Step 1: Write the failing tests.**
  - `test_credentials_and_auth_routes_404`: parametrized over `GET /api/credentials`, `PUT /api/credentials/anthropic/api-key`, `DELETE /api/credentials/anthropic`, `POST /api/auth/chatgpt/start`, `POST /api/auth/grok/start`, `GET /api/auth/grok/status`, `POST /api/auth/openai/logout` and `GET /auth/callback`. Each answers 404.
  - `test_connection_routes_404`: `POST /api/connections/test`, `POST /api/workspaces/{own wid}/connections` and `POST /api/workspaces/{own wid}/sources/x/reconnect` answer 404.
  - `test_preferences_read_only`: GET returns `{"ai_briefing": false}`; PATCH answers 404.
  - `test_briefing_never_resolves_a_model`: a `ModelRegistry` stub whose `resolve` raises `AssertionError`. Load the sample data and build the briefing; it reaches the `ready` state.
  - `test_local_mode_unchanged`: the local `client` still gets 200 from `GET /api/credentials`.
- [ ] **Step 2:** Run `uv run pytest tests/app/test_public_off_switches.py -v`. Expected: FAIL.
- [ ] **Step 3:** Add `dependencies=[Depends(local_only)]` to those routes. The preferences GET returns `ai_briefing=False` in public mode. In `create_app`, pass `public=settings.public` to `BriefingRunner`.
- [ ] **Step 4:** Run the new tests and the full suite. Expected: PASS.
- [ ] **Step 5:** Commit `feat(public): switch off connections, stored credentials, sign-in and prefs in public mode`.

### Task 4: Caps and expiry sweep

**Files:**
- Create: `backend/src/adsci/app/public/limits.py`, holding the constants and cap checks.
- Modify:
  - `routes/data.py`: the upload byte limit becomes `max_upload_bytes(settings)`, plus a workspace total check.
  - `routes/workspaces.py`: the create and duplicate count cap.
  - `app/main.py` lifespan: a sweeper task when public.
- Test: `backend/tests/app/test_public_limits.py`.

**Interfaces:**
- Consumes: `WorkspaceStore.count_owned` and `idle_since`, and `SessionManager.delete(wid)`, from Task 2.
- Produces:
  - `MAX_WORKSPACES = 3`
  - `PUBLIC_FILE_BYTES = 25 * 1024 * 1024`
  - `PUBLIC_WORKSPACE_BYTES = 100 * 1024 * 1024`
  - `IDLE_TTL = timedelta(hours=24)`
  - `SWEEP_INTERVAL_S = 900`
  - `def max_upload_bytes(settings) -> int`
  - `def workspace_bytes(session_dir: Path) -> int`
  - `def sweep_idle(sessions: SessionManager, store: WorkspaceStore, now: datetime) -> int`: deletes only owned rows, so local rows are never swept.

- [ ] **Step 1: Write the failing tests.**
  - `test_fourth_workspace_refused`: create returns 429 `"You can have up to 3 workspaces. Delete one to make another."` The same applies to `/duplicate`.
  - `test_upload_over_25mb_refused`: a 26 MB upload → 413. Local mode still accepts 26 MB, checked with a small monkeypatched constant.
  - `test_workspace_byte_cap_counts_existing_files`: with the cap monkeypatched to 1 MB, upload 0.6 MB, then 0.6 MB. The second answers 413, and the first is still listed in the schema.
  - `test_sweep_deletes_idle_workspace_and_files`: backdate `updated_at` by 25 h. `sweep_idle` returns 1, the workspace dir is gone, and the row is gone.
  - `test_swept_workspace_answers_404`: after the sweep, `GET /api/workspaces/{wid}/schema` answers 404.
  - `test_sweep_skips_recent_and_unowned`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the caps and the sweep. The sweeper loop mirrors `reaper()` in `main.py` and runs `sweep_idle` through `asyncio.to_thread`.
- [ ] **Step 4:** Run the tests and the full suite. Expected: PASS.
- [ ] **Step 5:** Commit `feat(public): workspace, file and byte caps, and a 24-hour idle sweep`.

### Task 5: Bring-your-own key

**Files:**
- Create: `backend/src/adsci/app/public/keys.py`.
- Create: `backend/src/adsci/app/routes/public.py`, holding `POST /api/public/check-key`.
- Modify:
  - `routes/chat.py`: in public mode, build the adapter from the headers instead of `models.resolve`.
  - `app/main.py`: include the router, and install `KeyRedactingFilter` on the root logger when public.
- Test: `backend/tests/app/test_public_keys.py`.

**Interfaces:**
- Consumes: `AdapterFactory.for_api_key(provider, key)` and `ModelChoice` from `llm/registry.py`.
- Produces:
  - `PROVIDERS = ("anthropic", "openai", "xai")`.
  - `def key_from_headers(request) -> tuple[str, str]`. Missing or unknown headers raise `ProviderError("Add your own API key to ask questions.", user_action="update_credentials")`.
  - `def scrub(text: str, key: str) -> str`: replaces the key, and any 8+ character prefix of it, with `"[key]"`.
  - `class KeyRedactingFilter(logging.Filter)`: scrubs `X-Model-Key` values and anything shaped like `sk-...` or `xai-...` from log records.
  - `POST /api/public/check-key` reads the same headers. It returns `{"models": list[ModelChoice]}` from the adapter's model list, or 400 with the scrubbed provider message.

- [ ] **Step 1: Write the failing tests.**
  - `test_ask_uses_header_key`:
    - Monkeypatch `AdapterFactory.for_api_key` to record `(provider, key)` and return a fake adapter that answers `"ok"`.
    - Ask with the headers. The stream ends with `done`, and the recorded call is `("anthropic", "sk-test-123")`.
  - `test_ask_without_key_explains`: the stream's error event says `"Add your own API key…"` with action `update_credentials`.
  - `test_key_never_persisted`:
    - After an Ask with key `"sk-test-SECRET987"`, walk every file under `settings.data_dir` and assert the key bytes appear in none.
    - Assert `caplog.text` doesn't contain it either.
  - `test_provider_error_echoing_key_is_scrubbed`: the fake adapter raises `ProviderError("bad key sk-test-SECRET987")`. The streamed error message holds `[key]`, not the key.
  - `test_check_key_returns_models` and `test_check_key_rejects_bad_provider` (400).
  - `test_check_key_local_mode_404`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the key handling.
  - In `chat.py`, read the key before `events()` starts, and close over only the adapter, never the raw header value.
  - Scrub every `ErrorEvent.message` with the request's key.
- [ ] **Step 4:** Run the tests and the full suite. Expected: PASS.
- [ ] **Step 5:** Commit `feat(public): Ask with the visitor's own key, sent per request and never stored`.

### Task 6: Rate limits and the busy answer

**Files:**
- Create: `backend/src/adsci/app/public/ratelimit.py`.
- Modify: `routes/chat.py`, `routes/data.py` (upload) and `routes/workspaces.py` (create, duplicate) to add the limit dependencies. Modify `app/main.py` to add an exception handler for `PoolExhausted` → 503.
- Test: `backend/tests/app/test_public_ratelimit.py`.

**Interfaces:**
- Consumes: `visitor_id` (Task 2) and `adsci.kernel.pool.PoolExhausted`.
- Produces:
  - `class SlidingWindow(limit: int, window_s: float, clock=time.monotonic)` with `def hit(key: str) -> bool`. It keeps an in-memory `deque` per key and drops empty keys.
  - `def rate_limited(name: str, per_visitor: int, per_ip: int, window_s: float)`. It returns a dependency that checks both windows, keyed by the visitor and by `request.headers.get("fly-client-ip")`; the IP check is skipped when the header is absent. When over, it raises 429 `"You've hit the demo's limit for now. Try again later."`
  - The dependency instances are `ask_limit`, `upload_limit` and `create_limit`, with the numbers from Global Constraints.

- [ ] **Step 1: Write the failing tests.**
  - `test_sliding_window_allows_then_blocks_then_recovers`: uses a fake clock.
  - `test_ask_31st_in_hour_is_429`: monkeypatch the limit to 2; the third ask answers 429.
  - `test_ip_limit_applies_across_cookies`: two visitors with the same `Fly-Client-IP`, and the per-IP limit monkeypatched to 2.
  - `test_spoofed_forwarded_for_ignored`: `X-Forwarded-For` varies but has no effect.
  - `test_pool_exhausted_is_503`: monkeypatch `KernelUserPool.acquire` to raise `PoolExhausted`. An action that starts a kernel answers 503 with detail `"Busy, try again in a minute."`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the windows, the dependencies and the 503 handler.
  - The limiters are no-ops when `settings.public` is off.
  - Inside the Ask stream, `PoolExhausted` becomes `ErrorEvent(message="Busy, try again in a minute.", user_action="retry")`, because the response has already started.
- [ ] **Step 4:** Run the tests and the full suite. Expected: PASS.
- [ ] **Step 5:** Commit `feat(public): per-visitor and per-IP rate limits, and a 503 when every kernel is busy`.

### Task 7: Kernel network lockdown

Depends on Task 1's findings.

**Files:**
- Create: `docker/entrypoint.sh`, which runs as root. It applies the rules when `ADSCI_PUBLIC=true`, otherwise it does nothing, then runs `exec setpriv --reuid=adsci --regid=adsci --init-groups adsci`.
- Modify: `Dockerfile`:
  - Install `iptables` and `util-linux` (for `setpriv`).
  - Copy the entrypoint, `ENTRYPOINT ["/entrypoint.sh"]`.
  - Remove `USER adsci`; the entrypoint drops privileges itself.
- Create: `backend/tests/kernel/test_egress.py`. It is marked `@pytest.mark.egress` and skipped unless `ADSCI_EGRESS_TEST=1`, so it runs only inside the container.
- Modify: `backend/pyproject.toml` to register the `egress` marker.

**Interfaces:**
- Consumes: the uids 2000–2015 from the Dockerfile, and `ADSCI_PORT` (default 8000).
- Produces the rules. For both `iptables` and `ip6tables`, uid range `2000-2015`, in this order:
  1. `-o lo -p tcp --dport $ADSCI_PORT -d 127.0.0.1 -m owner --uid-owner 2000-2015 -j ACCEPT` (IPv4 only).
  2. `-m owner --uid-owner 2000-2015 -j REJECT`.
- The script runs under `set -eu` and fails closed: if a rule can't be installed in public mode, the container exits non-zero.

- [ ] **Step 1: Write the failing test.**
  - `test_kernel_cannot_reach_internet`: start a real sandboxed session and run `urllib.request.urlopen("https://example.com", timeout=5)` in the kernel. Expect an exception in the output.
  - `test_kernel_cannot_resolve_dns`: `socket.gethostbyname("example.com")` raises.
  - `test_kernel_bridge_still_works`: `sql("select 1")` returns 1.
- [ ] **Step 2: Build and run without the entrypoint change.**
  - Build with `docker build -t adsci:egress .`.
  - Run with `docker run --rm --cap-add NET_ADMIN -e ADSCI_PUBLIC=true -e ADSCI_EGRESS_TEST=1 adsci:egress sh -c "cd /app/backend && .venv/bin/pytest -m egress -q"`.
  - Expected: the internet tests FAIL, because the kernel can still reach the internet.
- [ ] **Step 3:** Write the entrypoint and the Dockerfile changes.
- [ ] **Step 4:** Rebuild and rerun the Step 2 command. Expected: 3 passed.
  - Also check `docker compose up` in local mode: the app answers 200 on `/api/health` and Ask works, proving local mode is unaffected.
- [ ] **Step 5:** Commit `feat(public): kernels can only reach the app's data bridge`.

### Task 8: Frontend public mode

**Files:**
- Create: `frontend/src/api/publicMode.ts`.
  - `useAppConfig()`: a react-query hook on `["config"]` that calls `api.getConfig()`, with `staleTime: Infinity`.
  - `getModelKey()` / `setModelKey()` / `clearModelKey()`: these read and write `sessionStorage` under the key `adsci.modelKey`, as JSON `{provider, key}`, inside try/catch.
- Modify: `frontend/src/api/client.ts`.
  - Add `getConfig(): Promise<{public: boolean}>` and `checkKey(provider, key): Promise<{models: ModelChoice[]}>`.
  - `request()` turns 429 and 503 into an `ApiError` with `status`, plus a `toast.error(detail)` once per message per 10 s.
- Modify: `frontend/src/api/sse.ts`: when `getModelKey()` returns a value, add the `X-Model-Provider` and `X-Model-Key` headers.
- Create: `frontend/src/shell/PublicNotice.tsx`, rendered by `AppShell.tsx` under the toolbar when public. It shows this exact copy:
  > Public demo. Files are deleted after 24 hours idle; don't upload anything sensitive. Your API key stays in this tab.

  It is dismissible, and the dismissal is kept in `sessionStorage`.
- Modify: `features/chat/ModelPicker.tsx` and `features/settings/ProviderCard.tsx`. In public mode, the "Add a model" form calls `api.checkKey`, then `setModelKey`, and the picker lists the returned models. It never calls `PUT /api/credentials`.
- Modify: hide "Connect a database" in `shell/DataSection.tsx`, `views/briefing/BriefingView.tsx` (`NoData`), `palette/CommandPalette.tsx` and `views/data/DataMapView.tsx`. Hide the ChatGPT/Grok sign-in in `features/settings/SettingsDialog.tsx`. Hide the AI-briefing toggle. In `NoData`, the subtitle drops "connect a database".
- Modify: `views/ask/Composer.tsx` (or `AskView` `Empty`). When public and there is no key, show `"Ask runs on your own API key. Add one to start."` with an "Add a model" button that opens the existing dialog.
- Modify: `shell/workspaceQueries.ts`. When the current workspace answers 404, refetch the list and select the first workspace.
- Tests: `frontend/src/api/publicMode.test.ts`, `frontend/src/shell/PublicNotice.test.tsx`, and cases in the existing `client.test.ts`, `sse.test.ts` and `shell.test.tsx`.

**Interfaces:**
- Consumes: `GET /api/config`, `POST /api/public/check-key`, the key headers, and the 429/503 detail strings from Tasks 2, 5 and 6.

- [ ] **Step 1: Write the failing tests.**
  - `model key lives in sessionStorage only`: after `setModelKey`, `localStorage.length === 0` and `sessionStorage` holds it.
  - `ask sends key headers when set` and `ask sends no key headers when unset`.
  - `429 and 503 show the server message as a toast`.
  - `public notice shows, dismisses and stays dismissed for the session`.
  - `connect a database is hidden in public mode`: render the shell with config `{public:true}` and expect `queryByText("Connect a database")` to be null. With `{public:false}` it is present.
  - `composer explains the key requirement when public and no key`.
  - `recovers_when_current_workspace_404s`.
- [ ] **Step 2:** Run `export PATH=/usr/local/bin:$PATH && cd frontend && npx vitest run`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement the frontend changes.
- [ ] **Step 4:** Run `npx vitest run && npx tsc --noEmit && npm run build && npm run size`. Expected: all pass, the bundle stays at or under 350 kB, and lint shows only the 2 existing warnings.
- [ ] **Step 5: Browser check.**
  - Run the app in Docker with `ADSCI_PUBLIC=true` and `ADSCI_COOKIE_SECURE=false`.
  - In the Browser pane: load the sample data, see the briefing, see the notice, open Ask, and see the key prompt.
  - Check phone width for horizontal scroll.
  - Don't enter a real key. Use a fake key to check that the error shown is the scrubbed provider message.
- [ ] **Step 6:** Commit `feat(public): public-mode UI: notice, bring-your-own key, hidden local-only features`.

### Task 9: Fly deployment

Depends on Tasks 1 and 7.

**Files:**
- Create: `fly.toml`.
  - `[build] dockerfile = "Dockerfile"`.
  - `[env] ADSCI_PUBLIC="true"`, `ADSCI_ALLOWED_HOSTS='["<app>.fly.dev"]'`.
  - `[http_service] internal_port=8000, force_https=true, auto_stop_machines="stop", auto_start_machines=true, min_machines_running=0`, with a `/api/health` check.
  - `[[vm]] size="shared-cpu-2x", memory="4gb"`.
  - `[mounts] source="adsci_data", destination="/app/data"`.
- Create: `docs/deploy-fly.md`, holding the owner's steps in order:
  1. `fly launch --no-deploy --copy-config`, choosing the app name.
  2. `fly volumes create adsci_data --size 10`.
  3. `fly secrets set ADSCI_SECRET_KEY=$(python -c 'import secrets;print(secrets.token_urlsafe(32))')`.
  4. `fly deploy`.
  5. Run the smoke checks.
- Modify: `backend/src/adsci/config.py`. Read `ADSCI_SECRET_KEY` when set, instead of creating the key file. `load_store_key` derives the Fernet key from it via SHA-256 → urlsafe base64.
- Modify: `backend/src/adsci/app/boundary.py`, only if the spike showed the proxy arrives from a local address. In that case, treat requests that carry `Fly-Client-IP` as external.
- Modify: `README.md`, adding a "Try it live" link once it is deployed.
- Test: `backend/tests/test_config.py::test_secret_key_from_env_is_stable`. The same env value gives the same Fernet key across two `load_store_key` calls, and no key file is created.

- [ ] **Step 1:** Write the failing config test, then run `uv run pytest tests/test_config.py -v`. Expected: FAIL.
- [ ] **Step 2:** Implement the env secret. Run the full suite. Expected: PASS.
- [ ] **Step 3:** Write `fly.toml` and `docs/deploy-fly.md`. The owner runs the deploy steps, and the agent can run `fly deploy` when asked.
- [ ] **Step 4: Smoke checks on `https://<app>.fly.dev`:**
  - `/api/config` returns `{"public":true}`.
  - Two browsers see different workspaces.
  - Sample data gives a briefing.
  - `/api/credentials` answers 404.
  - `fly ssh console -C "cd /app/backend && ADSCI_EGRESS_TEST=1 .venv/bin/pytest -m egress -q"` gives 3 passed.
- [ ] **Step 5:** Commit `chore(deploy): Fly config and deploy guide`.

## Spike findings

_(Filled in during Task 1.)_
