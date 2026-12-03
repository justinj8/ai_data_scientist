import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { DatasetOut, PreviewOut, Recipe, SourceOut, SuggestOut } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";

const api = vi.hoisted(() => ({
  getSchema: vi.fn(),
  listDatasets: vi.fn(),
  suggestKeys: vi.fn(),
  columnTypes: vi.fn(),
  previewDataset: vi.fn(),
  createDataset: vi.fn(),
  updateDataset: vi.fn(),
  getOverview: vi.fn(),
}));
vi.mock("../../api/client", async (orig) => ({ ...(await orig<typeof import("../../api/client")>()), api }));
const toast = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({ toast }));

import { ApiError } from "../../api/client";
import { CombineSheet } from "./CombineSheet";

// Radix sheets and menus chain several async steps; give them headroom on a loaded machine.
const RADIX = { timeout: 15_000 };

const SOURCES: SourceOut[] = [
  {
    name: "shop",
    kind: "database",
    dialect: "postgresql",
    status: "ok",
    tables: [
      {
        name: "orders",
        row_count: 71630,
        columns: [
          { name: "order_date", dtype: "DATE", nullable: false },
          { name: "region", dtype: "VARCHAR", nullable: false },
          { name: "revenue", dtype: "DOUBLE", nullable: false },
        ],
      },
    ],
  },
  {
    name: "files",
    kind: "file",
    status: "ok",
    tables: [
      {
        name: "targets",
        original_name: "targets.xlsx",
        row_count: 48,
        columns: [
          { name: "month", dtype: "VARCHAR", nullable: false },
          { name: "region", dtype: "VARCHAR", nullable: false },
          { name: "target", dtype: "DOUBLE", nullable: false },
        ],
      },
    ],
  },
];

const SUGGEST: SuggestOut = {
  suggestions: [
    { left: "order_date", right: "month", score: 0.9, overlap: 0.96, left_bucket: "month", right_bucket: null, reason: "dates by month" },
  ],
  summarize: { side: "left", by: [{ column: "region" }], measures: [{ column: "revenue", agg: "sum" }], reason: "many rows per key" },
};

const PREVIEW: PreviewOut = {
  columns: ["order_date_month", "region", "revenue", "target"],
  rows: [["2025-01", "West", 1200, 1000]],
  row_count: 48,
  match: { left_matched: 47, left_total: 48, right_matched: 46, right_total: 48, max_fanout: 1 },
  warnings: [],
  estimated_rows: 48,
};

const RECIPE: Recipe = {
  name: "orders + targets",
  kind: "join",
  inputs: [
    {
      ref: { source: "shop", table: "orders" },
      filter: [],
      summarize: { by: [{ column: "region" }, { column: "order_date", bucket: "month" }], measures: [{ column: "revenue", agg: "sum" }] },
    },
    { ref: { source: "files", table: "targets" }, filter: [], summarize: null },
  ],
  keys: [{ left: "order_date_month", right: "month" }],
  keep: "left",
  normalize: false,
};

const DATASET: DatasetOut = {
  id: "d1",
  name: "orders + targets",
  slug: "orders_targets",
  recipe: RECIPE,
  status: "ok",
  rows: 48,
  snapshots: [],
  updated_at: "2026-11-30T10:00:00Z",
};

let store: WorkspaceStore;
let qc: QueryClient;

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  toast.mockReset();
  api.getSchema.mockResolvedValue({ sources: SOURCES });
  // the recipe catalog answers nothing here: columns keep their schema types
  api.columnTypes.mockRejectedValue(new Error("not in this test"));
  api.listDatasets.mockResolvedValue({ datasets: [] });
  api.suggestKeys.mockResolvedValue(SUGGEST);
  api.previewDataset.mockResolvedValue(PREVIEW);
  api.createDataset.mockResolvedValue(DATASET);
  api.updateDataset.mockResolvedValue(DATASET);
  api.getOverview.mockResolvedValue({
    metrics: [],
    warnings: [],
    distributions: [],
    correlation: null,
    columns: [],
    sampled: false,
    preview: { columns: ["order_date", "region", "revenue"], rows: [["2025-01-03", "West", 10], ["2025-01-04", "East", 12]] },
  });
});

function setup(props: Partial<Parameters<typeof CombineSheet>[0]> = {}) {
  store = createWorkspaceStore();
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onOpenChange = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <CombineSheet wid="w1" open onOpenChange={onOpenChange} {...props} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
  return { user, onOpenChange };
}

async function pickTables(user: ReturnType<typeof userEvent.setup>) {
  const first = await screen.findByLabelText("First table", {}, RADIX);
  await waitFor(() => expect(within(first).getByRole("option", { name: /orders/ })).toBeInTheDocument(), RADIX);
  await user.selectOptions(first, within(first).getByRole("option", { name: /orders/ }));
  const second = screen.getByLabelText("Second table");
  await user.selectOptions(second, within(second).getByRole("option", { name: /targets/ }));
}

test("picking two tables pre-fills the suggested match and shows stats", { timeout: 20_000 }, async () => {
  const { user } = setup();
  expect(await screen.findByRole("dialog", { name: "Combine two tables" }, RADIX)).toBeInTheDocument();
  expect(screen.getByText("Pick two tables")).toBeInTheDocument();
  await pickTables(user);

  expect(api.suggestKeys).toHaveBeenCalledWith("w1", { source: "shop", table: "orders" }, { source: "files", table: "targets" });
  const match = await screen.findByRole("group", { name: "Match on" }, RADIX);
  expect(await within(match).findByText("order_date_month = month")).toBeInTheDocument();
  expect(screen.getByText("orders summed per month and region")).toBeInTheDocument();
  expect(await screen.findByText("46 of 48 targets match", {}, RADIX)).toBeInTheDocument();
  expect(screen.getByRole("meter", { name: "Targets matched" })).toHaveAttribute("aria-valuenow", "46");
  // the numbers are announced politely when they change
  const live = screen.getAllByRole("status").find((el) => el.textContent?.includes("46 of 48 targets match"));
  expect(live).toHaveAttribute("aria-live", "polite");

  const sent = api.previewDataset.mock.calls.at(-1)!;
  expect(sent[1]).toMatchObject({ name: "orders + targets", keys: [{ left: "order_date_month", right: "month" }] });
  expect(sent[1].inputs[0].summarize).toEqual(RECIPE.inputs[0].summarize);

  await user.click(screen.getByRole("radio", { name: "Everything" }));
  await waitFor(() => expect(api.previewDataset.mock.calls.at(-1)![1]).toMatchObject({ keep: "all" }), RADIX);
  expect(screen.getByRole("radio", { name: "All orders" })).not.toBeChecked();
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("orders + targets");
  expect(screen.getByRole("button", { name: 'Save as "orders + targets"' })).toBeEnabled();
});

// What the server answers for orders x targets: two pairs, and summarize orders per region + month first.
const SERVER_SUGGEST: SuggestOut = {
  suggestions: [
    { left: "region", right: "region", score: 0.86, overlap: 1, left_bucket: null, right_bucket: null, reason: "same name" },
    { left: "order_date", right: "month", score: 0.78, overlap: 1, left_bucket: "month", right_bucket: null, reason: "dates by month" },
  ],
  summarize: {
    side: "left",
    by: [
      { column: "region", bucket: null },
      { column: "order_date", bucket: "month" },
    ],
    measures: [{ column: "revenue", agg: "sum" }],
    reason: "many rows per key",
  },
};

test("the suggested match keys on every group of the suggested summary", { timeout: 20_000 }, async () => {
  api.suggestKeys.mockResolvedValue(SERVER_SUGGEST);
  const { user } = setup();
  await pickTables(user);
  const match = await screen.findByRole("group", { name: "Match on" }, RADIX);
  expect(await within(match).findByText("region = region")).toBeInTheDocument();
  expect(within(match).getByText("order_date_month = month")).toBeInTheDocument();
  const keys = [
    { left: "region", right: "region" },
    { left: "order_date_month", right: "month" },
  ];
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  const sent = api.previewDataset.mock.calls.at(-1)![1] as Recipe;
  expect(sent.keys).toEqual(keys);
  expect(sent.inputs[0].summarize).toEqual({ by: SERVER_SUGGEST.summarize!.by, measures: SERVER_SUGGEST.summarize!.measures });

  await user.click(screen.getByRole("button", { name: 'Save as "orders + targets"' }));
  await waitFor(() => expect(api.createDataset).toHaveBeenCalled(), RADIX);
  expect((api.createDataset.mock.calls[0][1] as Recipe).keys).toEqual(keys);
});

test("filters edit the recipe and re-preview", { timeout: 20_000 }, async () => {
  const { user } = setup();
  await pickTables(user);
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  const before = api.previewDataset.mock.calls.length;

  await user.click(screen.getByRole("button", { name: "Add condition on orders" }));
  const editor = screen.getByRole("group", { name: "New condition on orders" });
  await user.selectOptions(within(editor).getByLabelText("Column"), "region");
  await user.selectOptions(within(editor).getByLabelText("Condition"), "=");
  await user.type(within(editor).getByLabelText("Value"), "West");
  await user.click(within(editor).getByRole("button", { name: "Add" }));
  expect(api.getOverview).not.toHaveBeenCalled(); // R15: no value suggestions from a database table

  expect(screen.getByText("region is West")).toBeInTheDocument();
  await waitFor(() => expect(api.previewDataset.mock.calls.length).toBeGreaterThan(before), RADIX);
  const sent = api.previewDataset.mock.calls.at(-1)![1] as Recipe;
  expect(sent.inputs[0].filter).toEqual([{ column: "region", op: "=", value: "West" }]);

  await user.click(screen.getByRole("button", { name: "Remove region is West" }));
  expect(screen.queryByText("region is West")).not.toBeInTheDocument();

  // a file table's text values are suggested, sorted, from its first rows
  await user.click(screen.getByRole("button", { name: "Add condition on targets" }));
  const fileEditor = screen.getByRole("group", { name: "New condition on targets" });
  await user.selectOptions(within(fileEditor).getByLabelText("Column"), "region");
  await waitFor(() => expect(api.getOverview).toHaveBeenCalledWith("w1", "files", "targets"), RADIX);
  await waitFor(() => expect([...fileEditor.querySelectorAll("datalist option")].map((o) => o.getAttribute("value"))).toEqual(["East", "West"]), RADIX);

  // Escape in an inline editor closes the editor, not the sheet
  await user.click(within(fileEditor).getByLabelText("Value"));
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("group", { name: "New condition on targets" })).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Combine two tables" })).toBeInTheDocument();
});

test("Save is disabled by the explosion warning", { timeout: 20_000 }, async () => {
  const guard = "This would create about 3,000,000 rows because keys repeat on both sides. Summarize one side first.";
  api.previewDataset.mockResolvedValue({ ...PREVIEW, estimated_rows: 3_000_000, warnings: [guard] });
  const { user } = setup();
  await pickTables(user);
  expect(await screen.findByText(guard, {}, RADIX)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(guard);
  expect(screen.getByRole("button", { name: 'Save as "orders + targets"' })).toBeDisabled();
});

test("an empty key pair pauses the preview until it is removed", { timeout: 20_000 }, async () => {
  const { user } = setup();
  await pickTables(user);
  await screen.findByText("46 of 48 targets match", {}, RADIX);

  const match = screen.getByRole("group", { name: "Match on" });
  await user.click(within(match).getByRole("button", { name: "Change" }));
  await user.click(within(match).getByRole("button", { name: "Add pair" }));
  expect(screen.getByText("Finish the match to update the preview")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Save as/ })).toBeDisabled();

  await user.click(within(match).getByRole("button", { name: "Remove pair 2" }));
  expect(screen.queryByText("Finish the match to update the preview")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Save as/ })).toBeEnabled();
});

test("saving a new dataset invalidates data and offers to open it", { timeout: 20_000 }, async () => {
  const { user, onOpenChange } = setup();
  await pickTables(user);
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  const invalidate = vi.spyOn(qc, "invalidateQueries");

  await user.click(screen.getByRole("button", { name: 'Save as "orders + targets"' }));
  await waitFor(() => expect(api.createDataset).toHaveBeenCalled(), RADIX);
  expect(api.createDataset.mock.calls[0][0]).toBe("w1");
  expect((api.createDataset.mock.calls[0][1] as Recipe).name).toBe("orders + targets");
  await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false), RADIX);

  const keys = invalidate.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey));
  for (const k of [["schema", "w1"], ["datasets", "w1"], ["datamap", "w1"], ["briefing", "w1"]]) {
    expect(keys).toContain(JSON.stringify(k));
  }
  expect(toast).toHaveBeenCalledWith("Combined orders + targets", expect.objectContaining({ action: expect.anything() }));
  const action = toast.mock.calls[0][1].action as { label: string; onClick: () => void };
  expect(action.label).toBe("Open");
  action.onClick();
  expect(store.getState().workspaces.w1?.inspector).toEqual({ source: "combined", table: "orders_targets" });
});

test("editing an existing dataset keeps its id", { timeout: 20_000 }, async () => {
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  const { user } = setup({ prefill: { datasetId: "d1" } });
  const name = await screen.findByRole("textbox", { name: "Name" }, RADIX);
  await waitFor(() => expect(name).toHaveValue("orders + targets"), RADIX);
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  expect(api.suggestKeys).not.toHaveBeenCalled();
  expect(api.previewDataset.mock.calls.at(-1)![2]).toBe("d1");

  await user.clear(name);
  await user.type(name, "Revenue vs target");
  const save = screen.getByRole("button", { name: 'Save as "Revenue vs target"' });
  await waitFor(() => expect(save).toBeEnabled(), RADIX);
  await user.click(save);
  await waitFor(() => expect(api.updateDataset).toHaveBeenCalled(), RADIX);
  expect(api.updateDataset.mock.calls[0][0]).toBe("w1");
  expect(api.updateDataset.mock.calls[0][1]).toBe("d1");
  expect((api.updateDataset.mock.calls[0][2] as Recipe).name).toBe("Revenue vs target");
  expect(api.createDataset).not.toHaveBeenCalled();
});

test("value suggestions that can't be read leave a plain field and no error", { timeout: 20_000 }, async () => {
  api.getOverview.mockRejectedValue(new Error("boom"));
  const { user } = setup();
  await pickTables(user);
  await user.click(await screen.findByRole("button", { name: "Add condition on targets" }, RADIX));
  await waitFor(() => expect(api.getOverview).toHaveBeenCalled(), RADIX);
  const editor = screen.getByRole("group", { name: "New condition on targets" });
  await user.type(within(editor).getByLabelText("Value"), "2025-01");
  expect(screen.queryByText(/boom/)).not.toBeInTheDocument();
  expect(within(editor).getByRole("button", { name: "Add" })).toBeEnabled();
});

test("a late suggestion doesn't overwrite pairs the person picked", { timeout: 20_000 }, async () => {
  let resolve!: (v: SuggestOut) => void;
  api.suggestKeys.mockReturnValue(new Promise<SuggestOut>((r) => (resolve = r)));
  const { user } = setup();
  await pickTables(user);
  const match = await screen.findByRole("group", { name: "Match on" }, RADIX);
  expect(within(match).getByText("Finding a match…")).toBeInTheDocument();
  await user.click(within(match).getByRole("button", { name: "Add pair" }));
  await user.selectOptions(within(match).getByLabelText("orders column, pair 1"), "region");
  await user.selectOptions(within(match).getByLabelText("targets column, pair 1"), "region");
  resolve(SUGGEST);
  await waitFor(() => expect(api.previewDataset).toHaveBeenCalled(), RADIX);
  await new Promise((r) => setTimeout(r, 50));
  expect(within(match).getByText("region = region")).toBeInTheDocument();
  expect((api.previewDataset.mock.calls.at(-1)![1] as Recipe).keys).toEqual([{ left: "region", right: "region" }]);
});

test("Save waits for the preview of what is on screen", { timeout: 20_000 }, async () => {
  const { user } = setup();
  await pickTables(user);
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  const save = screen.getByRole("button", { name: 'Save as "orders + targets"' });
  expect(save).toBeEnabled();
  let resolve!: (v: PreviewOut) => void;
  api.previewDataset.mockReturnValue(new Promise<PreviewOut>((r) => (resolve = r)));
  await user.click(screen.getByRole("radio", { name: "Everything" }));
  await waitFor(() => expect(save).toBeDisabled(), RADIX);
  resolve(PREVIEW);
  await waitFor(() => expect(save).toBeEnabled(), RADIX);
});

test("Stack mode retitles the sheet and drops the match", { timeout: 20_000 }, async () => {
  const { user } = setup();
  await screen.findByRole("dialog", { name: "Combine two tables" }, RADIX);
  await user.click(await screen.findByRole("radio", { name: "Stack" }, RADIX));
  expect(screen.getByRole("dialog", { name: "Stack tables" })).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Match on" })).not.toBeInTheDocument();
});

test("the proposed name steps past a dataset that already has it", { timeout: 20_000 }, async () => {
  // the server compares names by slug, so a differently cased "Orders + Targets" takes the name too
  api.listDatasets.mockResolvedValue({ datasets: [{ ...DATASET, name: "Orders + Targets" }] });
  const { user } = setup();
  await pickTables(user);
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("orders + targets 2"), RADIX);
});

test("a save error about the name clears once the name is edited", { timeout: 20_000 }, async () => {
  const taken = "A combined dataset named orders + targets already exists. Pick another name.";
  api.createDataset.mockRejectedValue(new ApiError(422, taken, { errors: [taken] }));
  const { user } = setup();
  await pickTables(user);
  await screen.findByText("46 of 48 targets match", {}, RADIX);
  await user.click(screen.getByRole("button", { name: 'Save as "orders + targets"' }));
  expect(await screen.findByText(taken, {}, RADIX)).toBeInTheDocument();
  await user.type(screen.getByRole("textbox", { name: "Name" }), " by month");
  expect(screen.queryByText(taken)).not.toBeInTheDocument();
});

test("the preview formats numbers the way the map's strip does", { timeout: 20_000 }, async () => {
  api.previewDataset.mockResolvedValue({ ...PREVIEW, rows: [["2025-01", "West", 64.026, 0.0294981]] });
  const { user } = setup();
  await pickTables(user);
  const table = await screen.findByRole("table", { name: "Combined rows" }, RADIX);
  expect(within(table).getByText("64.03")).toBeInTheDocument();
  expect(within(table).getByText("0.03")).toBeInTheDocument();
  expect(within(table).queryByText("0.0294981")).not.toBeInTheDocument();
});

test("an edit that drops a column others read lists them by Save and saves only when confirmed", { timeout: 20_000 }, async () => {
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  api.previewDataset.mockResolvedValue({ ...PREVIEW, removed_columns: ["revenue"], added_columns: [], breaks: ["big months"] });
  const { user } = setup({ prefill: { datasetId: "d1" } });
  expect(await screen.findByText("Columns changed: revenue removed. Board pins keep their old values.", {}, RADIX)).toBeInTheDocument();
  expect(screen.getByText(/"big months" reads a removed column and will be Broken/)).toBeInTheDocument();
  const save = screen.getByRole("button", { name: "Save anyway" });
  await waitFor(() => expect(save).toBeEnabled(), RADIX);
  await user.click(save);
  await waitFor(() => expect(api.updateDataset).toHaveBeenCalled(), RADIX);
  expect(api.updateDataset.mock.calls[0][3]).toBe(true);
});

test("a save refused for breaking other datasets turns Save into Save anyway", { timeout: 20_000 }, async () => {
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  api.updateDataset.mockRejectedValueOnce(
    new ApiError(409, '"big months" reads revenue, which this edit removes.', { breaks: ["big months"], removedColumns: ["revenue"] }),
  );
  const { user } = setup({ prefill: { datasetId: "d1" } });
  const save = await screen.findByRole("button", { name: 'Save as "orders + targets"' }, RADIX);
  await waitFor(() => expect(save).toBeEnabled(), RADIX);
  await user.click(save);
  expect(await screen.findByRole("button", { name: "Save anyway" }, RADIX)).toBeInTheDocument();
  expect(api.updateDataset.mock.calls[0][3]).toBe(false);
});

test("names are saved without surrounding spaces", { timeout: 20_000 }, async () => {
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  const { user } = setup({ prefill: { datasetId: "d1" } });
  const name = await screen.findByRole("textbox", { name: "Name" }, RADIX);
  await waitFor(() => expect(name).toHaveValue("orders + targets"), RADIX);
  await user.clear(name);
  await user.type(name, "  Revenue vs target ");
  const save = screen.getByRole("button", { name: 'Save as "Revenue vs target"' });
  await waitFor(() => expect(save).toBeEnabled(), RADIX);
  await user.click(save);
  await waitFor(() => expect(api.updateDataset).toHaveBeenCalled(), RADIX);
  expect((api.updateDataset.mock.calls[0][2] as Recipe).name).toBe("Revenue vs target");
});

test("opening the sheet from an unsaved popover edit starts from that draft", { timeout: 20_000 }, async () => {
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  const draft: Recipe = { ...RECIPE, name: "draft name", keep: "all" };
  setup({ prefill: { datasetId: "d1", recipe: draft } });
  const name = await screen.findByRole("textbox", { name: "Name" }, RADIX);
  await waitFor(() => expect(api.previewDataset).toHaveBeenCalled(), RADIX);
  expect(name).toHaveValue("draft name");
  expect((api.previewDataset.mock.calls.at(-1)![1] as Recipe).keep).toBe("all");
});
