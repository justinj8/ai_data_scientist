# Combined Datasets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a workspace combine tables from any mix of sources (files and live databases) into saved combined datasets, built visually on a Data map or through a guided Combine sheet, backed by snapshots with Refresh.

**Architecture:**
- **Engine.** A combined dataset is a validated JSON recipe (join or stack; per-input filter and summarize). It is compiled with sqlglot into a DuckDB `VIEW` in schema `combined`, inside the workspace's existing `files.duckdb`.
- **Snapshots.** Database inputs are pulled, with filter and summarize pushed down, into tables in DuckDB schema `snap`.
- **Exposure.** A `CombinedDataSource` registered as source `combined` exposes the views to every existing consumer: agent tools, `sql()`, inspector, briefing and exports.
- **Frontend.** One recipe-builder reducer and preview hook drive both the map and the sheet.

**Tech Stack:**
- Backend: FastAPI, DuckDB, sqlglot, SQLAlchemy, stdlib sqlite3 store.
- Frontend: React 19, react-query, `@dnd-kit` and SVG for the map, Radix primitives and v2 tokens.

**Spec:** `docs/superpowers/specs/2026-11-30-combined-datasets-design.md`

## Global Constraints

- **No new dependencies**, backend or frontend. The map uses SVG plus `@dnd-kit`.
- **Keep v1 and v2 security:**
  - `guard_sql` on every query.
  - DuckDB `enable_external_access=False`.
  - Generated SQL is built as a sqlglot AST. Identifiers are quoted through `normalize_identifier`/`exp.to_identifier`, and values are bound as `exp.Literal`. User text is never pasted into SQL.
  - Database pulls go through each source's own `query()`.
  - Errors are scrubbed.
- **Snapshot cap:** 200,000 rows per database input, counted after filter and summarize. A truncated snapshot marks the dataset **Partial**.
- **Limits:**
  - at most 8 inputs per dataset;
  - the explosion guard blocks a save when the estimated result is over 2,000,000 rows;
  - preview shows 50 rows;
  - suggestion samples use up to 5,000 distinct values per side;
  - the temporary preview cache holds 8 entries per workspace, with a ~400 ms debounce on filter or summarize edits.
- **Names:**
  - The source name is `combined`.
  - DuckDB schemas are `snap` (snapshots) and `combined` (views).
  - Snapshot tables are `snap."<source>__<table>__<hash12>"`.
  - The view name is the dataset slug (`normalize_identifier(name)`).
- **Output columns** (spec §6.7):
  - Left-side columns keep their names.
  - A clashing right-side column becomes `<right table>_<column>`.
  - Each key pair becomes one column named after the left key; with "Everything" it is `COALESCE(l, r)`.
  - A bucketed key is `<column>_<bucket>` holding ISO text (`2025-01`, `2025-Q1`, `2025-W03`, `2025`, `2025-01-31`).
  - A `sum` measure keeps the column name; other aggregates are `<column>_<agg>`, and `count` is `row_count`.
  - A stack adds a `source_table` column.
- **Join keep values:** `matches | left | all`, labelled "Only matches", "All <left>" and "Everything".
- **Filter operators:** `= != > >= < <= between in contains is_empty not_empty`, joined with AND. `in` takes at most 200 values.
- **UI:**
  - Tabs are Briefing · Ask · Board · Data, with ⌘4 for Data.
  - Combined datasets use the purple chip `#5e5ce6`.
  - Snapshot age reads "Snapshot <time>".
  - Copy is sentence case and verb-first.
  - Motion stays under 300 ms and is off under reduced motion.
  - The Data tab, map and sheet are lazy-loaded.
  - The entry bundle stays ≤ 350 kB gzipped.

## Review Focus

1. **An input whose database becomes unavailable after the dataset was saved.** The dataset keeps working from its snapshot. Refresh shows "Couldn't refresh: … Showing the snapshot from <time>", and the view is never dropped. Pinned in Task 3 (`test_refresh_failure_keeps_snapshot`).
2. **Keys that repeat on both sides (many-to-many).** Preview reports `max_fanout`, a warning appears, and Save is refused above 2,000,000 estimated rows. The backend must enforce this too, not just the UI. Pinned in Task 4 (`test_explosion_guard_rejects_save`).
3. **Hostile or odd names and values:** column names with quotes, spaces or unicode, and filter values like `'; DROP`. They are quoted and bound safely, and the result still passes `guard_sql`. Pinned in Task 2 (`test_hostile_identifiers_and_values`).
4. **Deleting or renaming the inputs a dataset reads.** Removing a source returns 409 listing the datasets that use it, unless forced. When forced, the dataset becomes Broken with "Missing input: <table>" and Edit and Delete still work. Chained datasets show Broken too. Pinned in Task 6 (`test_remove_used_source_requires_force_and_breaks_dataset`).
5. **Keys of different types** (text month vs date, int vs text id). With normalize on, they are compared as text or bucket-aligned. With normalize off, validation fails with a clear message rather than returning zero matches silently. Pinned in Task 1 (`test_key_type_mismatch_message`) and Task 2 (`test_normalized_key_compare`).

## File Structure

**Backend (`backend/src/adsci/`)**

| File | Responsibility |
|---|---|
| `combine/__init__.py` | package |
| `combine/recipe.py` | Pydantic recipe models; `validate_recipe` against a catalog; slug and naming helpers |
| `combine/sql.py` | sqlglot AST builders: input pull SQL per dialect (filter, bucket, summarize); view SQL for join and stack; output column naming |
| `combine/snapshots.py` | `SnapshotManager`: take or pull into `snap`, temporary preview cache, promote, reference counting and garbage collection, refresh |
| `combine/service.py` | `CombineService`: create, update, delete, preview, refresh, restore, status (ok/partial/broken), explosion guard |
| `combine/source.py` | `CombinedDataSource` (the `DataSource` protocol over schema `combined`) |
| `combine/suggest.py` | key-pair suggestions and the summarize hint |
| `app/store.py` (modify) | `datasets` and `snapshots` tables plus CRUD; `copy_rows` includes them |
| `app/sessions.py` (modify) | register `combined` on build; duplicate and delete hooks |
| `app/routes/datasets.py` (new) | dataset, preview, suggest, refresh and datamap routes |
| `app/routes/data.py` (modify) | remove-source guard (409 `used_by`, `?force=true`) |
| `briefing/runner.py` (modify) | combined tables prioritized; fingerprint includes recipes and `taken_at` |
| `agent/prompts.py` (modify) | `combined` recipe lines plus "prefer combined datasets" rule |

**Frontend (`frontend/src/`)**

| File | Responsibility |
|---|---|
| `api/types.ts`, `api/client.ts` (modify) | `Recipe`, `Dataset`, `Preview`, `Suggestion`, `DataMap` types and calls |
| `views/combine/recipe.ts` (new) | `recipeReducer` plus helpers shared by the map and the sheet (pure) |
| `views/combine/usePreview.ts` (new) | debounced preview query |
| `views/combine/{CombineSheet,FilterChips,MatchRow,KeepControl,SummarizeRow,MatchStats,PreviewTable}.tsx` (new) | the guided sheet and its shared pieces |
| `views/data/{DataMapView,SourceCard,Links,LinkPopover,PreviewStrip,layout.ts}` (new) | the Data map tab |
| `shell/*` (modify) | Data tab plus ⌘4; sidebar Combined section; Combine… entries |
| `palette/commands.ts` (modify) | Combine…, Open Data map, Refresh all snapshots, Open <dataset> |
| `inspector/TableInspector.tsx` (modify) | recipe and snapshot header; "Combine with…" |

---

# Part 1 — Backend

Run backend commands from `backend/`: `uv run pytest -q`, `uv run ruff check .`.

### Task 1: Recipe models and validation

**Files:**
- Create: `backend/src/adsci/combine/__init__.py`, `combine/recipe.py`
- Test: `backend/tests/combine/test_recipe.py`

**Interfaces:**
- Produces:
  - `TableRef(source: str, table: str)`, `DatasetRef(dataset: str)`, and `Ref = TableRef | DatasetRef`.
  - `Condition(column: str, op: Literal["=","!=",">",">=","<","<=","between","in","contains","is_empty","not_empty"], value: Any = None)`.
  - `GroupKey(column: str, bucket: Literal["day","week","month","quarter","year"] | None = None)` and `Measure(column: str, agg: Literal["sum","mean","count","min","max"])`.
  - `Summarize(by: list[GroupKey], measures: list[Measure])` and `Input(ref: Ref, filter: list[Condition] = [], summarize: Summarize | None = None)`.
  - `KeyPair(left: str, right: str)`.
  - `Recipe(name: str 1–80, kind: Literal["join","stack"], inputs: list[Input] 2..8, keys: list[KeyPair] = [], keep: Literal["matches","left","all"] = "left", normalize: bool = False)`. A model validator enforces: join means exactly 2 inputs and at least 1 key; stack means no keys.
  - `Catalog` (Protocol): `columns(ref) -> dict[str, str] | None`, returning normalized column name → semantic type (`number|text|date|bool`), or None when the ref is missing; and `dataset_inputs(dataset_id) -> list[Ref]`.
  - `validate_recipe(recipe, catalog, self_id: str | None = None) -> list[str]`. It returns human messages and is empty when valid. It checks:
    - missing inputs ("Missing input: orders");
    - cycles ("A combined dataset can't include itself");
    - filter column exists, operator suits the type, and the value parses (numbers; ISO dates; `between` takes 2 values; `in` takes 1–200 values; `is_empty`/`not_empty` take no value);
    - summarize columns exist and measure types (sum, mean, min and max need numbers or dates for min/max; count takes any);
    - join keys exist on the *post-summarize* output of each side;
    - key types: equal; or a bucketed date against text; or anything when `normalize`. Otherwise the message is "orders.month is a date and targets.month is text. Turn on "Ignore case and spaces" or group orders by month."
  - `dataset_slug(name: str) -> str` = `normalize_identifier(name)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_join_needs_two_inputs_and_a_key(): ...          # pydantic ValidationError messages
def test_missing_input_and_cycle(catalog):
    assert "Missing input: nope" in validate_recipe(join("files.nope", "files.targets", [("a", "a")]), catalog)
    assert any("can't include itself" in m for m in validate_recipe(join_ds("D1", "files.targets"), catalog, self_id="D1"))
def test_filter_validation(catalog):
    msgs = validate_recipe(with_filter(cond("order_date", "between", ["2024-01-01"])), catalog)
    assert any("between needs two values" in m for m in msgs)
    assert validate_recipe(with_filter(cond("region", "in", ["West"] * 201)), catalog)  # over 200
def test_keys_checked_after_summarize(catalog):
    r = join_summarized("orders", by=[("order_date", "month"), ("region", None)], measures=[("revenue", "sum")],
                        right="targets", keys=[("order_date_month", "month"), ("region", "region")])
    assert validate_recipe(r, catalog) == []
def test_key_type_mismatch_message(catalog):
    msgs = validate_recipe(join("files.orders", "files.targets", [("order_date", "month")]), catalog)
    assert any("is a date and" in m and "Ignore case and spaces" in m for m in msgs)
```

(`catalog` is a fixture built from the sample `orders` and the workbook `Targets` sheet column types.)

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/combine/test_recipe.py -v`
Expected: FAIL (`ModuleNotFoundError: adsci.combine`)

- [ ] **Step 3: Implement the models and `validate_recipe`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/combine/test_recipe.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): recipe models and validation"
```

### Task 2: SQL builders (pull and view)

**Files:**
- Create: `backend/src/adsci/combine/sql.py`
- Test: `backend/tests/combine/test_sql.py`

**Interfaces:**
- Consumes: Task 1 models; `normalize_identifier`, `dedupe`, `table_expr` (data/identifiers.py); `guard_sql` (data/sql_guard.py).
- Produces:
  - `pull_sql(table: str, inp: Input, dialect: str, limit: int) -> str`. A guarded SELECT for a *database* input with:
    - WHERE from the filter, using bound literals; `contains` is a case-insensitive LIKE with `%` and `_` escaped;
    - GROUP BY from summarize, with buckets rendered as ISO text per dialect via sqlglot expressions (`DATE_TRUNC` plus format, or `strftime` on SQLite);
    - the output column names from the naming rules;
    - `LIMIT limit + 1`, so the caller can tell it was truncated.
  - `input_select(source_expr: exp.Expression, inp: Input) -> exp.Select`, the same filter, bucket and summarize logic in DuckDB for file and dataset inputs.
  - `output_columns(recipe, input_columns: list[list[str]], right_table: str) -> list[str]`, which applies spec §6.7.
  - `view_sql(recipe, sides: list[exp.Expression], input_columns: list[list[str]], right_table: str) -> str`. It returns `CREATE OR REPLACE VIEW combined."<slug>" AS …` for:
    - **join:** a LEFT, INNER or FULL join on the keys; keys are `COALESCE` for `all`; with `normalize`, both sides go through `lower(trim(cast(x as text)))`;
    - **stack:** `UNION ALL BY NAME` plus a `source_table` literal; a column whose types conflict across inputs is cast to text.

- [ ] **Step 1: Write the failing tests**

```python
def test_pull_sql_pushdown_sqlite_and_postgres():
    inp = Input(ref=TableRef(source="db", table="orders"), filter=[Condition(column="order_date", op="between", value=["2024-01-01", "2024-12-31"])],
                summarize=Summarize(by=[GroupKey(column="order_date", bucket="month"), GroupKey(column="region")], measures=[Measure(column="revenue", agg="sum")]))
    for d in ("sqlite", "postgres"):
        sql = pull_sql("orders", inp, d, 200_000)
        assert "GROUP BY" in sql.upper() and "200001" in sql
        assert guard_sql(sql, d, 200_001)                       # passes the guard unchanged in meaning
    assert run_on_sample_sqlite(pull_sql("orders", inp, "sqlite", 200_000)).shape[0] == 48   # 12 months × 4 regions in 2024
def test_hostile_identifiers_and_values():
    inp = Input(ref=TableRef(source="db", table='or"ders'), filter=[Condition(column='re"gion', op="=", value="'; DROP TABLE x; --")])
    sql = pull_sql('or"ders', inp, "postgres", 10)
    assert "DROP TABLE x" not in sql.replace("''", "")          # value stays a literal
    assert guard_sql(sql, "postgres", 11)
def test_output_columns_rules():
    assert output_columns(join_recipe(keys=[("order_date_month", "month"), ("region", "region")]),
                          [["order_date_month", "region", "revenue"], ["month", "region", "revenue_target", "region_note"]], "targets") \
        == ["order_date_month", "region", "revenue", "revenue_target", "region_note"]
    assert "targets_revenue" in output_columns(join_recipe(keys=[("id", "id")]), [["id", "revenue"], ["id", "revenue"]], "targets")
    assert output_columns(stack_recipe(), [["a", "b"], ["a", "c"]], "") == ["a", "b", "c", "source_table"]
def test_normalized_key_compare(duck):
    # duckdb tables l(k INT), r(k TEXT ' 7 ') joined with normalize=True → 1 match; normalize=False → validation would have refused
    ...
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/combine/test_sql.py -v`
Expected: FAIL

- [ ] **Step 3: Implement with sqlglot expressions only**

Build with `exp.select`, `exp.column`, `exp.Literal.string`/`number`, `exp.and_`, `exp.Group` and `transpile` for dialect output. No f-string SQL with user text; schema and identifier quoting goes through `exp.to_identifier(name, quoted=True)`.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/combine/test_sql.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): pushdown pull SQL and view builders"
```

### Task 3: Store tables, snapshots and the combined source

**Files:**
- Create: `backend/src/adsci/combine/snapshots.py`, `combine/source.py`
- Modify: `app/store.py`
- Test: `backend/tests/combine/test_snapshots.py`, `backend/tests/app/test_store.py`

**Interfaces:**
- Consumes: Task 2 `pull_sql`; `FileDataSource` (its DuckDB connection and lock, `files.py:180-181`); `WorkspaceStore`.
- Produces:
  - Store:
    - `datasets(id TEXT, workspace_id, name, json, created_at, updated_at, PRIMARY KEY(workspace_id, id))` and `snapshots(workspace_id, key, json, taken_at, PRIMARY KEY(workspace_id, key))`, both `ON DELETE CASCADE`.
    - Methods: `put_dataset(wid, id, name, recipe: dict)`, `datasets(wid) -> list[dict]` (with id, name, recipe, created_at, updated_at), `delete_dataset(wid, id)`, `put_snapshot(wid, key, meta: dict, taken_at)`, `snapshots(wid) -> dict[str, dict]`, `delete_snapshot(wid, key)`.
    - `copy_rows` copies both tables.
  - `SnapshotInfo(key, source, table, taken_at: datetime, rows: int, truncated: bool, total_rows: int | None, error: str | None = None)`.
  - `SnapshotManager(files: FileDataSource, store, wid, cap=200_000)`:
    - `ensure(source_name, src: DataSource, inp: Input, *, preview: bool) -> SnapshotInfo` pulls once per `key = f"{source}__{table}__{sha256(canonical(inp.filter, inp.summarize))[:12]}"`. A preview goes into DuckDB `temp` with an LRU of 8. A non-preview pull goes into `snap.<key>`. When a temporary copy exists, it is promoted with `CREATE TABLE snap.k AS SELECT * FROM temp.k` instead of re-pulling.
    - `refresh(key, src, inp) -> SnapshotInfo` re-pulls. On failure it keeps the old table and returns the info with `error` scrubbed.
    - `gc(referenced: set[str])` drops unreferenced `snap.*` tables and their rows.
    - `info(key) -> SnapshotInfo | None`.
  - `CombinedDataSource(files: FileDataSource)` with `dialect = "duckdb"`:
    - `schema()` lists views in schema `combined`, with row counts from `count(*)`.
    - `query(sql, limit)` runs `guard_sql` on a dedicated `files._con.cursor()` set up with `SET search_path = 'combined'`.
    - `test_connection()` does nothing; `close()` closes the cursor.
  - `FileDataSource` gets `ensure_schemas()`, which runs `CREATE SCHEMA IF NOT EXISTS snap; CREATE SCHEMA IF NOT EXISTS combined` and is called on open. Its `schema()` already filters `table_schema='main'`, so it stays unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_store_datasets_snapshots_roundtrip_and_copy(tmp_path): ...       # put/list/delete; copy_rows copies both
def test_ensure_pulls_once_and_promotes(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W", cap=200_000)
    a = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=True)
    b = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False)   # promoted, no second pull
    assert sqlite_src.calls == 1 and a.rows == b.rows == 48 and not b.truncated
def test_truncation_marks_partial(files, sqlite_src, store):
    info = SnapshotManager(files, store, "W", cap=1000).ensure("db", sqlite_src, ORDERS_RAW, preview=False)
    assert info.truncated and info.rows == 1000
def test_refresh_failure_keeps_snapshot(files, flaky_src, store):
    m = SnapshotManager(files, store, "W"); first = m.ensure("db", flaky_src, ORDERS_RAW, preview=False)
    flaky_src.fail_with("password authentication failed for user analyst: secret=hunter2")
    again = m.refresh(first.key, flaky_src, ORDERS_RAW)
    assert again.error and "hunter2" not in again.error and m.info(first.key).rows == first.rows
def test_gc_drops_unreferenced(files, sqlite_src, store): ...
def test_combined_source_lists_only_views_and_guards(files):
    files._con.execute('CREATE VIEW combined."x" AS SELECT 1 AS a')
    src = CombinedDataSource(files)
    assert [t.name for t in src.schema()] == ["x"] and src.query("SELECT * FROM x").shape == (1, 1)
    with pytest.raises(Exception): src.query("DROP VIEW x")
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/combine/test_snapshots.py tests/app/test_store.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the store tables, `SnapshotManager`, `CombinedDataSource` and `ensure_schemas`**

Every DuckDB write goes under `files._lock`. The pull goes through `src.query(pull_sql(...), limit=cap + 1)`, which reuses the source's guard and scrubbing.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/combine tests/app/test_store.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): snapshot manager, store tables and combined source"
```

### Task 4: CombineService (create, preview, refresh, status, guard)

**Files:**
- Create: `backend/src/adsci/combine/service.py`
- Test: `backend/tests/combine/test_service.py`

**Interfaces:**
- Consumes: Tasks 1–3; `Session` (`sources`, `files`, `unavailable`); `WorkspaceStore`.
- Produces:
  - `DatasetStatus = Literal["ok","partial","broken"]`.
  - `DatasetOut(id, name, recipe: Recipe, status, problem: str | None, rows: int | None, snapshots: list[SnapshotInfo], updated_at)`.
  - `MatchStats(left_matched: int, left_total: int, right_matched: int, right_total: int, max_fanout: int)` (zeros for stacks).
  - `PreviewOut(columns: list[str], rows: list[list], row_count: int, match: MatchStats | None, warnings: list[str], estimated_rows: int)`.
  - `CombineService(session, store)`:
    - `list() -> list[DatasetOut]`
    - `preview(recipe) -> PreviewOut` (uses preview snapshots; does not create a view)
    - `create(recipe) -> DatasetOut` and `update(id, recipe) -> DatasetOut` (validate, then guard, then promote snapshots, then `CREATE OR REPLACE VIEW`, then persist, then `gc`)
    - `delete(id)` (drop the view, persist, `gc`)
    - `refresh(id | None) -> list[DatasetOut]` (`None` refreshes all)
    - `restore()`, called from `SessionManager._build`, recreates missing views from recipes and computes status
    - `used_by(source: str) -> list[str]` returns dataset names
    - `mark_broken_for(source: str)`
  - Constants: `EXPLOSION_LIMIT = 2_000_000`, `PREVIEW_ROWS = 50`.
- Rules:
  - The estimate is `left × max_fanout` for a join (an exact `count(*)` on the joined preview). Above the limit, `create` and `update` raise `ValueError("This would create about {n:,} rows because keys repeat on both sides. Summarize one side first.")` and preview adds the same text to `warnings`.
  - Status:
    - **broken** when any input ref is missing (`problem="Missing input: <table>"`, propagated to chained datasets);
    - **partial** when any snapshot is truncated;
    - otherwise **ok**.
  - Warnings:
    - fan-out over 1: "Each <right> matches about N <left> rows. Summarize <left> first?";
    - a partial snapshot;
    - type casts in a stack;
    - null keys: "N rows have an empty key and won't match."

- [ ] **Step 1: Write the failing tests** (run against the sample: SQLite `retail.db` as a database source plus the uploaded `retail_workbook.xlsx` as files)

```python
def test_orders_by_month_region_join_targets(svc):
    d = svc.create(RECIPE_ORDERS_SUMMED_JOIN_TARGETS)          # filter 2025, sum revenue by month & region, keep left
    assert d.status == "ok" and d.rows == 48
    p = svc.preview(RECIPE_ORDERS_SUMMED_JOIN_TARGETS)
    assert p.match.right_matched >= 46 and p.match.right_total == 48
def test_orders_join_customers_all_matched(svc):
    p = svc.preview(RECIPE_ORDERS_JOIN_CUSTOMERS)
    assert p.row_count == 71_630 and p.match.left_matched == 71_630
def test_stack_2025_sheet_with_2024_orders(svc, truth):
    d = svc.create(RECIPE_STACK_2025_SHEET_AND_2024_DB)
    assert d.rows == truth["orders_2024_count"] + truth["orders_2025_count"]
    assert "source_table" in svc.session.get_source("combined").query(f'SELECT * FROM "{d_slug(d)}" LIMIT 1').columns
def test_filter_targets_west(svc):
    assert svc.preview(RECIPE_TARGETS_WEST_JOIN).row_count == 12
def test_explosion_guard_rejects_save(svc):
    with pytest.raises(ValueError, match="Summarize one side first"):
        svc.create(RECIPE_MANY_TO_MANY_ON_REGION)               # orders × customers on region
def test_chaining_and_cycle(svc): ...                          # dataset as input; self-reference refused
def test_refresh_all_and_unavailable_source(svc): ...          # refresh error kept per dataset, view intact
def test_restore_recreates_missing_views(svc): ...
def test_broken_when_input_missing(svc):                       # rows dropped from catalog → status broken, problem text
```

Derive `orders_2024_count` and `orders_2025_count` in the test from `orders.csv`; don't hard-code them.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/combine/test_service.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `CombineService`**

- [ ] **Step 4: Run the combine tests**

Run: `uv run pytest tests/combine -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): dataset service with preview, guard, refresh and status"
```

### Task 5: Match suggestions

**Files:**
- Create: `backend/src/adsci/combine/suggest.py`
- Test: `backend/tests/combine/test_suggest.py`

**Interfaces:**
- Consumes: the Task 3 catalog columns and the snapshot or preview data access.
- Produces:
  - `Suggestion(left: str, right: str, score: float, overlap: float, left_bucket: str | None, reason: str)`.
  - `SummarizeHint(side: Literal["left","right"], by: list[GroupKey], measures: list[Measure], reason: str)`.
  - `suggest(left_df: pd.DataFrame, right_df: pd.DataFrame) -> tuple[list[Suggestion], SummarizeHint | None]`. Inputs are samples of up to 5,000 distinct values per column. The result is ranked; weights are the builder's call, but the components are normalized name similarity, type compatibility, value overlap, and date-to-month or date-to-quarter alignment.
  - The hint is produced when one side has more than 1 row per key on average. Its default measures are `sum` of numeric non-key columns.

- [ ] **Step 1: Write the failing tests**

```python
def test_customer_id_ranks_first(orders, customers):
    s, _ = suggest(orders, customers); assert (s[0].left, s[0].right) == ("customer_id", "customer_id")
def test_month_alignment_and_summarize_hint(orders, targets):
    s, hint = suggest(orders, targets)
    assert any(x.left == "order_date" and x.right == "month" and x.left_bucket == "month" for x in s[:2])
    assert hint and hint.side == "left" and {g.column for g in hint.by} >= {"order_date", "region"}
def test_no_suggestion_for_unrelated(customers, experiment): assert suggest(customers, experiment)[0] == [] or suggest(...)[0][0].score < 0.3
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/combine/test_suggest.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `suggest`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/combine/test_suggest.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): key and summarize suggestions"
```

### Task 6: Routes and integration (sessions, briefing, prompt, remove-source guard)

**Files:**
- Create: `backend/src/adsci/app/routes/datasets.py`
- Modify: `app/main.py` (router), `app/sessions.py` (register `combined` and restore in `_build`; duplicate already copies the DuckDB file and rows), `app/routes/data.py` (remove-source guard), `briefing/runner.py`, `agent/prompts.py`
- Test: `backend/tests/app/test_datasets_routes.py`, `backend/tests/briefing/test_runner.py` (add), `backend/tests/agent/test_prompts.py` (add)

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces (routes under `/api/workspaces/{wid}`):
  - `GET /datasets` returns `{"datasets": [DatasetOut]}`.
  - `POST /datasets` creates; returns 201 `DatasetOut`, or 422 `{"detail": [messages]}`.
  - `PUT /datasets/{id}` and `DELETE /datasets/{id}` (204).
  - `POST /datasets/preview` returns `PreviewOut`, or 422 with messages.
  - `POST /datasets/suggest {left: Ref, right: Ref}` returns `{"suggestions": [Suggestion], "summarize": SummarizeHint | null}`.
  - `POST /datasets/{id}/refresh` and `POST /snapshots/refresh` return `{"datasets": [DatasetOut]}`.
  - `GET /datamap` returns `{"cards": [{source, kind: "file"|"database"|"combined", dialect, table, rows, columns: [{name, type, key_like: bool}], snapshot: SnapshotInfo | null, dataset_id: str | null, status}], "links": [{dataset_id, from: {source, table, column?}, to: {...}, kind}], "layout": {…}}`.
  - `PUT /datamap/layout {positions: {cardKey: [x, y]}}` returns 204; stored in prefs as `datamap:<wid>`.
  - `DELETE /sources/{name}` returns 409 `{"detail": "Used by orders + targets.", "used_by": [...]}` unless `?force=true`. With force, it removes the source and marks the dependent datasets broken.
- Every mutation persists and calls the briefing's existing data-changed trigger.
- Blocking work runs in threads, as in the other routes.
- `briefing/runner.py`:
  - `pick_tables` puts `combined` tables first (still capped at `MAX_TABLES`) and skips a combined dataset's direct inputs when the dataset is picked.
  - `fingerprint(session)` also hashes each dataset's recipe JSON and snapshot `taken_at`.
  - A partial dataset sets `TableFrame.truncated=True`.
- `agent/prompts.py`:
  - The `combined` source section lists one line per dataset: `<name>: <recipe summary>; snapshot <time>`.
  - It adds a rule, verbatim: `- When a combined dataset already joins the tables a question needs, query it (source "combined") instead of joining in Python.`

- [ ] **Step 1: Write the failing tests**

```python
def test_dataset_routes_end_to_end(client, wid_with_sample_and_workbook):
    r = client.post(f"/api/workspaces/{wid}/datasets/preview", json=RECIPE_ORDERS_SUMMED_JOIN_TARGETS)
    assert r.status_code == 200 and r.json()["match"]["right_matched"] >= 46
    d = client.post(f"/api/workspaces/{wid}/datasets", json=RECIPE_ORDERS_SUMMED_JOIN_TARGETS).json()
    names = {t["name"] for s in client.get(f"/api/workspaces/{wid}/schema").json()["sources"] if s["name"] == "combined" for t in s["tables"]}
    assert "orders_targets" in names
    assert client.post(f"/api/workspaces/{wid}/datasets", json=BAD_RECIPE).status_code == 422
def test_remove_used_source_requires_force_and_breaks_dataset(client, wid_with_dataset):
    r = client.delete(f"/api/workspaces/{wid}/sources/retail_sqlite"); assert r.status_code == 409 and r.json()["used_by"]
    assert client.delete(f"/api/workspaces/{wid}/sources/retail_sqlite?force=true").status_code == 204
    [d] = client.get(f"/api/workspaces/{wid}/datasets").json()["datasets"]; assert d["status"] == "broken" and "Missing input" in d["problem"]
def test_restart_restores_dataset(settings, ...): ...          # fresh app → dataset listed, view queryable, snapshot age kept
def test_duplicate_copies_datasets(client, wid_with_dataset): ...
def test_datamap_shape(client, wid_with_dataset): ...          # cards include combined card + links from both inputs
def test_internal_sql_reaches_combined(live_app_with_dataset): ...   # kernel sql(source="combined") works
def test_briefing_prioritizes_combined_and_fingerprint_changes_on_refresh(...): ...
def test_prompt_lists_combined_recipe_and_rule(...): ...
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/app/test_datasets_routes.py tests/briefing tests/agent/test_prompts.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the routes and the integration**

- [ ] **Step 4: Run the full backend suite**

Run: `uv run pytest -q && uv run ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A backend && git commit -m "feat(combine): dataset routes, data map API and briefing/agent integration"
```

# Part 2 — Frontend

Run frontend commands from `frontend/`: `npx vitest run`, `npm run lint`, `npm run build`, `npm run size`. Load the `frontend-design` skill for visual work. Use explicit ~15 s timeouts on Radix- and dnd-heavy tests.

### Task 7: API types, recipe builder and preview hook

**Files:**
- Modify: `frontend/src/api/types.ts`, `frontend/src/api/client.ts`
- Create: `frontend/src/views/combine/recipe.ts`, `recipe.test.ts`, `usePreview.ts`, `usePreview.test.tsx`

**Interfaces:**
- Consumes: the Task 6 routes.
- Produces:
  - Types mirror the backend exactly: `Ref`, `Condition`, `GroupKey`, `Measure`, `Summarize`, `RecipeInput`, `Recipe`, `DatasetOut`, `SnapshotInfo`, `MatchStats`, `PreviewOut`, `Suggestion`, `SummarizeHint`, `DataMap`, `MapCard`, `MapLink`.
  - `api` gains `listDatasets(wid)`, `createDataset(wid, recipe)`, `updateDataset(wid, id, recipe)`, `deleteDataset(wid, id)`, `previewDataset(wid, recipe)`, `suggestKeys(wid, left, right)`, `refreshDataset(wid, id)`, `refreshSnapshots(wid)`, `getDataMap(wid)`, `saveDataMapLayout(wid, positions)`, and `removeSource(wid, name, {force?})`. On a 409, `removeSource` throws `ApiError` with `usedBy`.
  - `recipeReducer(state: RecipeDraft, action) -> RecipeDraft`, where `RecipeDraft = { id?: string; recipe: Recipe; dirty: boolean }`.
    - Actions: `setKind`, `setInput(i, ref)`, `addInput`, `removeInput(i)`, `setKeys(pairs)`, `addKey`, `removeKey(i)`, `setKeep`, `setNormalize`, `setFilter(i, conditions)`, `setSummarize(i, summarize | null)`, `setName`, `applySuggestion(suggestion, hint?)`, `load(dataset)`.
    - `applySuggestion` sets the keys and, with a hint, the summarize of the hinted side, and remaps the key to `<column>_<bucket>`.
    - `setKind("stack")` clears keys.
  - `defaultName(recipe, tableNames) -> string`: `"orders + targets"` for a join, `"orders, targets and 2 more"` for a stack.
  - `usePreview(wid, recipe, {enabled}) -> {data?: PreviewOut, errors?: string[], loading: boolean}` uses react-query with key `["combine-preview", wid, hash(recipe)]`. It is debounced 400 ms on `filter`/`summarize` changes and is immediate on keys, keep or name; 422 messages come back as `errors`.

- [ ] **Step 1: Write the failing tests**

```ts
test("applySuggestion with a summarize hint remaps the left key", () => {
  const s = recipeReducer(draft(join("db.orders", "files.targets")), { type: "applySuggestion",
    suggestion: { left: "order_date", right: "month", left_bucket: "month", score: .9, overlap: .96, reason: "" },
    hint: { side: "left", by: [{ column: "order_date", bucket: "month" }, { column: "region" }], measures: [{ column: "revenue", agg: "sum" }], reason: "" } });
  expect(s.recipe.keys).toEqual([{ left: "order_date_month", right: "month" }]);
  expect(s.recipe.inputs[0].summarize?.measures).toEqual([{ column: "revenue", agg: "sum" }]);
});
test("stack clears keys; defaultName", () => { ... expect(defaultName(r, ["orders", "targets"])).toBe("orders + targets"); });
test("preview debounces filter edits but not keep", async () => { /* fake timers; 1 call after 3 quick filter edits; immediate call on keep */ });
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/combine`
Expected: FAIL

- [ ] **Step 3: Implement the types, client calls, reducer and hook**

- [ ] **Step 4: Run the tests**

Run: `npx vitest run src/views/combine`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): combine recipe builder, API client and preview hook"
```

### Task 8: Guided Combine sheet

**Files:**
- Create: `frontend/src/views/combine/{CombineSheet,FilterChips,MatchRow,KeepControl,SummarizeRow,MatchStats,PreviewTable}.tsx`, `CombineSheet.test.tsx`
- Modify: `frontend/src/shell/useDataActions.tsx` (a `combine(prefill?)` opener), `frontend/src/shell/DataSection.tsx` (the + menu gets "Combine…")

**Interfaces:**
- Consumes: Task 7; `Sheet`, `Menu`, `Button`, `Pill` (`ui/`); `DataTable` (virtualized); sonner `toast`.
- Produces:
  - `CombineSheet({ wid, open, onOpenChange, prefill?: Partial<Recipe> | { datasetId: string } })`, with sections top to bottom:
    - Join | Stack control;
    - table pickers (all sources and `combined` datasets, grouped, with source chips);
    - "Only rows where…" `FilterChips` per input. The value control suits the type: two dates for `between` on dates, a number field, or text with suggestions from distinct values via `getOverview` columns;
    - "Match on" `MatchRow` (pairs, Change, add pair; pre-filled from `suggestKeys` on table pick);
    - `KeepControl` (segmented: "Only matches", "All <left>", "Everything");
    - an "Ignore case and spaces" switch;
    - `SummarizeRow` (shown when a hint exists or summarize is set, e.g. "orders summed per month and region", with Change);
    - `MatchStats` (text plus a meter: "✓ 46 of 48 targets match"; warnings in orange);
    - `PreviewTable` (50 rows);
    - Name;
    - Save ("Save as "<name>""), disabled while there are errors or the explosion guard warning.
  - Saving creates or updates, invalidates `["schema", wid]`, `["datasets", wid]`, `["datamap", wid]` and the briefing, then shows the toast `Combined <name>` with an Open action that opens the inspector on `combined.<slug>`.
  - Errors show inline in sentence case.

- [ ] **Step 1: Write the failing tests**

```tsx
test("picking two tables pre-fills the suggested match and shows stats", async () => { /* mocked suggest + preview; expect "Match on" shows order_date_month = month; stats text */ });
test("filters edit the recipe and re-preview", async () => { /* add region = West chip → preview called with filter */ });
test("Save is disabled by the explosion warning", async () => { /* preview returns estimated_rows 3_000_000 + warning → button disabled, warning visible */ });
test("editing an existing dataset keeps its id", async () => { /* prefill {datasetId} → save calls updateDataset(wid, id, …) */ });
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/combine/CombineSheet.test.tsx`
Expected: FAIL

- [ ] **Step 3: Implement the sheet and its parts**

The parts must be reusable by the Task 9 popover: `FilterChips`, `MatchRow`, `KeepControl`, `SummarizeRow`, `MatchStats`.

- [ ] **Step 4: Run the tests and build**

Run: `npx vitest run && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): guided Combine sheet with filters, matching and live preview"
```

### Task 9: Data map tab

**Files:**
- Create: `frontend/src/views/data/{DataMapView,SourceCard,Links,LinkPopover,PreviewStrip}.tsx`, `layout.ts`, `layout.test.ts`, `DataMapView.test.tsx`
- Modify: `frontend/src/shell/views.ts` (add `data`), `frontend/src/shell/Toolbar.tsx`/`AppShell.tsx` (Data tab, ⌘4), `frontend/src/state/workspaces.ts` (`View` gains `"data"`)

**Interfaces:**
- Consumes: Tasks 7–8 parts; `getDataMap`, `saveDataMapLayout`; `@dnd-kit/core`; the inspector `inspect` action.
- Produces:
  - `autoLayout(cards: MapCard[], links: MapLink[]) -> Record<string, {x, y}>`:
    - sources are placed left to right in columns by source;
    - combined cards go in a final column, ordered by first input;
    - there are no overlaps; the card width is 220;
    - saved positions override.
  - `cardKey(card) -> string` = `${source}.${table}`.
  - `DataMapView({ wid })`:
    - a scrollable canvas with the glow background;
    - `SourceCard` for each card: source chip (Excel, CSV, Postgres…), name, rows, the first 12 columns plus "N more", key-like columns emphasized, and the snapshot badge "Snapshot <time> · Refresh" on database cards with a snapshot;
    - combined cards get the purple chip with Partial and Broken badges;
    - `Links` draws SVG curves between the joined columns (stack links go card to card);
    - dragging a card moves it, and the layout is saved debounced 500 ms;
    - dragging a column handle (a `useDraggable` per column) onto a column (`useDroppable`) opens `LinkPopover` with a draft join (left = the source card), pre-filled via `suggestKeys` when the drop columns differ;
    - dropping a card on a card offers "Stack these tables";
    - `LinkPopover` reuses `MatchRow`, `KeepControl`, `FilterChips`, `SummarizeRow` and `MatchStats`, with a "Save combined" button and an "Open in sheet" link;
    - `PreviewStrip` is fixed at the bottom while a popover is open and shows `usePreview` rows;
    - clicking a card opens the inspector; clicking a link edits that dataset; the combined card's "…" menu has Edit in sheet, Refresh, Rename and Delete.
  - Keyboard:
    - every card has a "Combine with…" button, visible on focus or hover, that opens `CombineSheet` pre-filled with that table;
    - links render as focusable buttons in reading order (`aria-label="orders + targets: orders.order_date_month to targets.month"`).
  - Empty state, at fewer than 2 tables: "Add another source to combine data" with Upload and Connect (via `useDataActions`).

- [ ] **Step 1: Write the failing tests**

```ts
test("autoLayout places sources in columns and combined last without overlap", () => { ... });
test("saved positions override auto layout", () => { ... });
```

```tsx
test("dropping a column on another opens the popover pre-filled and saves", async () => { /* simulate dnd via keyboard sensor or call onDragEnd handler; expect createDataset(recipe with keys) */ });
test("Combine with… opens the sheet pre-filled (keyboard path)", async () => { ... });
test("links are focusable buttons that open the dataset popover", async () => { ... });
test("⌘4 switches to the Data tab", async () => { ... });
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/views/data`
Expected: FAIL

- [ ] **Step 3: Implement the map**

The Data view chunk must be lazy, and `npm run size` must stay ≤ 350 kB.

- [ ] **Step 4: Run everything**

Run: `npx vitest run && npm run lint && npm run build && npm run size`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): Data map tab with drag-to-connect, popover and live preview"
```

### Task 10: Sidebar, palette, inspector and source-removal integration

**Files:**
- Modify:
  - `frontend/src/shell/DataSection.tsx`: a **Combined** section with rows, Partial and Broken badges, and a context menu plus "…" menu (Refresh, Edit, Rename, Delete).
  - The remove-source flow: on a 409, show the "Used by …" confirm in the existing Sheet and retry with `force`.
  - `frontend/src/palette/commands.ts` and `CommandPalette.tsx`: "Combine…", "Open Data map", "Refresh all snapshots", "Open <dataset>".
  - `frontend/src/inspector/TableInspector.tsx`: for `combined` tables, a header with the recipe summary line and "Snapshot <time> · Refresh"; and "Combine with…" for any table.
- Test: `shell.test.tsx`, `commands.test.ts`, `inspector.test.tsx` (add)

**Interfaces:**
- Consumes: Tasks 7–9.
- Produces: `recipeSummary(dataset: DatasetOut, tableLabel) -> string`, for example "orders summed per month and region, joined to targets on month and region". It lives in `views/combine/recipe.ts` and is also used by the map tooltips.

- [ ] **Step 1: Write the failing tests**

```ts
test("recipeSummary", () => expect(recipeSummary(DS, l)).toBe("orders summed per month and region, joined to targets on month and region"));
```

```tsx
test("sidebar Combined section shows badges and Refresh", async () => { ... });
test("removing a used source asks first and forces on confirm", async () => { /* 409 usedBy → sheet text "Used by orders + targets." → Remove → removeSource(…, {force:true}) */ });
test("palette has Combine…, Open Data map, Refresh all snapshots, Open <dataset>", () => { ... });
test("inspector header shows recipe and snapshot age for combined tables", async () => { ... });
```

- [ ] **Step 2: Run them to see them fail**

Run: `npx vitest run src/shell src/palette src/inspector`
Expected: FAIL

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run everything**

Run: `npx vitest run && npm run lint && npm run build && npm run size`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend && git commit -m "feat(ui): combined datasets in sidebar, palette and inspector"
```

### Task 11: Docs, Docker and browser checks

**Files:**
- Modify: `README.md` (a Combine section plus the spec §9 known limits), `docs/demo-script.md` (a combine step)

- [ ] **Step 1: Update the README and demo script**

- [ ] **Step 2: Run the full suites**

Run: `cd backend && uv run pytest -q && uv run ruff check .` and `cd frontend && npx vitest run && npm run lint && npm run build && npm run size`
Expected: all PASS

- [ ] **Step 3: Docker and browser checks (controller, browser pane)**

1. Rebuild with `docker compose up --build -d`.
2. Connect the demo Postgres (host `postgres`, user `analyst`) and upload `sample_data/out/retail_workbook.xlsx`.
3. On the Data map, drag `orders.order_date` onto `Targets.month`, accept the suggested "summed per month and region", filter to 2025, and save.
4. Build the same dataset through the Combine sheet.
5. Press Refresh and check the snapshot age updates.
6. Run `docker compose restart app` and check the dataset survives.
7. Check the Briefing includes the combined dataset.
8. Remove the Postgres source and check the "Used by" prompt appears and the dataset shows Broken.
9. Check light, dark and 900 px layouts.

Expected: every step behaves as the spec says, with no console errors.

- [ ] **Step 4: Commit**

```bash
git add -A && git commit -m "docs: combined datasets in README and demo script"
```

---

## Self-review notes

- **Spec coverage:**

  | Spec section | Task(s) |
  |---|---|
  | §2.1 combined datasets | 3, 4, 6 |
  | §2.2 both doors | 8, 9 |
  | §2.3 join, stack, summarize | 1, 2, 4 |
  | §2.4 filters | 1, 2, 8 |
  | §2.5 chaining | 1, 4 |
  | §2.6 snapshots with Refresh | 3, 4, 6, 10 |
  | §2.7 honest matching | 4, 5, 8 |
  | §2.8 raw data via inspector | 9, 10 |
  | §6.5 integration | 6, 10 |
  | §6.6 routes | 6 |
  | §6.7 lifecycle and columns | 2, 3 |
  | §7 constraints | Global Constraints |
  | §8 tests | across tasks; browser checks in 11 |
  | §9 limits | 11 |

- **Builder decisions recorded here** (from the spec's "left to the builder"):
  - DuckDB schemas `snap` and `combined`, with a `search_path` cursor for the `combined` source. This keeps snapshots and views out of the `files` schema listing for free.
  - Map positions are stored in prefs as `datamap:<wid>`.
  - The left side of a join is the card dragged from.
