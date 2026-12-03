# Combined datasets: Data map and guided Combine

**Date:** 2026-11-30
**Status:** Approved 2026-11-30. It includes row filters.
**Builds on:** `2026-11-23-apple-redesign-and-workspaces-design.md` (v2: workspaces, briefing, Mac-app shell)

## 1. Intent

A workspace can already hold several sources at once: uploaded CSV/Excel files (one table per sheet) and any number of live database connections. What it can't do is **combine** them. Today only the AI agent can, by loading each side in Python, and the result disappears with the answer. Nothing shows how sources relate.

The user wants to:

- connect, for example, an Excel workbook and a live database;
- combine their tables into one dataset;
- **see the raw sources visually**;
- make the combining itself **interactive and visual**.

This is a resume portfolio piece, so the experience should feel as polished and calm as the rest of v2.

## 2. Goals

1. **Combined datasets.** A saved dataset built from two or more tables, from any mix of sources. It appears under Data like any other table and works in Briefing, Ask, Board, the inspector, the palette and notebook exports.
2. **Two ways to combine, the same result.** The user asked for both:
   - **Data map:** a new **Data** tab showing every source and table as a card. Drag a column onto a matching column in another card to link them.
   - **Guided Combine sheet:** pick tables, get suggested matches, see a live preview, save.

   Both create and edit the same saved datasets, so whatever is built in one shows up in the other.
3. **Join and stack.**
   - **Join** matches rows on one or more key columns, with three choices for which rows to keep: "Only matches", "All <left>", "Everything".
   - **Stack** appends same-shaped tables, for example a 2024 sheet and a 2025 sheet.
   - **Summarize first:** when the two sides are at different levels of detail (orders per order vs targets per month and region), the finer side is grouped by the keys before matching, including date buckets such as month.
4. **Row filters** (the user asked for them). Each input can be narrowed before combining, for example "orders where order_date is in 2024" or "region is West".
   - Conditions are joined with AND.
   - Database filters run in the database, so they also shrink the snapshot.
5. **Chaining.** A combined dataset can be an input to another, so three or more sources work.
6. **Snapshot with Refresh** (the user's choice). Database tables used in a combined dataset are copied into the workspace, which is fast, works offline and survives restarts. **Refresh** re-pulls them. Each card and dataset always shows the snapshot's age ("Snapshot 2:14 pm").
7. **Honest matching.** Before saving, the user always sees:
   - how many rows matched on each side;
   - duplicate-key fan-out ("Each target matches about 1,490 orders. Summarize orders first?");
   - type mismatches.

   Suggestions come from column names, compatible types and real value overlap.
8. **See the raw data.** Clicking any card opens the existing table inspector for that table, snapshot or combined dataset. The map's preview strip shows combined rows live.

## 3. Non-goals

- Live federated queries against databases at read time. Combining always works on snapshots.
- Scheduled or automatic refresh. Refresh is manual (plus on create and edit).
- Fuzzy matching beyond simple normalization: trim, plus an optional "Ignore case and spaces" toggle.
- Editing source data, write-back to databases, or exporting combined data back into a database.
- More than 8 inputs in one dataset. Chain datasets instead.

## 4. Anti-goals

- **Silently wrong combined numbers.** A row explosion from many-to-many keys, or mismatched levels of detail, must never pass unseen. Match stats and fan-out warnings are always shown, and saves that would explode past the cap are blocked.
- **Stale numbers without saying so.** Every place a snapshot-based number appears can reach its "Snapshot <time>" label.
- **Regressing v1 and v2 security.** The SQL guard stays on every query. DuckDB keeps `enable_external_access=False`. Generated SQL is built from an AST, never by pasting user text. Credentials stay encrypted. Snapshot pulls go through each source's own guarded `query()`.
- **A "diagram tool" feel.** No grid of handles, no toolbars full of icons. The map must look like the rest of the app: calm cards, thin connecting lines, one popover.

## 5. Approaches considered

| Area | Options | Decision |
|---|---|---|
| Freshness | Live re-query on every use / **snapshot with Refresh** | **Snapshot with Refresh.** User's choice: calm, fast, offline. Cost: numbers can be stale, so the age is always shown |
| Engine | **Snapshots inside the workspace DuckDB; a combined dataset is a saved recipe run as a DuckDB view** / combine in pandas at read time and cache / let DuckDB read databases directly | **DuckDB view over snapshots.** It is queryable by SQL like any table, and the briefing, Ask and inspector work unchanged. The pandas option duplicates logic and isn't SQL-queryable. Direct database reading reopens the security hole v1 closed and only covers some engines |
| Interaction | Data map (drag to connect) / guided Combine sheet | **Both,** at the user's request. They share one recipe, preview and suggestion engine |
| Map rendering | **SVG lines plus `@dnd-kit` (already a dependency)** / a graph library such as React Flow | **SVG plus dnd-kit.** The spec limits dependencies, and a graph library's look fights the calm design |

## 6. Design

### 6.1 Concepts and storage

- **Source table:** any table in any source. Files are uploaded CSVs or sheets in the workspace DuckDB. Database tables come through SQLAlchemy sources.
- **Snapshot:** a copy of one database table, or of a summarized query over it, stored in the workspace DuckDB.
  - It is stored as table `snap."<source>__<table>__<hash>"` (schema `snap`).
  - Its metadata is: source, table, the summary spec if any, `taken_at`, `rows`, `truncated` and `total_rows`.
  - Snapshots are internal. They don't appear as their own entries in the sidebar; they show on the map as a "Snapshot 2:14 pm" badge on the database card.
  - **Summarize-first pushes down:** when a database input is summarized, the GROUP BY runs in the database through a guarded query in that source's dialect. The cap then applies after aggregation. 71,630 orders become 48 rows.
  - Unsummarized database inputs are capped at 200,000 rows. A truncated snapshot marks the dataset **Partial**. The briefing treats partial datasets as sampled: it skips trend and anomaly findings and adds the "Based on the first N rows" note.
- **Combined dataset:** a saved recipe, materialized as a DuckDB view `combined."<slug>"` (schema `combined`) over file tables, snapshots and other datasets' views.
  - Datasets are exposed as their own source named **`combined`**. Agent tools, `sql(source="combined")`, the inspector and exports therefore treat them as ordinary tables.
  - Refreshing a snapshot updates every view that reads it.
- **Recipe** (JSON, validated):
  - `name`
  - `kind`: `join` or `stack`
  - `inputs`: a list of `{ref, filter?, summarize?}`, where:
    - `ref` is `{source, table}` or `{dataset: id}`;
    - `filter` is a list of `{column, op, value?}` joined with AND, with `op` one of `= != > >= < <= between in contains is_empty not_empty`;
    - `summarize` is `{by: [{column, bucket?: day|week|month|quarter|year}], measures: [{column, agg: sum|mean|count|min|max}]}`.
  - Filters apply before summarize.
  - For database inputs, filter and summarize are pushed down into one guarded query in the source's dialect, and both are part of the snapshot hash. For file and dataset inputs they are applied inside the view.
  - Values are bound as literals in the AST, never pasted as text.
  - Validation checks that the column exists and that the value parses for the column's type: numbers, ISO dates, and lists of up to 200 values for `in`.
  - for `join` (exactly two inputs): `keys: [{left, right}]`, `keep: matches|left|all`, `normalize: bool`
  - for `stack` (two to eight inputs): columns are aligned by normalized name, missing columns become null, a `source_table` column records each row's origin, and type conflicts cast to text with a warning
- **Store:**
  - New tables in `adsci.db`:
    - `datasets(id, workspace_id, name, json, created_at, updated_at)`
    - `snapshots(workspace_id, key, json, taken_at)`
    - map card positions in `prefs` keyed by workspace, or in a small `map_layout(workspace_id, json)` table (builder's call)
  - Snapshot data lives in the workspace DuckDB file, so it survives restarts and is copied by Duplicate.
  - Duplicate copies dataset and snapshot rows.
  - Delete removes them.
  - On restore, views are recreated from recipes.
- **Validation:**
  - inputs exist;
  - no cycles between datasets;
  - key columns exist with compatible types (text vs number are compared as text when "normalize" is on, else rejected with a clear message);
  - at most 8 inputs;
  - the dataset name is unique in the workspace.
- **Removing a source that a dataset uses:**
  - The user is warned first: "Used by orders + targets."
  - If they go ahead, the dataset shows as **Broken** ("Missing input: orders") with Edit and Delete. It is never deleted silently.
  - A database that later becomes unavailable keeps its snapshot. Refresh then fails with "Couldn't refresh: <scrubbed error>. Showing the snapshot from 2:14 pm."

### 6.2 Matching and preview

- **Suggestions.** For two tables, the backend ranks key pairs by:
  - normalized name similarity (`customer_id` ~ `CustomerID`);
  - type compatibility;
  - measured value overlap on samples of up to 5,000 distinct values per side;
  - date grain alignment (a `month` text column like `2025-01` pairs with a date column bucketed by month).

  It proposes summarize-first when one side has many rows per key. The top suggestion is pre-filled.
- **Preview** (used by both the map and the sheet):
  - the first 50 rows;
  - the total row count;
  - `{left_matched, left_total, right_matched, right_total, max_fanout}`;
  - warnings: fan-out, partial snapshot, type casts, null keys.

  Preview runs on current snapshots. It takes the needed snapshots first if they don't exist yet, showing a progress state.
- **Explosion guard.** If the estimated result exceeds 2,000,000 rows, Save is disabled with: "This would create about N rows because keys repeat on both sides. Summarize one side first."

### 6.3 Data map (new tab)

- The tabs become **Briefing · Ask · Board · Data**, with ⌘4 for Data. The palette gains "Open Data map".
- **Cards.**
  - Each table is a card, grouped by source, with a small source chip (Excel, CSV, Postgres, …) and its row count.
  - Each card lists columns with types: the first 12, then "N more" to expand.
  - Likely key columns (ids, dates, low-cardinality text) are subtly emphasized.
  - Database cards used by any dataset show "Snapshot 2:14 pm · Refresh".
- **Combined datasets** are purple-chipped cards with lines from their inputs.
- **Layout.**
  - Automatic at first: sources flow left to right, combined datasets on the right.
  - Cards can be dragged to rearrange, and positions are saved per workspace.
  - The canvas scrolls; zoom is optional (builder's call).
- **Linking.**
  - Dragging a column's handle onto a column in another card creates a draft join and opens one popover with:
    - match keys (add another pair, or change one);
    - Keep (a segmented control: "Only matches", "All <left>", "Everything");
    - a summarize-first toggle with its grouping shown ("orders summed per month and region");
    - "Only rows where…" per side: compact condition chips such as "order_date in 2024" and "region is West". Each chip has a column picker, an operator and a value field that suits the type: a date range, a number, or a text value with suggestions from distinct values;
    - match stats;
    - **Save combined.**
  - A **preview strip** at the bottom shows the combined rows live while the popover is open.
- **Stacking.** Dropping a whole card onto another card offers "Stack these tables".
- **Clicking:**
  - a card opens the existing table inspector (raw data);
  - a line opens that dataset's popover to edit;
  - a combined card's "…" menu offers Edit in sheet, Refresh, Rename, Delete.
- **Accessibility.** Everything on the map is also reachable without dragging:
  - each card has a "Combine with…" action that opens the guided sheet pre-filled;
  - lines are focusable buttons, listed in reading order, that open their popover.
- **Empty and one-table states:** "Add another source to combine data" with Upload and Connect.

### 6.4 Guided Combine sheet

- **Opened from:**
  - "Combine…" in the sidebar Data + menu and in the palette;
  - "Combine with…" on a map card and in the inspector;
  - "Edit" on a dataset.
- **One sheet, top to bottom:**
  - choose Join or Stack;
  - pick tables, from any source or existing combined datasets;
  - "Only rows where…" per table, using the same condition chips as the map popover;
  - suggested "Match on" pairs, with Change;
  - Keep;
  - Summarize first (when suggested or wanted);
  - match stats with a small meter;
  - the live preview table;
  - Name (pre-filled, for example "orders + targets");
  - Save.
- **Results:** saving shows a toast, "Combined orders + targets · Open". The new dataset appears under **Combined** in the sidebar and on the map. Editing keeps the dataset id, so Board pins and the Ask history stay valid.

### 6.5 Integration

- **Sidebar:** a **Combined** section under Data lists datasets with row counts plus Partial and Broken badges. The sidebar context menu offers Refresh, Edit, Rename and Delete.
- **Ask:** the agent's schema section lists `combined` datasets with a one-line recipe ("orders summed per month and region, joined to targets on month and region; snapshot 2:14 pm"). The prompt tells the agent to prefer a combined dataset over re-joining in Python when one fits.
- **Briefing:**
  - Combined datasets are always considered. They take priority within the 4-table limit, ahead of their own inputs.
  - The briefing fingerprint includes dataset recipes and snapshot `taken_at`, so Refresh or Edit triggers a new briefing.
  - Findings from combined data name the dataset.
- **Inspector, Board, palette:**
  - The inspector works on datasets and snapshots unchanged, and its header shows the recipe and snapshot age.
  - Board pins of combined data behave like any other.
  - The palette gains "Combine…", "Open Data map", "Refresh all snapshots" and "Open <dataset>".
- **Notebook export:** SQL cells against `combined` work through the existing `sql()` helper. The setup cell notes the snapshot time.

### 6.6 Routes (all under `/api/workspaces/{wid}`)

- `GET /datasets` and `POST /datasets {recipe}`: create; takes snapshots and creates the view.
- `PUT /datasets/{id} {recipe}` and `DELETE /datasets/{id}`.
- `POST /datasets/preview {recipe}`: returns `{columns, rows, row_count, match, warnings}`.
- `POST /datasets/suggest {left, right}`: returns ranked key pairs with overlap and a summarize hint.
- `POST /datasets/{id}/refresh` and `POST /snapshots/refresh`: refresh all snapshots in the workspace.
- `GET /datamap`: returns cards (tables per source with columns, row counts, snapshot info, dataset status) and links.
- `PUT /datamap/layout`.

Every route goes through the existing workspace lookup. Mutations write through to the store and trigger the briefing's data-changed path.

## 7. Constraints

- Keep the stack and every v1 and v2 security behavior (§4).
- No new runtime dependencies. The map uses SVG plus the existing `@dnd-kit`, and motion follows the v2 rules: under 300 ms and off under reduced motion.
- Look: v2 tokens, `.material` popovers and sheets, cards with radius 14, sentence-case verb-first copy. Source chips use calm tints from the token palette, and combined datasets use the purple tint (`#5e5ce6`).
- Initial JS stays within the 350 kB gzipped budget. The Data tab, map and Combine sheet are lazy-loaded.

## 8. Testing

- **Backend unit tests:**
  - recipe validation (cycles, missing inputs, key types, cap on inputs, filter columns, operators and value parsing);
  - filter pushdown produces the right WHERE per dialect, and hostile filter values stay bound literals;
  - SQL built from the AST passes `guard_sql`, and hostile column and table names are quoted safely;
  - summarize-first pushdown produces the right GROUP BY per dialect (SQLite and Postgres in tests, the others through sqlglot transpile tests);
  - snapshot truncation marks the dataset Partial;
  - the explosion guard;
  - stack alignment and type casts;
  - chaining;
  - restart restore recreates views;
  - Duplicate copies datasets and snapshots;
  - removing an input marks the dataset Broken;
  - a refresh failure keeps the old snapshot.
- **Planted truth on the sample:**
  - `orders` (Postgres or SQLite) summed per month and region and joined to the workbook's `Targets` sheet gives 48 rows, with 46 or more targets matched.
  - `orders` joined to `customers` on `customer_id` gives 71,630 rows with every order matched.
  - Stacking `Orders_2025` (workbook) with `orders` filtered to `order_date` in 2024 aligns columns, and its row count equals the 2024 plus 2025 order counts.
  - Filtering `targets` to `region = West` before joining gives 12 rows.
- **Suggestions:** `customer_id`↔`customer_id` and `month`↔`order_date`→month rank first on the sample.
- **Frontend (vitest):**
  - the recipe builder reducer, shared by the map and the sheet;
  - suggestion pre-fill;
  - Keep options;
  - the Save button disabled by the explosion guard;
  - map keyboard path ("Combine with…", focusable lines);
  - sidebar Combined section badges;
  - palette commands.
- **Browser checks:**
  - connect the demo Postgres, upload `retail_workbook.xlsx`, then combine on the map by dragging, and again through the sheet;
  - Refresh;
  - restart Docker and confirm the dataset survives;
  - the Briefing includes the combined dataset;
  - Ask can be pointed at it;
  - light, dark and 900 px layouts.

## 9. Known limits (for the README)

- Combined data is as fresh as its last Refresh.
- Database inputs are capped at 200,000 rows, or rows after summarizing. Larger ones are marked Partial.
- Matching is exact after optional case and space normalization. There is no fuzzy matching.

### 6.7 Snapshot lifecycle and output columns (settled after the builder check)

- **Preview snapshots are short-lived.**
  - A preview pulls each database input once into a temporary DuckDB table. The pull is keyed by a hash of `(source, table, summarize, filter)` and kept in a per-workspace cache of at most 8 entries.
  - Changing keys, Keep or the name never re-pulls. Changing summarize or filter does, debounced by about 400 ms.
  - The cache is dropped when the workspace closes.
  - **Save promotes** the cached temporary tables to persistent `snap__…__<hash>` tables, with no second pull.
  - Persistent snapshots are reference-counted by datasets. One that no dataset uses is deleted after an edit or Delete.
  - Duplicate copies only referenced snapshots.
- **Output columns of a join:**
  - Left-side columns keep their names. The left side is the card dragged from, or the first table picked in the sheet.
  - Right-side columns keep their names unless they clash, in which case they become `<right table>_<column>`.
  - Each key pair becomes one column named after the left key. With "Everything" it is `COALESCE(left, right)`.
  - All names go through the existing `normalize_identifier` and `dedupe`.
- **Output columns of a summarized input:**
  - A bucketed date key is named `<column>_<bucket>`, for example `order_date_month`, and holds ISO text (`2025-01`, `2025-Q1`, `2025-W03`, `2025`, `2025-01-31`). This lets it match text columns like `month`.
  - A `sum` measure keeps the column's name (`revenue`). Other aggregates are `<column>_<agg>` (`revenue_mean`, `revenue_max`), and `count` is `row_count`.
- **Output columns of a stack:** the union of normalized column names plus `source_table`.
- Edits that change output column names show a note: "Columns changed: … Board pins keep their old values."

## 10. Builder's calls (open to correction)

- `combined` is the source name for datasets, and snapshots are hidden from the sidebar.
- Summarize-first is pushed down to the database. The 200,000-row cap applies after aggregation.
- The explosion guard is at 2,000,000 estimated rows, and there are at most 8 inputs per dataset.
- Combined datasets take priority in the briefing's 4-table selection.
- Data is the fourth tab and uses ⌘4.

## 11. Left to the builder

- Map auto-layout algorithm, zoom, line curvature and drag-handle styling.
- Exact suggestion scoring weights.
- Source chip tints within the token palette.
- Where map positions are stored.
