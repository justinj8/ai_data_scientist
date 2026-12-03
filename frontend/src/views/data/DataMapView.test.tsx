import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import type { Announcements } from "@dnd-kit/core";
import type { DataMap, DatasetOut, MapCard, PreviewOut, Recipe, SourceOut, SuggestOut } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";

const api = vi.hoisted(() => ({
  getDataMap: vi.fn(),
  saveDataMapLayout: vi.fn(),
  getSchema: vi.fn(),
  listDatasets: vi.fn(),
  suggestKeys: vi.fn(),
  columnTypes: vi.fn(),
  previewDataset: vi.fn(),
  createDataset: vi.fn(),
  updateDataset: vi.fn(),
  deleteDataset: vi.fn(),
  refreshDataset: vi.fn(),
  getOverview: vi.fn(),
}));
vi.mock("../../api/client", async (orig) => ({ ...(await orig<typeof import("../../api/client")>()), api }));
vi.mock("sonner", () => ({ toast: vi.fn() }));

// jsdom has no layout, so drags are driven through the DndContext's own onDragEnd (what dnd-kit calls on a drop).
type DropEnd = (e: unknown) => void;
const dnd = vi.hoisted(() => ({ onDragEnd: null as DropEnd | null, accessibility: null as unknown }));
vi.mock("@dnd-kit/core", async (orig) => {
  const real = await orig<typeof import("@dnd-kit/core")>();
  return {
    ...real,
    DndContext: (props: Parameters<typeof real.DndContext>[0]) => {
      dnd.onDragEnd = (props.onDragEnd as DropEnd | undefined) ?? null;
      dnd.accessibility = props.accessibility ?? null;
      return <real.DndContext {...props} />;
    },
  };
});

import { toast } from "sonner";
import DataMapView from "./DataMapView";

// dnd-kit, Radix and the lazy Combine sheet chain several async steps; give them headroom on a loaded machine.
const SLOW = { timeout: 15_000 };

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
          { name: "order_id", dtype: "INTEGER", nullable: false },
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
        original_name: "retail_workbook.xlsx",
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

const ORDERS: MapCard = {
  source: "shop",
  kind: "database",
  dialect: "postgres",
  table: "orders",
  name: "orders",
  rows: 71630,
  columns: [
    { name: "order_id", type: "number", key_like: true },
    { name: "order_date", type: "date", key_like: true },
    { name: "region", type: "text", key_like: true },
    { name: "revenue", type: "number", key_like: false },
  ],
  status: "ok",
};
const TARGETS: MapCard = {
  source: "files",
  kind: "file",
  dialect: "duckdb",
  table: "targets",
  name: "targets",
  rows: 48,
  columns: [
    { name: "month", type: "text", key_like: true },
    { name: "region", type: "text", key_like: true },
    { name: "target", type: "number", key_like: false },
  ],
  status: "ok",
};

const RECIPE: Recipe = {
  name: "orders + targets",
  kind: "join",
  inputs: [
    {
      ref: { source: "shop", table: "orders" },
      filter: [],
      summarize: { by: [{ column: "order_date", bucket: "month" }, { column: "region" }], measures: [{ column: "revenue", agg: "sum" }] },
    },
    { ref: { source: "files", table: "targets" }, filter: [], summarize: null },
  ],
  keys: [
    { left: "order_date_month", right: "month" },
    { left: "region", right: "region" },
  ],
  keep: "left",
  normalize: false,
};

const SNAP = { key: "k1", source: "shop", table: "orders", taken_at: "2026-11-30T14:14:00Z", rows: 48, truncated: false, total_rows: 48 };

const DATASET: DatasetOut = {
  id: "D1",
  name: "orders + targets",
  slug: "orders_targets",
  recipe: RECIPE,
  status: "ok",
  rows: 48,
  snapshots: [SNAP],
  updated_at: "2026-11-30T14:14:00Z",
};

const COMBINED: MapCard = {
  source: "combined",
  kind: "combined",
  dialect: "duckdb",
  table: "orders_targets",
  name: "orders + targets",
  rows: 48,
  columns: [
    { name: "order_date_month", type: "text", key_like: true },
    { name: "region", type: "text", key_like: true },
    { name: "revenue", type: "number", key_like: false },
    { name: "target", type: "number", key_like: false },
  ],
  snapshot: SNAP,
  dataset_id: "D1",
  status: "ok",
};

const PLAIN_MAP: DataMap = { cards: [ORDERS, TARGETS], links: [], layout: { positions: {} } };
const LINKED_MAP: DataMap = {
  cards: [{ ...ORDERS, snapshot: SNAP }, TARGETS, COMBINED],
  links: [
    { dataset_id: "D1", kind: "input", from: { source: "shop", table: "orders" }, to: { source: "combined", table: "orders_targets" } },
    { dataset_id: "D1", kind: "input", from: { source: "files", table: "targets" }, to: { source: "combined", table: "orders_targets" } },
    {
      dataset_id: "D1",
      kind: "key",
      from: { source: "shop", table: "orders", column: "order_date", key: "order_date_month" },
      to: { source: "files", table: "targets", column: "month", key: "month" },
    },
    {
      dataset_id: "D1",
      kind: "key",
      from: { source: "shop", table: "orders", column: "region", key: "region" },
      to: { source: "files", table: "targets", column: "region", key: "region" },
    },
  ],
  layout: { positions: {} },
};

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

let user: ReturnType<typeof userEvent.setup>;
let store: WorkspaceStore;

beforeAll(() => {
  Element.prototype.scrollIntoView ??= () => {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
});

beforeEach(() => {
  user = userEvent.setup();
  dnd.onDragEnd = null;
  api.getSchema.mockResolvedValue({ sources: SOURCES });
  // the recipe catalog answers nothing here: columns keep their schema types
  api.columnTypes.mockRejectedValue(new Error("not in this test"));
  api.listDatasets.mockResolvedValue({ datasets: [] });
  api.getDataMap.mockResolvedValue(PLAIN_MAP);
  api.saveDataMapLayout.mockResolvedValue(undefined);
  api.suggestKeys.mockResolvedValue(SUGGEST);
  api.previewDataset.mockResolvedValue(PREVIEW);
  api.createDataset.mockImplementation(async (_w: string, recipe: Recipe) => ({ ...DATASET, recipe, name: recipe.name }));
  api.updateDataset.mockImplementation(async (_w: string, _id: string, recipe: Recipe) => ({ ...DATASET, recipe, name: recipe.name }));
  api.getOverview.mockResolvedValue({ columns: [], rows: [] });
});

afterEach(() => {
  vi.clearAllMocks();
});

function renderMap() {
  store = createWorkspaceStore();
  store.setActive("W1");
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <DataMapView wid="W1" openSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

const columnDrag = (key: string, column: string) => ({ id: `col:${key}:${column}`, data: { current: { type: "column", key, column } } });
const columnDrop = (key: string, column: string) => ({ id: `drop:${key}:${column}`, data: { current: { type: "column", key, column } } });

async function drop(active: unknown, over: unknown, delta = { x: 0, y: 0 }) {
  await waitFor(() => expect(dnd.onDragEnd).not.toBeNull());
  act(() => dnd.onDragEnd!({ active, over, delta, collisions: [], activatorEvent: null }));
}

test("shows every table as a card with its source chip, rows and columns", SLOW, async () => {
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  expect(within(orders).getByText("Postgres")).toBeInTheDocument();
  expect(within(orders).getByText("71,630")).toBeInTheDocument();
  expect(within(orders).getByText("order_date")).toBeInTheDocument();
  const targets = screen.getByRole("group", { name: "targets" });
  expect(within(targets).getByText("Excel")).toBeInTheDocument();
});

test("dropping a column on another opens the popover pre-filled and saves", SLOW, async () => {
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(columnDrag("shop.orders", "order_date"), columnDrop("files.targets", "month"));

  const pop = await screen.findByRole("dialog", { name: "Combine orders and targets" });
  // the drop's columns differ, so the suggestion fills in the month bucket and the summary
  await waitFor(() => expect(api.suggestKeys).toHaveBeenCalledWith("W1", { source: "shop", table: "orders" }, { source: "files", table: "targets" }));
  expect(await within(pop).findByText("order_date_month = month")).toBeInTheDocument();
  // the live preview strip and the match stats
  expect(await screen.findByText("orders + targets · 48 rows · preview")).toBeInTheDocument();
  expect(await within(pop).findByText("46 of 48 targets match")).toBeInTheDocument();

  const save = within(pop).getByRole("button", { name: "Save combined" });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  await waitFor(() => expect(api.createDataset).toHaveBeenCalled());
  const recipe = api.createDataset.mock.calls[0][1] as Recipe;
  expect(recipe.kind).toBe("join");
  expect(recipe.name).toBe("orders + targets");
  expect(recipe.inputs.map((i) => i.ref)).toEqual([
    { source: "shop", table: "orders" },
    { source: "files", table: "targets" },
  ]);
  expect(recipe.keys).toEqual([{ left: "order_date_month", right: "month" }]);
  expect(recipe.inputs[0].summarize).toEqual({
    by: [{ column: "region" }, { column: "order_date", bucket: "month" }],
    measures: [{ column: "revenue", agg: "sum" }],
  });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Combine orders and targets" })).not.toBeInTheDocument());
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

test("a dropped pair keeps every key the suggested summary groups by", SLOW, async () => {
  api.suggestKeys.mockResolvedValue(SERVER_SUGGEST);
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(columnDrag("shop.orders", "order_date"), columnDrop("files.targets", "month"));
  const pop = await screen.findByRole("dialog", { name: "Combine orders and targets" });
  expect(await within(pop).findByText("order_date_month = month")).toBeInTheDocument();
  expect(within(pop).getByText("region = region")).toBeInTheDocument();
  const keys = [
    { left: "order_date_month", right: "month" },
    { left: "region", right: "region" },
  ];
  await waitFor(() => expect(api.previewDataset).toHaveBeenCalled());
  expect((api.previewDataset.mock.calls.at(-1)![1] as Recipe).keys).toEqual(keys);

  const save = within(pop).getByRole("button", { name: "Save combined" });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  await waitFor(() => expect(api.createDataset).toHaveBeenCalled());
  const recipe = api.createDataset.mock.calls[0][1] as Recipe;
  expect(recipe.keys).toEqual(keys);
  expect(recipe.inputs[0].summarize).toEqual({ by: SERVER_SUGGEST.summarize!.by, measures: SERVER_SUGGEST.summarize!.measures });
});

test("the popover's warnings sit by Save, outside the scrolling body", SLOW, async () => {
  const fanout = "Keys repeat on both sides: each targets row matches up to 6 orders rows.";
  api.previewDataset.mockResolvedValue({ ...PREVIEW, warnings: [fanout] });
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(columnDrag("shop.orders", "region"), columnDrop("files.targets", "region"));
  const pop = await screen.findByRole("dialog", { name: "Combine orders and targets" });
  const warning = await within(pop).findByText(fanout);
  const footer = within(pop).getByRole("button", { name: "Save combined" }).closest("[data-footer]");
  expect(footer).not.toBeNull();
  expect(footer).toContainElement(warning);
});

test("a drop on a same-named column still asks for the summary and keeps the dropped pair first", SLOW, async () => {
  api.suggestKeys.mockResolvedValue(SERVER_SUGGEST);
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(columnDrag("shop.orders", "region"), columnDrop("files.targets", "region"));
  const pop = await screen.findByRole("dialog", { name: "Combine orders and targets" });
  await waitFor(() => expect(api.suggestKeys).toHaveBeenCalled());
  expect(await within(pop).findByText("order_date_month = month")).toBeInTheDocument();
  await waitFor(() =>
    expect((api.previewDataset.mock.calls.at(-1)![1] as Recipe).keys).toEqual([
      { left: "region", right: "region" },
      { left: "order_date_month", right: "month" },
    ]),
  );
  expect((api.previewDataset.mock.calls.at(-1)![1] as Recipe).inputs[0].summarize?.measures).toEqual([{ column: "revenue", agg: "sum" }]);
});

test("the preview strip pauses while the match is incomplete", SLOW, async () => {
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(columnDrag("shop.orders", "region"), columnDrop("files.targets", "region"));
  const pop = await screen.findByRole("dialog", { name: "Combine orders and targets" });
  await user.click(await within(pop).findByRole("button", { name: "Change" }));
  await user.click(within(pop).getByRole("button", { name: "Remove pair 1" }));
  expect(await screen.findByText("Add a match to see the combined rows")).toBeInTheDocument();
  expect(within(pop).getByRole("button", { name: "Save combined" })).toBeDisabled();
});

test("dropping a card on another card offers to stack them", SLOW, async () => {
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await drop(
    { id: "card:shop.orders", data: { current: { type: "card", key: "shop.orders" } } },
    { id: "cardDrop:files.targets", data: { current: { type: "card", key: "files.targets" } } },
  );
  const pop = await screen.findByRole("dialog", { name: "Stack these tables" });
  const save = within(pop).getByRole("button", { name: "Save combined" });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  await waitFor(() => expect(api.createDataset).toHaveBeenCalled());
  const recipe = api.createDataset.mock.calls[0][1] as Recipe;
  expect(recipe.kind).toBe("stack");
  expect(recipe.keys).toEqual([]);
  expect(recipe.inputs.map((i) => i.ref)).toEqual([
    { source: "shop", table: "orders" },
    { source: "files", table: "targets" },
  ]);
});

test("dragging a card moves it and saves the layout after a pause", SLOW, async () => {
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  const before = { left: orders.style.left, top: orders.style.top };
  await drop({ id: "card:shop.orders", data: { current: { type: "card", key: "shop.orders" } } }, null, { x: 120, y: 40 });
  expect(orders.style.left).toBe(`${parseFloat(before.left) + 120}px`);
  expect(orders.style.top).toBe(`${parseFloat(before.top) + 40}px`);
  expect(api.saveDataMapLayout).not.toHaveBeenCalled();
  await waitFor(() => expect(api.saveDataMapLayout).toHaveBeenCalledTimes(1), { timeout: 2000 });
  const positions = api.saveDataMapLayout.mock.calls[0][1] as Record<string, [number, number]>;
  expect(positions["shop.orders"]).toEqual([parseFloat(before.left) + 120, parseFloat(before.top) + 40]);
});

test("Combine with… opens the sheet pre-filled (keyboard path)", SLOW, async () => {
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  const combine = within(orders).getByRole("button", { name: "Combine orders with…" });
  combine.focus();
  await user.keyboard("{Enter}");
  const sheet = await screen.findByRole("dialog", { name: "Combine two tables" }, SLOW);
  await waitFor(() => expect(within(sheet).getByRole("combobox", { name: "First table" })).toHaveValue("table:shop/orders"), SLOW);
});

test("links are focusable buttons that open the dataset popover", SLOW, async () => {
  api.getDataMap.mockResolvedValue(LINKED_MAP);
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  renderMap();
  const link = await screen.findByRole("button", { name: "orders + targets: orders.order_date_month to targets.month" });
  // both key lines are buttons, in reading order
  const links = screen.getAllByRole("button", { name: /^orders \+ targets: / });
  expect(links.map((l) => l.getAttribute("aria-label"))).toEqual([
    "orders + targets: orders.order_date_month to targets.month",
    "orders + targets: orders.region to targets.region",
  ]);
  link.focus();
  await user.keyboard("{Enter}");
  const pop = await screen.findByRole("dialog", { name: "Edit orders + targets" });
  expect(await within(pop).findByText(/order_date_month = month/)).toBeInTheDocument();
  // editing passes the dataset id, so its own name doesn't count as taken
  await waitFor(() => expect(api.previewDataset).toHaveBeenCalledWith("W1", expect.objectContaining({ name: "orders + targets" }), "D1"));
  const save = within(pop).getByRole("button", { name: "Save combined" });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  await waitFor(() => expect(api.updateDataset).toHaveBeenCalledWith("W1", "D1", expect.objectContaining({ keys: RECIPE.keys }), false));
  expect(api.suggestKeys).not.toHaveBeenCalled();
});

test("a broken join whose input card is gone draws no dangling key lines or buttons", SLOW, async () => {
  // orders' source was removed: the map has no orders card and (as the server sends it) only targets' input line
  const broken: MapCard = { ...COMBINED, columns: [], rows: null, status: "broken", problem: "Missing input: orders" };
  api.getDataMap.mockResolvedValue({
    cards: [TARGETS, broken],
    links: [LINKED_MAP.links[1]],
    layout: { positions: {} },
  } satisfies DataMap);
  api.listDatasets.mockResolvedValue({ datasets: [{ ...DATASET, status: "broken", rows: null, problem: "Missing input: orders" }] });
  const { container } = renderMap();
  await screen.findByRole("group", { name: "orders + targets" });
  await waitFor(() => expect(api.listDatasets).toHaveBeenCalled());
  // the badge gets its own line, so the name keeps the card's width; the name's tooltip gives it in full
  const card = screen.getByRole("group", { name: "orders + targets" });
  expect(within(card).getByText("Broken")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Open orders + targets" }).parentElement).not.toContainElement(within(card).getByText("Broken"));
  // a join is edited from its key lines; with one side gone there is nothing to anchor a line button to
  await waitFor(() => expect(screen.queryByRole("button", { name: /^orders \+ targets: / })).not.toBeInTheDocument());
  expect(container.querySelectorAll("[data-link]")).toHaveLength(0);
  // the input line between the two cards that still exist stays, dashed; no key curve is drawn
  const paths = [...container.querySelectorAll("svg path[stroke]")].filter((p) => p.getAttribute("stroke") !== "transparent");
  expect(paths).toHaveLength(1);
  expect(paths[0]).toHaveAttribute("stroke-dasharray", "4 4");
});

test("key lines to a card that is no longer on the map are not drawn", SLOW, async () => {
  api.getDataMap.mockResolvedValue({ cards: [TARGETS, COMBINED], links: LINKED_MAP.links, layout: { positions: {} } } satisfies DataMap);
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  const { container } = renderMap();
  await screen.findByRole("group", { name: "orders + targets" });
  await waitFor(() => expect(api.listDatasets).toHaveBeenCalled());
  expect(container.querySelectorAll("[data-link]")).toHaveLength(0);
  const paths = [...container.querySelectorAll("svg path[stroke]")].filter((p) => p.getAttribute("stroke") !== "transparent");
  expect(paths).toHaveLength(1);
});

test("database cards show their snapshot, combined cards their menu", SLOW, async () => {
  api.getDataMap.mockResolvedValue(LINKED_MAP);
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  api.refreshDataset.mockResolvedValue({ datasets: [DATASET] });
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  expect(within(orders).getByText(/^Snapshot ([A-Z][a-z]{2} \d{1,2}, )?\d{1,2}:\d{2} (am|pm)$/)).toBeInTheDocument();
  await user.click(within(orders).getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(api.refreshDataset).toHaveBeenCalledWith("W1", "D1"));
  expect(toast).not.toHaveBeenCalled();

  const combined = screen.getByRole("group", { name: "orders + targets" });
  expect(within(combined).getByText("Combined")).toBeInTheDocument();
  // its name's tooltip gives the whole name, then what it does
  expect(within(combined).getByRole("button", { name: "Open orders + targets" })).toHaveAttribute(
    "title",
    "orders + targets\norders summed per month and region, joined to targets on month and region",
  );
  await user.click(within(combined).getByRole("button", { name: "Options for orders + targets" }));
  for (const item of ["Edit in sheet", "Refresh", "Rename", "Delete"]) {
    expect(await screen.findByRole("menuitem", { name: item })).toBeInTheDocument();
  }
});

test("deleting a combined dataset asks first, naming the datasets it leaves Broken", SLOW, async () => {
  api.getDataMap.mockResolvedValue(LINKED_MAP);
  const reader: DatasetOut = {
    ...DATASET,
    id: "D9",
    name: "big months",
    slug: "big_months",
    recipe: { ...RECIPE, name: "big months", kind: "stack", keys: [], inputs: [{ ref: { dataset: "D1" }, filter: [], summarize: null }, RECIPE.inputs[1]] },
  };
  api.listDatasets.mockResolvedValue({ datasets: [DATASET, reader] });
  api.deleteDataset.mockResolvedValue(undefined);
  renderMap();
  const combined = await screen.findByRole("group", { name: "orders + targets" });
  await user.click(within(combined).getByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  const confirm = await screen.findByRole("dialog", { name: "Delete orders + targets?" });
  expect(within(confirm).getByText(/"big months" reads it and will show as Broken\./)).toBeInTheDocument();
  expect(api.deleteDataset).not.toHaveBeenCalled();
  await user.click(within(confirm).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(api.deleteDataset).toHaveBeenCalledWith("W1", "D1"));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Delete orders + targets?" })).not.toBeInTheDocument());
});

test("renaming a combined dataset keeps its recipe, and an open inspector follows it", SLOW, async () => {
  api.getDataMap.mockResolvedValue(LINKED_MAP);
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  api.updateDataset.mockResolvedValue({ ...DATASET, name: "monthly targets", slug: "monthly_targets" });
  renderMap();
  act(() => store.dispatch("W1", { type: "inspect", target: { source: "combined", table: "orders_targets" } }));
  const combined = await screen.findByRole("group", { name: "orders + targets" });
  await waitFor(() => expect(api.listDatasets).toHaveBeenCalled());
  await user.click(within(combined).getByRole("button", { name: "Options for orders + targets" }));
  const rename = await screen.findByRole("menuitem", { name: "Rename" });
  await waitFor(() => expect(rename).not.toHaveAttribute("data-disabled"));
  await user.click(rename);
  const field = await within(combined).findByRole("textbox", { name: "Dataset name" });
  await waitFor(() => expect(field).toHaveFocus());
  await user.clear(field);
  await user.type(field, "monthly targets{Enter}");
  await waitFor(() => expect(api.updateDataset).toHaveBeenCalledWith("W1", "D1", { ...RECIPE, name: "monthly targets" }));
  await waitFor(() => expect(store.getWorkspace("W1").inspector).toEqual({ source: "combined", table: "monthly_targets" }));
});

test("clicking a card opens the table inspector", SLOW, async () => {
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  await user.click(within(orders).getByRole("button", { name: "Open orders" }));
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "shop", table: "orders" });
});

test("with fewer than two tables the map invites adding a source", SLOW, async () => {
  api.getDataMap.mockResolvedValue({ cards: [TARGETS], links: [], layout: { positions: {} } });
  renderMap();
  expect(await screen.findByText("Add another source to combine data")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Upload files" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect a database" })).toBeInTheDocument();
});

test("a refresh that kept the old snapshot says it couldn't refresh", SLOW, async () => {
  const taken = new Date();
  taken.setHours(14, 14, 0, 0);
  api.getDataMap.mockResolvedValue(LINKED_MAP);
  api.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  api.refreshDataset.mockResolvedValue({ datasets: [{ ...DATASET, snapshots: [{ ...SNAP, taken_at: taken.toISOString(), error: "Database unavailable." }] }] });
  renderMap();
  const orders = await screen.findByRole("group", { name: "orders" });
  await user.click(within(orders).getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Couldn't refresh: Database unavailable. Showing the snapshot from 2:14 pm."));
});

test("drags are announced with table and column names, not internal ids", SLOW, async () => {
  renderMap();
  await screen.findByRole("group", { name: "orders" });
  await waitFor(() => expect(dnd.accessibility).not.toBeNull());
  const { announcements, screenReaderInstructions } = dnd.accessibility as {
    announcements: Announcements;
    screenReaderInstructions: { draggable: string };
  };
  const active = columnDrag("shop.orders", "order_date") as unknown as Parameters<Announcements["onDragStart"]>[0]["active"];
  const over = columnDrop("files.targets", "month") as unknown as Parameters<Announcements["onDragOver"]>[0]["over"];
  expect(announcements.onDragStart({ active })).toBe("Picked up order_date in orders.");
  expect(announcements.onDragOver({ active, over })).toBe("order_date in orders is over month in targets.");
  expect(announcements.onDragEnd({ active, over })).toBe("Dropped order_date in orders on month in targets.");
  expect(announcements.onDragCancel({ active, over: null })).toBe("Stopped dragging order_date in orders.");
  const card = { id: "card:shop.orders", data: { current: { type: "card", key: "shop.orders" } } } as unknown as typeof active;
  expect(announcements.onDragEnd({ active: card, over: null })).toBe("Dropped orders.");
  for (const text of [screenReaderInstructions.draggable, announcements.onDragStart({ active })!]) {
    expect(text).not.toMatch(/col:|drop:|files\.|shop\./);
  }
});
