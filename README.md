# Apollo: The AI Data Scientist

Ask questions about your data in plain English. An agent plans the analysis, runs SQL, Python, statistical tests
and machine-learning models, **checks every number in its answer against the results**, and shows each step's
code so you can verify it.

## What it does

- **Bring your data:** upload CSV or Excel files (each sheet becomes a table), or connect live databases:
  PostgreSQL, MySQL/MariaDB, SQLite, SQL Server, Snowflake and BigQuery. Several sources can be open at once, and
  questions can span them.
- **Choose your model:** the latest Claude Opus (default), Claude Sonnet, OpenAI GPT or xAI Grok. "Latest" is
  read from each provider's model list, so it stays current.
- **Bring your own access:** an API key for any provider, or **Sign in with ChatGPT** to use a Plus/Pro plan.
- **Data-science depth, not just charts:**

  | Tool | What it does | Built-in rigor |
  |---|---|---|
  | `profile_dataset` | Types, missing values, distributions, correlations | Flags ID columns, skew, outliers, duplicates, target leakage |
  | `statistical_test` | Group comparisons and associations | Picks t / Welch / Mann-Whitney / ANOVA / Kruskal / chi-square / Fisher / Pearson / Spearman from assumption checks (tests of means whenever the sample is large enough by Cochran's rule); reports effect size and a CI that matches the test (Hodges-Lehmann for Mann-Whitney), with Holm-corrected Welch or Dunn post-hoc tests |
  | `train_model` | Classification or regression | Baseline vs linear vs gradient boosting, 5-fold CV plus held-out test (or a time-based split), date columns turned into features, leakage checks, permutation importance with the direction of each top feature, confusion matrix, precision, recall and Brier score |
  | `regression_analysis` | "How does Y relate to X, holding Z fixed?" | OLS or logistic regression with robust (HC3) errors, CIs, odds ratios, named reference levels, multicollinearity (VIF) and thin-data checks |
  | `explain_change` | Why a metric went up or down | Splits the change across segments so contributions add up exactly, ranks dimensions by how unevenly the change falls, separates mix from rate (averages) or volume from value per row (totals) |
  | `forecast` | Time-series forecasting | Seasonality detection, ETS vs SARIMA chosen by rolling-origin backtest against a seasonal-naive baseline, 95% intervals |
  | `detect_anomalies` | Unusual days or rows | STL residual robust z-scores, or Isolation Forest with contributing features |
  | `segment` | Customer/record segments | k-means with k chosen by silhouette (on a sample for big tables), unusable columns skipped with a note, profiles of what distinguishes each segment |
  | `ab_test` | Experiment readout | Sample ratio mismatch check against the planned split, minimum detectable effect, absolute and relative lift with CIs, optional CUPED variance reduction |
  | `survival_analysis` | Time to churn or any event | Kaplan-Meier curves with CIs and median time, counting rows still waiting as censored; log-rank test; Cox hazard ratios with a proportional-hazards check |
  | `funnel` | Step-by-step conversion | Ordered steps from an event log or step columns, conversion with CIs, the weakest step, segment gaps chi-square tested and Holm-adjusted |
  | `rfm_segments` | Customer value | Recency / frequency / monetary scores and named segments (Champions, At risk...) with their share of revenue |
  | `concentration` | "Top 20% = X%" | Top 1/10/20/50% shares, entities for 50% and 80%, Gini, HHI, Lorenz curve |
  | `detect_changepoints` | When a level shifted for good | Penalized binary segmentation on a regular series, before/after means with Welch tests, seasonality warning |
  | `bootstrap_ci` | CIs without a formula | BCa bootstrap for medians, percentiles, trimmed means, ratio metrics, one group or a difference |
  | `plan_experiment` | Sizing a test before it runs | Sample size per variant and run time for a target lift, power and alpha, Bonferroni for several arms |
  | `diff_in_diff` | Effect of a change that reached one group | Two-way regression with errors clustered by unit (or HC3), the 2×2 table of means, the treated-minus-comparison gap per period, and a pre-period test for parallel trends |
| `propensity_weighting` | Effect of a treatment that wasn't randomized | Logistic propensity scores, inverse propensity weighting and a doubly robust (AIPW) estimate with its CI; ATE or ATT; trims propensities outside [0.01, 0.99], reports overlap, covariate balance (SMD) before and after weighting, and effective sample sizes |
| `interrupted_time_series` | Effect of an intervention on one series | Segmented regression on a regular series with the pre-period trend and weekday or month effects, Newey-West errors, level and slope change, cumulative effect against the counterfactual with a CI, and a placebo check halfway through the pre-period |
| `cohort_retention` | Retention by signup cohort | Cohort matrix and retention curves |
  | `what_if` | Scenario on a fitted model | Reports a model prediction, not a causal estimate |
  | `search_context` | Look up the business context | Metric definitions and their SQL, rules, column notes, verified answers and their queries; numbers in a verified answer never count as evidence for a new one |
| `run_sql`, `run_python`, `create_chart` | Anything else | Read-only SQL guard; a stateful Jupyter kernel |

- **Business context:** tell Apollo what your data means on the **Context** page: a few lines about the business,
  rules every answer must respect, metric definitions (with optional SQL), and notes on columns. **Draft from data**
  fills empty column notes with types, ranges and common values for you to correct. In Ask, **Mark verified** keeps an
  answer and the queries behind it. The agent follows the context in every answer, reuses a verified answer's method
  for similar questions (running its queries again on today's data), and the reviewer flags an answer that computes
  a defined metric some other way. See [Business context](#business-context).
- **Combine data:** join, stack or summarize tables from any mix of sources (a database table and an uploaded
  sheet, say) into one saved dataset. It shows up under Data like any other table and works in the briefing, Ask,
  the Board, the inspector, the palette and notebook exports. See [Combine data](#combine-data).
- **A briefing when you load data:** the app profiles your largest tables (up to 4) and writes a short list of
  findings; each finding has a chart except the data-quality summary. The numbers in a finding are computed in
  code, not by a model. If a model is configured, it can
  reword the findings, and its wording is checked against the computed numbers. With no API key you still get
  the full briefing in plain template wording.
- **Streaming Ask:** answers stream in as they are written. Each answer leads with a headline, and a
  **How I got this** section shows the plan, the SQL or Python, and the tool results behind it.
- **A Board you keep:** pin charts, tables and findings, drag to reorder (or use the keyboard), and export the
  board as a notebook or a Markdown report.
- **Saved workspaces:** each workspace keeps its data sources, briefing, chat history and board in a local SQLite
  store, so they come back after a restart. Database passwords are stored encrypted.
- **More analyses:** an A/B test readout (sample ratio mismatch check, minimum detectable effect, CUPED),
  cohort retention, and what-if scenarios. A what-if result is a model prediction, not a causal estimate.
- **Glass over mountains:** every view sits on a mountain photograph (a daytime range in light mode, a night sky
  in dark mode) with the interface on frosted-glass panes. Light and dark follow your system or a choice in
  Settings, and the panes turn solid when your system asks for reduced transparency. Also a ⌘K command palette, a
  table inspector with virtualized tables, and toasts.
- **Causal estimates, with their assumptions checked:** "did the launch raise sales?" gets difference in
  differences (with a parallel-trends check), propensity weighting (doubly robust, with overlap and balance
  checks) or an interrupted time series (with a placebo check), depending on the data. Each result names the
  assumption it rests on, and the reviewer flags causal language that isn't backed by one of these designs or
  that ignores a failed check. On the sample data, propensity weighting puts the promo uplift on order revenue at
  7.0% (95% CI 5.6% to 8.5%, after adjusting for region, category and channel), close to the 7.6% planted in it.
- **Investigate mode:** switch on *Investigate* in the composer and ask "why did churn rise?". The agent first
  pins down what changed (how much, when, where), writes three to five testable hypotheses, then tests each one
  in its own branch (up to three at a time, each with its own step budget, about 35 steps in all instead of
  12). Each branch ends with a verdict (supported, partly, ruled out or unclear), a confidence and the effect's
  size. The report ranks the causes, lists what was ruled out and cites the step behind each claim (`[H2.3]`
  opens hypothesis 2's third step). It is verified like any answer, against every result of the investigation.
  Limits are in `ADSCI_INVESTIGATE_*` settings.
- **Verified answers:** every number in an answer must appear in a tool result (at the precision shown), and a
  reviewer pass checks for causal over-reach, ignored assumptions and small samples. Problems trigger one revision;
  the answer is stamped *Verified* or *Needs review*.
- **Reproducible:** export the whole session as a runnable Jupyter notebook, or as a Markdown report with pinned
  insights.

**Try it live:** [apollo-ai-data-scientist.fly.dev](https://apollo-ai-data-scientist.fly.dev). Bring your own Claude,
OpenAI or xAI API key; it stays in your browser tab. Files are deleted after 24 hours idle. Connect the read-only
sample database with one click, or your own database if it's reachable from the internet; its password is used while
the demo is awake and never saved.

## Quick start

Requires Docker.

```bash
docker compose up --build
```

Open http://127.0.0.1:8000 and click **Load sample data**. The briefing appears with no key needed; the first
briefing in a fresh container can take about 30 seconds. To use Ask,
add a key (or sign in with ChatGPT) under **Settings**, then try a suggested question. Workspaces are saved in
the `adsci-data` volume, so they survive `docker compose restart app`. A demo Postgres database with the same data runs alongside: connect to it from the
app with host `postgres`, port `5432`, database `retail`, user `analyst`, password `analyst` (read-only).

If you ran v1 before, its demo Postgres volume has no `experiment` table. Recreate it once with
`docker compose up -d --force-recreate --renew-anon-volumes postgres` (or `docker compose down -v`, which also
deletes your saved workspaces).

Keys can also go in a `.env` file (copy `.env.example`).

## How it works

```mermaid
flowchart LR
  UI["React app<br/>briefing · ask · board"] -- "question (SSE stream back)" --> API["FastAPI<br/>/api/workspaces"]
  API <--> Store["SQLite workspace store"]
  API --> Brief["Briefing<br/>facts in code · optional AI wording"]
  API --> Orch["Agent loop<br/>plan → tool calls → answer"]
  Orch <--> LLM["Provider adapters<br/>Anthropic · OpenAI · xAI"]
  Orch --> Tools["Tool registry<br/>profile · stats · model · forecast · anomalies · segment · A/B · cohorts · what-if · SQL · Python · chart"]
  Tools --> Data["Data sources<br/>DuckDB (files) · SQLAlchemy (6 databases)"]
  Tools --> Kernel["Jupyter kernel per session"]
  Kernel -- "sql() over localhost, token-protected" --> API
  Orch --> Verify["Verifier<br/>numeric grounding + critic"]
```

- **Briefing** (`backend/src/adsci/briefing/`): findings and their numbers are computed in code. If a model is
  configured and "Write briefing with AI" is on in Settings, it rewrites the wording, and each rewrite is checked
  against the computed numbers; a rewrite that fails the check falls back to the template text.
- **Workspaces** (`backend/src/adsci/app/store.py`): a SQLite store holds each workspace's sources, briefing,
  chat history and board. Database passwords are encrypted with the same key as other credentials.
- **Agent loop** (`backend/src/adsci/agent/orchestrator.py`): a hand-written tool-use loop over a
  provider-neutral message format, so the same conversation can continue on a different model. It streams
  `plan`, `step_start`, `step_output`, `answer_start`, `answer`, `verification` and `usage` events to the UI. Steps are capped
  (12 by default), and tool errors go back to the model so it can fix its own SQL or code.
- **Provider adapters** (`backend/src/adsci/llm/`): Anthropic Messages API and the OpenAI-compatible Responses
  API (OpenAI and xAI). Claude's thinking blocks and OpenAI's encrypted reasoning items are replayed unchanged
  between turns, and history is append-only so reasoning stays valid.
- **Tools** (`backend/src/adsci/tools/`, `backend/src/adsci/analytics/`): each analysis is a plain, unit-tested
  Python function; the tool wrapper turns it into a compact summary for the model and rich tables and charts for
  the UI. The exported notebook calls the same functions, so it reproduces the agent's numbers exactly.
- **Safety:** SQL is parsed with sqlglot and must be a single `SELECT` on loaded tables (row-limited, statement
  timeout, read-only sessions where the database supports them; DuckDB file access is disabled). The Python
  kernel reaches data only through the backend's guarded `sql()` endpoint and gets an allowlisted environment.
  In Docker each running kernel gets its own OS user (from a pool of 16) that cannot read the app's data
  directory, where the encrypted
  credentials and their key live, and the app refuses API calls that come from inside the container, so
  analysis code can't change or delete stored credentials either, and sessions can't reach each other's kernels.
- **Use a read-only database account.** The SQL guard also blocks functions that run SQL on other servers or
  have side effects (`OPENQUERY`, `EXTERNAL_QUERY`, `query_to_xml`, `SYSTEM$…`, `pg_terminate_backend`, …), but
  a parser can't know every vendor function. A read-only login is the real guarantee, especially on SQL Server,
  which has no read-only session mode.

## Business context

Each workspace has a Context page (⌘6). Everything on it is saved as you type and copied with the workspace.

- **About the business** and **Rules** go into the agent's instructions word for word.
- **Metrics** have a name, a definition, an optional unit and optional SQL with the source it runs on. When a
  question uses a metric, the agent computes it as defined and names the definition in its answer. The reviewer
  sees the definitions too, so an answer that computes the metric another way is sent back for one revision.
- **Columns** hold a note per column. **Draft from data** describes each empty column from up to 50,000 rows (an
  identifier, a date range, a number range with its median, a category's common values) and never overwrites a
  note you wrote.
- **Verified answers** come from Ask: **Mark verified** on an answer keeps the question, the answer and the SQL and
  Python steps that worked. The agent sees the list of verified questions and fetches one with `search_context`
  when a question resembles it. It re-runs the queries rather than repeating old numbers: a number that appears
  only in a verified answer is not accepted as evidence for a new answer.

The context is kept within about 8,000 characters of the prompt. Beyond that, the agent finds the rest with
`search_context`.

## Combine data

A combined dataset is a saved table built from two or more others. Join rows on key columns, stack same-shaped
tables (a 2024 sheet and a 2025 sheet), or summarize the finer side first when the two sides are at different
levels of detail. A combined dataset can feed another one, so three or more sources work.

There are two ways in, and both create and edit the same datasets:

- **Data tab (the map):** every source and table is a card. Drag a column onto a column in another card to join
  them, or drag a card onto a card to stack them. A popover shows the suggested match and a live preview.
- **Combine sheet:** pick tables from the command palette, the sidebar or the inspector's **Combine with…**,
  review the suggested matches and the live preview, then save.

Before you save, you see how many rows matched on each side, duplicate-key fan-out (with an offer to summarize
first, for example orders per month and region) and type mismatches. Suggestions come from column names,
compatible types and real value overlap. Each input can also be narrowed with row filters (conditions joined with
AND); filters on database tables run in the database.

Database tables are copied into the workspace as snapshots, so combined datasets are fast, work offline and
survive restarts. Each card and dataset shows its snapshot time, and **Refresh** pulls the tables again. A snapshot
is capped at 200,000 rows (counted after summarizing); a dataset built from a capped pull is marked **Partial**.
Removing a source that datasets use asks first ("Used by ..."); if you go ahead, those datasets show as
**Broken** until you edit them. Click any card to see its raw rows in the inspector.

## Screenshots

<!-- Screenshots are added by the maintainer; these files do not exist yet. -->

| | |
|---|---|
| ![Briefing](docs/screenshots/v2-briefing.png) | ![Ask](docs/screenshots/v2-ask.png) |
| Briefing: findings computed from the data | Ask: a streamed answer with "How I got this" |
| ![Board](docs/screenshots/v2-board.png) | ![Dark theme](docs/screenshots/v2-dark.png) |
| Board: pinned results, reorderable and exportable | Dark theme |

Background photographs are from [Unsplash](https://unsplash.com), used under the
[Unsplash License](https://unsplash.com/license).

## Models and credentials

| Provider | API key | Use a subscription |
|---|---|---|
| Anthropic (Claude Opus, Sonnet) | Yes | No. Anthropic's terms don't allow third-party apps to use Claude Pro/Max plans. |
| OpenAI (GPT) | Yes | Yes: **Sign in with ChatGPT** (Plus/Pro), OpenAI's supported flow for open-source local apps. |
| xAI (Grok) | Yes | Experimental and off by default. xAI doesn't offer sign-in for third-party apps yet; it turns on only with an OAuth client ID xAI issued to you (`ADSCI_XAI_OAUTH_CLIENT_ID`). |

Credentials are encrypted at rest (Fernet; key in the OS keychain, or a private key file in Docker), never logged,
and never placed in prompts, notebooks or exports.

## Evaluation

`evals/questions.yaml` holds 24 questions whose answers are planted in the sample data, including a null effect
(region does not affect churn) and a causation trap. Run them across models:

```bash
uv run --project backend python -m adsci.evals.run --models opus,sonnet,gpt,grok
```

Results are written to `evals/results/results.md`: accuracy, steps, tool-error rate, verified-answer rate, latency
and cost per model. *(Not yet run: it calls paid APIs.)*

## Development

```bash
uv sync --project backend
uv run --project backend python sample_data/generate.py   # sample data
uv run --project backend adsci                            # API on :8000
npm --prefix frontend install && npm --prefix frontend run dev   # UI on :5173
```

Tests: `cd backend && uv run pytest` (463 tests, 1 skipped; set `ADSCI_TEST_PG_URL` to include the live Postgres test) and
`cd frontend && npx vitest run`.

```
backend/src/adsci/
  agent/      orchestrator, prompts, verifier, history
  llm/        neutral types, Anthropic + OpenAI/xAI adapters, model registry
  auth/       encrypted credential store, Sign in with ChatGPT, SuperGrok device flow
  tools/      tool framework and the agent's tools
  analytics/  profiling, statistics, modeling, forecasting, anomalies, segmentation
  data/       file loaders (DuckDB), database sources (SQLAlchemy), SQL guard
  kernel/     per-session Jupyter kernel, notebook recorder
  app/        FastAPI routes, sessions, dashboard overview
frontend/src/ React + TypeScript dashboard
sample_data/  seeded generator with planted ground truth
evals/        evaluation questions and results
```

## Limits

- The Python kernel has timeouts and output caps, and in Docker it runs as a separate user, but it is **not** a
  hardened sandbox: it has network access. When you run natively (`uv run adsci`) it runs as your user and can
  read anything you can, including the app's credential store, so prefer Docker for anything but development.
  For a public deployment, run each session's kernel in its own container or a service like E2B.
- Built for a single local user: no accounts or sign-in.
- **Python kernel variables are not restored after a restart.** Workspaces, data, briefings, chats and the board
  come back, but a variable you created in a Python step is gone until you re-run that step. The agent is told
  when its kernel is new.
- **Database connections reopen from saved settings.** If a password has changed since, the source shows as
  "Unavailable" until you use **Reconnect**.
- **AI wording is checked for numbers only.** The check confirms that every number in the reworded text matches a
  computed value. It does not judge whether the sentence around the number is a fair reading.
- **Very large tables are briefed from their first 200,000 rows.** Findings say so when this applies.
- **What-if results are model predictions, not causal estimates.** Their interval reflects row sampling
  (a bootstrap over rows) only, not the uncertainty of the model itself.
- **The briefing covers at most the 4 largest tables.** Ask about any other table directly.
- **Combined data is as fresh as its last Refresh.** Database tables are snapshots, not live views.
- **Database inputs to a combined dataset are capped at 200,000 rows** (or rows after summarizing). Larger ones are
  marked Partial.
- **Matching is exact**, after optional case and whitespace normalization. There is no fuzzy matching.
