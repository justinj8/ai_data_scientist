# AI Data Scientist v2 — Mac-app redesign, automatic briefing, saved workspaces

**Date:** 2026-11-23
**Status:** Approved 2026-11-23 (hybrid Mac app + Spotlight canvas)
**Builds on:** `2026-11-17-ai-data-scientist-design.md` (v1, merged as PR #1)

## 1. Intent

Turn the working v1 into something that feels world-class, for a resume portfolio. Two halves, built together:

1. **Look and feel:** a dashboard that feels like a Mac app Apple might ship. Minimal, calm, generous spacing, fluid and responsive interactions, polished enough to stand next to a product website.
2. **The system:** a smarter analyst that works for you before you ask, plus workspaces that survive restarts, so it behaves like a real product rather than a demo.

The user picked a **blend of two mockups**: the **Mac-app structure** (a quiet sidebar with workspaces, data and pinned items) around a **Spotlight-style canvas**: centered, airy, one big headline, a floating ask bar and a few large cards. It must not feel like a dense dashboard. The system direction is **"smarter analyst + saved workspaces"**. The approved mockup is `.superpowers/brainstorm/*/content/hybrid.html` (not committed); its layout is described below.

## 2. Goals

1. **Mac-app shell, Spotlight canvas.** A quiet translucent sidebar holds a workspace switcher, saved workspaces, data sources and pinned items. The main canvas is centered and airy, with a soft blue radial glow at the top. Quiet text tabs **Briefing · Ask · Board** sit in a light toolbar with the model picker and settings. A floating ask bar (⌘K) is the primary control.
2. **Automatic briefing.** When data is loaded or changed, the app writes a briefing of the most important findings on its own: a headline, then large finding cards (a label, a big number, a sentence, plus a chart in the detail sheet), each verified and clickable for detail and follow-up questions. It works without an API key.
3. **New analysis types**, available both to the agent (as tools) and to the briefing:
   - **A/B test readout:** lift with a confidence interval, p-value, sample-ratio-mismatch check, power and minimum detectable effect.
   - **Cohort retention:** a cohort × period table, a heatmap and the average retention curve.
   - **What-if scenario:** change a feature and see the model-predicted change in the outcome, with the caveat that it's a prediction, not a cause.
4. **Streaming answers.** Answer text appears word by word as the model writes it, instead of all at once at the end.
5. **Saved workspaces.** Workspaces are created, renamed, duplicated and deleted. Their data, connections, conversation history, briefing and board survive a restart. A workspace reopens exactly where you left it, except the Python kernel's variables (see §9).
6. **⌘K command palette.** Ask a question, switch workspace, open a table, switch model, toggle the theme, export.
7. **Data inspector.** Clicking a table opens a slide-in panel with its overview (metrics, quality warnings, distributions, correlations) and a preview of its rows.
8. **Fast first paint.** Plotly (about 4 MB) loads only when the first chart appears, and each view's code loads when that view is opened.

## 3. Non-goals

- Accounts, multi-user use, sharing over the network, cloud hosting.
- A native macOS app (this stays a web app that *feels* like one).
- Mobile-first design (it must work on narrow screens, but it is built for desktop).
- The 9 deferred minor review fixes, except those in code this redesign rewrites anyway (see §10).

## 4. Anti-goals

- **Copying Apple's brand:** no Apple logos, product names, SF Symbols assets or screenshots. We take the design *principles* (system font, clarity, deference, depth), not the trade dress.
- **A generic SaaS dashboard look:** identical cards everywhere, gradient washes, uppercase eyebrow labels on everything.
- **Motion that slows work down:** every animation must be under 300 ms, interruptible, and respect reduced-motion settings.
- **A briefing that invents numbers, or only works with a paid API key.**
- **Regressing v1's security work:** the SQL guard, the kernel sandbox, credential isolation, the host check, and so on.

## 5. Approaches considered

| Area | Options | Decision |
|---|---|---|
| UI components | **React + Tailwind with Radix primitives, Motion, cmdk, dnd-kit** / shadcn/ui / Mantine or Chakra | **Radix-based custom components** — full control over the look, accessible behavior for free; shadcn's default look is recognizable, and kits fight custom design |
| Persistence | **SQLite (stdlib `sqlite3`, WAL mode)** / one JSON file per workspace | **SQLite** — crash-safe writes, easy listing and search; JSON is simpler but fragile |
| Briefing | **Tested analytics compute facts; the model only writes wording (optional)** / the model runs the whole briefing as an agent | **Facts from code, wording from the model** — correct by construction, works with no key, cheap; the agent route is slow and costly on every upload |

All three were the builder's calls, made because the user handed over the "how".

## 6. Design

### 6.1 Visual language (direction A)

- **Type:** the system font stack (`-apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", sans-serif`), so it renders as SF Pro on a Mac. Scale: large title 34/41 bold, title 22/28 semibold, headline 17/22 semibold, body 15/22, callout 14/19, footnote 12/16. Numbers use tabular figures.
- **Color (light):**
  - background `#f5f5f7`; surface `#ffffff`
  - text: label `#1d1d1f`, secondary `#6e6e73`, tertiary `#86868b`
  - separator `rgba(0,0,0,.08)`; fill `rgba(0,0,0,.05)`
  - accent blue `#0071e3`; success green `#1d8a3a` for text and `#34c759` for fills; warning orange `#c35d00`; error red `#d70015`
- **Color (dark):** background `#000`/`#161617`, surface `#1c1c1e`, raised surface `#2c2c2e`, label `#f5f5f7`, secondary `#a1a1a6`, accent `#0a84ff`. The theme follows the system, with a manual override.
- **Canvas:** a white canvas with a soft radial glow at the top (`radial-gradient(1100px 480px at 50% -12%, #edf3ff, #fff 62%)`; in dark mode a faint blue over black). Content is centered (Briefing up to 860 px, Ask up to 680 px), with no dense grids or tile rows.
- **Materials:** the sidebar, toolbar, composer and sheets use translucency (`backdrop-filter: blur(30px) saturate(180%)` over a semi-opaque fill). Content surfaces are solid.
- **Depth:** hairline 0.5 px borders and very soft, large-radius shadows. Corner radii: 18 px windows and sheets, 14 px cards, 10 px controls, pill-shaped buttons.
- **Motion:** Motion springs (stiffness about 400, damping about 35). View switches cross-fade with a 4 px slide. Sheets slide up and dim the background. Board cards animate into place on reorder. All motion is off under `prefers-reduced-motion`.
- **Icons:** lucide at a 1.75 stroke, 16–18 px.
- **Copy:** plain sentence case. Every action is a verb ("Pin to Board", "Ask a follow-up"). Errors say what happened and how to fix it.

### 6.2 Layout

```
┌──────────────┬───────────────────────────────────────────────────────────┐
│ ◉ Retail ▾   │  [Briefing | Ask | Board]          Claude Opus 5.5 ▾  ⚙   │  ← translucent toolbar
│              ├───────────────────────────────────────────────────────────┤
│ Workspaces   │                                                           │
│  • Retail    │   (view content — max width 1040, centered, 40 px gutters)│
│  • Churn     │                                                           │
│ Data      +  │                                                           │
│  orders  71k │                                                           │
│  customers 5k│                                        ┌───────────────┐  │
│ Pinned       │                                        │ table inspector│  │ ← slide-in panel
│  Revenue…    │                                        └───────────────┘  │
└──────────────┴───────────────────────────────────────────────────────────┘
```

Below 900 px the sidebar becomes an overlay opened from a toolbar button.

### 6.3 Views

- **Briefing (Spotlight hero):**
  - A small pill caption ("Written when you loaded the data · Regenerate").
  - The top finding as a large headline (46 px bold, e.g. "Revenue grew 8.5% in 2025."), a one-line subtitle, and the floating ask bar ("Ask anything about your data", ⌘K).
  - Below, **three** large translucent cards (a label, one big number and a sentence); "Show N more findings" reveals the rest in the same style. No KPI tile row.
  - Clicking a card opens a sheet with the full chart, the supporting numbers, the method used, and "Ask a follow-up" and "Pin to Board".
  - A footer line reads "✓ Every number checked against your data".
  - While generating: a calm "Reading your data…" state with shimmering placeholders.
  - With no data: "Add data to get a briefing" with Upload / Connect / Sample buttons.
- **Ask (Messages meets Spotlight):**
  - A centered conversation (max 680 px). Your question appears as a right-aligned blue bubble.
  - Each answer leads with a **one-line headline** (22 px semibold, e.g. "The West, by about 11%."), then a short explanation, the key chart, a subtle "✓ Verified" mark, and a "How I got this · N steps · 4.2s" pill.
  - The pill expands to the condensed step list; each step expands to its SQL or Python and its output.
  - Suggested follow-ups and "Pin to Board" appear as small pills.
  - The answer streams in as it's written. The composer floats at the bottom (translucent, rounded, with a blue send button), and Stop replaces send while a question is running.
  - The agent's system prompt asks it to start every answer with that one-sentence headline (bold first line); the UI shows the first line as the headline.
- **Board:**
  - A responsive masonry grid of pinned items (charts, tables, answers, briefing findings).
  - Drag to reorder (dnd-kit, keyboard-accessible), inline title editing, notes, and a "…" menu per card (Remove, Download PNG).
  - Board-level Export menu: Notebook (.ipynb) or Report (.md).
- **Sidebar:**
  - Workspace switcher menu at the top: New workspace, Rename, Duplicate, Delete (with confirmation).
  - Workspaces list.
  - Data section, with a + menu: Upload files, Connect a database, Load sample data. Each source shows its tables and row counts, a context menu (Refresh schema, Remove) and an "unavailable" state with a Reconnect action.
  - Pinned section: clicking an item opens the Board scrolled to that card.
- **Settings:** a sheet with the same provider cards as v1, restyled.
- **Command palette (⌘K):** fuzzy search over actions, workspaces, tables and models, plus "Ask: <typed text>".
- **Toasts:** confirmations with Undo where possible ("Removed from Board · Undo").

### 6.4 Backend: saved workspaces

- `data_dir/adsci.db` (SQLite, WAL) holds these tables:
  - `workspaces(id, name, created_at, updated_at, model_key)`
  - `sources(workspace_id, name, kind, config_enc, created_at)`: `config_enc` is the database `ConnectionConfig`, Fernet-encrypted with the credential store's key. Files need no row (they live in the workspace's DuckDB).
  - `messages(workspace_id, seq, json)`: the neutral conversation history, including `provider_state`, so Claude's thinking blocks replay unchanged.
  - `questions(id, workspace_id, created_at, json)`: `QuestionRecord`.
  - `insights(id, workspace_id, ord, json)`.
  - `briefings(workspace_id, fingerprint, created_at, json)`.
- Files stay in `data_dir/workspaces/<id>/` (`files.duckdb` + `uploads/`).
- **`WorkspaceStore`** does CRUD and persistence. **`SessionManager`** becomes the in-memory cache of *open* workspaces: it loads from the store on first access and writes through on every change (source added or removed, question finished, insight changed, briefing written).
- **Reopening a workspace** opens its DuckDB file and recreates database sources from their decrypted configs. A database that can't be reached becomes an "unavailable" source with its error, not a failure. A new internal kernel token is issued.
- **Idle reaping** stops kernels only, as in v1.
- **Routes:** `/api/sessions/...` becomes `/api/workspaces/...`. New routes for list, create, rename, duplicate and delete; the same sub-routes as v1. A first launch creates a "My workspace" workspace. The frontend remembers the last-open workspace.
- **Notebook export** is rebuilt from the stored `QuestionRecord`s (each step keeps its code), so exports survive restarts. The in-memory `NotebookRecorder` is no longer the source of truth.

### 6.5 Backend: automatic briefing

- `adsci/briefing/` contains a deterministic **planner** that runs over the workspace's tables (at most 4 tables, picking the largest; sampled to 200k rows):
  - **Trend:** for a date column plus a numeric measure: last full period vs the one before (year if there's ≥2 years of data, else month), with the total.
  - **Seasonality:** strongest seasonal pattern (weekly or yearly) and its peak.
  - **Anomalies:** spikes and drops in the daily series (reuses `detect_anomalies`).
  - **Group difference:** the categorical × measure pair with the largest significant effect size (reuses `compare_groups`, capped).
  - **Drivers:** for a boolean or two-valued target-like column (names like churn, converted, cancelled, default, fraud, or any boolean), the top predictors with AUC vs baseline (reuses `train_and_evaluate`, sampled to ≤20k rows).
  - **A/B test:** if a column looks like an experiment variant (2–4 levels, names like variant, group, arm, treatment) next to a binary outcome, runs the A/B readout.
  - **Data quality:** the most important warnings.
- **Findings and ranking:** each finding records `{id, kind, label, value, title, text, metrics, chart, evidence, importance}`. `label` and `value` are the card's small label and big number, e.g. "A/B test" and "+1.5 pts". Ranking uses effect size and significance; the headline is the top finding's sentence.
- **Wording:** a template sentence for each kind by default. If a model is configured and the "Write briefing with AI" setting is on (default: on), the selected model rewrites the headline and finding sentences using only the facts. The result is checked with v1's numeric grounding against those facts; any sentence that fails falls back to its template.
- **When it runs:** a background task after data changes, keyed by a fingerprint of the sources and table row counts. The UI watches its status. It can be regenerated on demand. Results are stored in `briefings`.

### 6.6 Backend: new tools

Each tool follows the v1 pattern: a pure function in `analytics/`, a tool wrapper and unit tests with planted truth.

- **`ab_test(data, variant_col, metric_col, control=None)`:**
  - Binary metrics use a two-proportion z-test; continuous metrics use Welch's t-test.
  - Reports absolute and relative lift with a 95% CI and the p-value.
  - Runs an SRM chi-square against an equal split, plus power and the minimum detectable effect at 80% power.
  - More than 2 variants: each variant vs control, Holm-corrected.
- **`cohort_retention(data, entity_col, date_col, freq="M")`:** a cohort × period-offset retention matrix (%), a heatmap and the mean retention curve, capped at 24 cohorts and 24 periods.
- **`what_if(data, target, changes, features=None)`:**
  - Fits the best model as in `train_and_evaluate`, applies `changes` (`{feature: {"set"|"add"|"multiply": value}}`) to the rows and reports the mean predicted outcome before and after, with a bootstrap interval over rows.
  - The output always includes "model prediction, not a causal estimate".
- **Sample data:** the generator adds `experiment.csv` from a separate random stream, so existing data and ground truth are unchanged. It holds 20,000 visitors, variant A/B (50/50) and a converted flag, with a planted lift from 10.0% to 11.5%. It's added to `ground_truth.json` and to the SQLite and Postgres seeds, and the existing eval questions are unchanged. Cohorts use the existing orders data.

### 6.7 Streaming answers

- The orchestrator already streams `text_delta` for every turn. The UI shows deltas live as the provisional answer while a turn runs. If that turn ends with tool calls, the text becomes a note in "How I got this" and the answer area clears. If it ends with the answer, the text stays.
- No protocol change; one new event: `answer_start`, emitted when a turn finishes with no tool calls, so the UI can mark the streamed text final.

### 6.8 Performance

- Plotly is loaded with a dynamic `import()` inside the chart component.
- Briefing, Ask, Board and Settings are lazy-loaded.
- The initial JavaScript budget is ≤ 350 kB gzipped, excluding Plotly.
- Long tables are virtualized (up to 50 preview rows today; the inspector shows up to 200).

## 7. Constraints

- Keep the stack (FastAPI, React 19, Tailwind 4, Vite 8) and all of v1's security behavior. Every v1 test keeps passing, adjusted only for the `/api/workspaces` rename.
- Docker remains the supported run mode; `docker compose up --build` still works.
- New runtime dependencies are limited to: `@radix-ui/*`, `motion`, `cmdk`, `@dnd-kit/*`, `sonner`, `@tanstack/react-virtual`. No new backend dependencies.

## 8. Testing

- **Backend unit tests:**
  - `WorkspaceStore` CRUD and encryption: a password must never appear in plaintext in `adsci.db`.
  - Restart persistence: create a workspace, upload a file, add a SQLite connection, finish a question and pin an item. A fresh app on the same data dir should restore everything.
  - Briefing planner on sample data must find:
    - Q4 seasonality
    - the West group difference
    - churn driver `last_login_days` in the top 2
    - the 5 spike dates
    - the planted A/B lift with a CI containing it and no SRM
  - Template wording passes numeric grounding.
  - The three new tools against planted truth.
- **Frontend (vitest):**
  - Command palette filtering.
  - Briefing and chat reducers, including `answer_start` and provisional text.
  - Board reorder logic.
  - Workspace switching keeps state per workspace.
- **Browser checks (browser pane):** every view in light and dark, the 900 px collapse, keyboard-only use of the palette, the segmented control and board reorder, and reduced motion.
- **Docker:** a full compose rebuild; a workspace survives `docker compose restart app`.

## 9. Known limits (stated in the README)

- Python kernel variables are not restored after a restart. Re-running a step is needed, and the agent is told when its kernel is new.
- Database connections are reopened from saved settings. If a password has since changed, the source shows as unavailable until you reconnect.

## 10. Builder's calls (open to correction)

- Radix + Motion + cmdk + dnd-kit + sonner; SQLite via stdlib.
- The briefing uses facts from code; AI wording is on by default when a model is configured (a few cents per briefing), with a Settings toggle.
- The sample adds `experiment.csv` with a planted A/B lift.
- `/api/sessions` is renamed to `/api/workspaces` (no back-compat; same repo).
- Deferred minors fixed because they live in rewritten code: the ChatPanel history race, and the 409 busy-check race. The other 7 stay deferred.
- Light and dark themes follow the system by default.
- Tabs are quiet text tabs rather than a segmented control (as in the approved mockup).

## 11. Left to the builder

- Exact spacing values, animation tuning, chart styling details, finding-ranking weights and copy wording.
