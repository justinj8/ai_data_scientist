# Public hosting: a live, multi-visitor AI Data Scientist

## Why

The app is a portfolio piece. Recruiters and anyone else should be able to open a link and use the real tool —
upload a file or load the sample data, read the Briefing, explore the Dashboard, and ask questions — without
installing anything. Today it is a single-user local app: everything is shared server-wide and it trusts whoever
reaches it, so it cannot simply be put online.

## Decisions taken with the user

- **Audience:** the public, recruiters first.
- **Approach:** a live public app (chosen over a static recorded showcase on Vercel and over private hosting).
- **Model costs:** visitors bring their own API key for Ask; the owner pays for no model use. Briefing, Dashboard,
  Board and Data use no model, so they work with no key.

## Approaches considered

| | What | Trade-off | Outcome |
|---|---|---|---|
| A | Static showcase on Vercel replaying recorded sessions | $0 and riskless, but visitors can't use their own data | Not chosen |
| B | Live public app on a container host, a private temporary workspace per visitor, bring-your-own key | Real tool for anyone; several days of work, ~$10–30/month, the owner runs untrusted code | **Chosen** |
| C | Private hosting behind a login for invited people | Quick, but not public | Not chosen |

Vercel can't run the backend in any of these: it needs long-lived Jupyter kernels run as separate OS users via
`sudo`, a persistent disk, and minutes-long streamed answers.

## Goals

- Anyone with the link gets a working app in seconds, with no sign-up.
- Each visitor's workspaces, files, history and pins are visible only to them.
- Ask works with a key the visitor pastes in; the key never touches the server's disk or logs.
- Code the agent runs cannot reach the internet, other visitors' files, or the app's credentials.
- Running cost is predictable and small; abuse is bounded by limits, not by trust.
- The local app (Docker on 127.0.0.1) behaves exactly as today. Everything here is behind one setting.

## Non-goals

- Accounts, login, or keeping work beyond 24 hours idle.
- Database connections, ChatGPT/Grok sign-in, or any stored credentials in the public app.
- More than one machine, or high traffic.
- Paying for visitors' model use.

## Anti-goals (failure even if it "works")

- One visitor can read, list or change another visitor's workspace by any route.
- A visitor's API key is written to disk, a log, an error message, or the browser's long-lived storage.
- Analysis code can open a connection to anything except the app's own data bridge.
- A surprise bill: an unbounded number of machines, kernels, uploads or disk.

## Design

### 1. Public mode

A new setting `ADSCI_PUBLIC` (default off). The server reports it at `GET /api/config` as `{public: true}` so the
frontend can adapt. Every change below applies only when it is on.

### 2. Visitors and isolation

- **Visitor id:** the first request sets `adsci_visitor` (random 128-bit id, signed with the app secret, `HttpOnly`,
  `Secure`, `SameSite=Lax`, 30-day expiry). No sign-up. `SameSite=Lax` also stops cross-site POSTs (uploads, asks)
  from carrying the cookie.
- **Ownership:** the `workspaces` table gains an `owner` column (null for local mode). One FastAPI dependency
  resolves `wid` for every `/api/workspaces/{wid}/…` route and answers **404** (not 403) when the caller doesn't own
  it, so ids can't be probed. `GET /api/workspaces` lists only the caller's own. Routes that take no `wid` but touch
  workspace data are reviewed one by one in the plan.
- **First visit:** the visitor gets one empty workspace; the existing "Load sample data" button fills it.
- **Expiry:** a background sweep every 15 minutes deletes workspaces idle for 24 hours (row, files, kernel).
- **Caps per visitor:** 3 workspaces; 25 MB per uploaded file (local stays at 200 MB); 100 MB of files per workspace.

### 3. Bring-your-own key

- The Add-a-model dialog keeps the key in the tab's `sessionStorage`, so it is gone when the tab closes, and never
  in `localStorage`.
- Each Ask request sends the provider and key in headers (`X-Model-Provider`, `X-Model-Key`) over HTTPS. The chat
  route builds the adapter with the existing `AdapterFactory.for_api_key` for that one request and doesn't keep it.
- `POST /api/public/check-key` validates a key by listing its models and returns the model choices; nothing is
  stored. The model picker uses this list instead of `/api/models` (which reads stored credentials).
- Key hygiene: request logging redacts `X-Model-Key`; provider error text is scrubbed of the key before it is
  returned or logged.
- The credentials routes (`/api/credentials/*`) and OAuth routes (`/api/auth/*`) answer 404.

### 4. Turned off in public mode

- **Database connections** (every engine): the SQLite engine takes a server file path, so it could open the app's
  own `adsci.db`; remote engines would let visitors probe the host's private network. The Data sidebar's
  "Connect a database" and the connection routes are removed; uploads and the sample data remain.
- ChatGPT and Grok sign-in (their redirects only work on localhost) and the stored-credential store.
- The compose file's Postgres sample service isn't deployed.

### 5. Limits

- **Rate limits per visitor** (in memory, sliding window): 30 asks/hour, 30 uploads/hour, 10 new workspaces/day;
  a coarser per-IP limit (by `Fly-Client-IP`, the only forwarded header trusted) stops visitors who drop cookies.
  Over the limit → 429 with a plain message.
- **Kernels:** the existing pool of 16 sandbox users bounds concurrency. When none is free, the request answers
  503 "Busy, try again in a minute" instead of waiting. Each run keeps the existing 60-second timeout.
- **Memory:** a 4 GB machine; the container's limit kills a runaway kernel, not the app.

### 6. Kernels can't reach the network

The image's entrypoint runs as root only long enough to install firewall rules, then drops to the `adsci` user:

- For kernel UIDs 2000–2015: allow loopback TCP to the app's port (the data bridge at `/internal/`), reject all
  other output (IPv4 and IPv6, including DNS).
- The app user and root keep normal network access (the app must reach the model providers).

Verified by a test that runs `urllib.request.urlopen("https://example.com")` in a kernel and expects it to fail,
while `sql()` through the bridge still works.

### 7. Hosting

- **Fly.io**, one machine (shared-cpu-2x, 4 GB) in one region, a 10 GB volume at `/app/data`, HTTPS on
  `<app-name>.fly.dev`. Machines are VMs where the entrypoint is root, so the firewall in section 6 works.
  `auto_stop_machines` stops it when idle, so a quiet month costs far less than the ~$25 always-on price.
- Secrets via `fly secrets`: `ADSCI_SECRET_KEY` (signs cookies, encrypts the store). `ADSCI_ALLOWED_HOSTS` set to
  the fly.dev host.
- The existing boundary middleware (refuses API calls from the container's own addresses) stays. A spike confirms
  Fly's proxy reaches the app from a non-local address; if not, the boundary keys on the proxy's header instead.
- The owner creates the Fly account and runs `fly auth login`; the deploy itself (`fly launch`/`fly deploy`) is run
  from this repo with `fly.toml` checked in.

### 8. Frontend

- On `public: true`: a slim notice under the toolbar — "Public demo. Files are deleted after 24 hours idle; don't
  upload anything sensitive. Your API key stays in this tab." — dismissible per session.
- Ask without a key: the composer explains that Ask needs the visitor's own key, with the Add-a-model button.
- Hide "Connect a database", ChatGPT/Grok sign-in and the stored-credentials parts of Settings.
- 429 and 503 answers show as plain toasts.

## Testing

- **Isolation:** visitor B gets 404 on every workspace route for A's workspace (a parametrized test over the route
  table, so a new route can't skip the check); list shows only own.
- **Keys:** an Ask with a fake adapter receives the header key; afterwards the data dir and captured logs contain no
  trace of it; credentials and auth routes 404.
- **Off switches:** database connection routes 404 in public mode; local mode unchanged (existing suite).
- **Limits:** upload over 25 MB rejected; rate limit returns 429; pool exhaustion returns 503; the sweep deletes an
  idle workspace and its files.
- **Network:** the kernel egress test from section 6, run in the deployed machine and in Docker with the entrypoint.
- **Spike before building:** on a throwaway Fly machine, confirm iptables owner rules work and how the proxy's
  source address looks.

## Left to the builder

Exact rate-limit numbers within the ranges above, notice wording, sweep interval, and the order routes are
migrated, as long as the parametrized isolation test covers every workspace route.
