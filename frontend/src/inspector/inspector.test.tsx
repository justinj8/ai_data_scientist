import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { DatasetOut, Overview } from "../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../state/workspaces";
import { TableInspector } from "./TableInspector";

vi.mock("../api/client", () => ({ api: { getOverview: vi.fn(), listDatasets: vi.fn(), refreshDataset: vi.fn() } }));
// The Combine sheet and its data flows are the shell's; here only what the inspector asks of them matters.
const combine = vi.fn();
vi.mock("../shell/useDataActions", () => ({ useDataActions: () => ({ combine, host: null }) }));
vi.mock("../components/PlotlyChart", () => ({
  PlotlyChart: ({ height }: { height: number }) => <div data-testid="chart" data-height={height} />,
}));

import { api } from "../api/client";
const mocked = vi.mocked(api);

const WID = "W1";
const chart = (title: string) => ({ type: "chart" as const, title, figure: { data: [] } });

const OVERVIEW: Overview = {
  metrics: [
    { label: "Rows", value: "71,630" },
    { label: "Columns", value: "11" },
    { label: "Date range", value: "2023-01-01 → 2024-12-31", detail: "order_date" },
  ],
  warnings: [{ column: "discount", kind: "missing", message: "discount is missing in 12% of rows." }],
  distributions: [chart("units"), chart("revenue")],
  correlation: chart("Correlations"),
  columns: [],
  sampled: false,
  preview: {
    columns: ["order_id", "region", "revenue"],
    rows: Array.from({ length: 200 }, (_, i) => [i + 1, i % 2 ? "North" : "South", 10.5 + i]),
  },
};

let store: WorkspaceStore;
let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  user = userEvent.setup();
});
afterEach(() => vi.clearAllMocks());

function renderInspector(overview: Overview | Error = OVERVIEW) {
  if (overview instanceof Error) mocked.getOverview.mockRejectedValue(overview);
  else mocked.getOverview.mockResolvedValue(overview);
  store = createWorkspaceStore();
  store.setActive(WID);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <button type="button">Sidebar table</button>
        <TableInspector wid={WID} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

const open = () => act(() => store.dispatch(WID, { type: "inspect", target: { source: "files", table: "orders" } }));

test("stays hidden until a table is inspected", () => {
  renderInspector();
  expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  expect(mocked.getOverview).not.toHaveBeenCalled();
});

test("shows the table's overview: metrics, warnings, charts and a preview", async () => {
  renderInspector();
  open();
  const panel = screen.getByRole("complementary", { name: "orders" });
  expect(mocked.getOverview).toHaveBeenCalledWith(WID, "files", "orders");
  expect(await within(panel).findByText("71,630")).toBeInTheDocument();
  expect(within(panel).getByText("Rows")).toBeInTheDocument();
  expect(within(panel).getByText("2023-01-01 → 2024-12-31")).toBeInTheDocument();
  expect(within(panel).getByText("discount is missing in 12% of rows.")).toBeInTheDocument();
  expect(await within(panel).findAllByTestId("chart")).toHaveLength(3);
  const preview = within(panel).getByRole("table", { name: "Preview of orders" });
  expect(within(preview).getByRole("columnheader", { name: "revenue" })).toBeInTheDocument();
  expect(within(preview).getAllByRole("cell", { name: "South" }).length).toBeGreaterThan(0);
  expect(preview).toHaveAttribute("aria-rowcount", "201");
  expect(within(panel).getByText("First 200 rows")).toBeInTheDocument();
});

test("the close button dismisses the inspector and hands focus back", async () => {
  renderInspector();
  const opener = screen.getByRole("button", { name: "Sidebar table" });
  opener.focus();
  open();
  expect(screen.getByRole("complementary", { name: "orders" })).toHaveFocus();
  await user.click(screen.getByRole("button", { name: "Close inspector" }));
  expect(store.getWorkspace(WID).inspector).toBeNull();
  expect(opener).toHaveFocus();
  await waitFor(() => expect(screen.queryByRole("complementary")).not.toBeInTheDocument());
});

test("Escape dismisses the inspector", async () => {
  renderInspector();
  open();
  await screen.findByText("71,630");
  await user.keyboard("{Escape}");
  expect(store.getWorkspace(WID).inspector).toBeNull();
});

test("Escape inside an open sheet leaves the inspector alone", async () => {
  renderInspector();
  open();
  const dialog = document.createElement("div");
  dialog.setAttribute("role", "dialog");
  const field = document.createElement("input");
  dialog.append(field);
  document.body.append(dialog);
  field.focus();
  await user.keyboard("{Escape}");
  expect(store.getWorkspace(WID).inspector).not.toBeNull();
  dialog.remove();
});

test("a failed load says what happened and offers a retry", async () => {
  renderInspector(new Error("No table 'orders' in source 'files'."));
  open();
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load orders. No table 'orders' in source 'files'.");
  mocked.getOverview.mockResolvedValue(OVERVIEW);
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("71,630")).toBeInTheDocument();
});

test("a sampled table says the figures use a sample", async () => {
  renderInspector({ ...OVERVIEW, sampled: true });
  open();
  expect(await screen.findByText("Figures use the first 200,000 rows.")).toBeInTheDocument();
});

// Today at 2:14 pm local time, as the server would send it.
const at = (h: number, m: number) => {
  const d = new Date();
  d.setHours(h, m, 0, 0);
  return d.toISOString();
};
const snap = (taken_at: string) => ({ key: "k", source: "db", table: "orders", taken_at, rows: 120, truncated: false, total_rows: 120 });
const DS: DatasetOut = {
  id: "D1",
  name: "orders + targets",
  slug: "orders_targets",
  status: "ok",
  rows: 48,
  snapshots: [snap(at(15, 40)), snap(at(14, 14))],
  updated_at: "",
  recipe: {
    name: "orders + targets",
    kind: "join",
    inputs: [
      {
        ref: { source: "db", table: "orders" },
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
  },
};
const inspectCombined = () => act(() => store.dispatch(WID, { type: "inspect", target: { source: "combined", table: "orders_targets" } }));

test("inspector header shows recipe and snapshot age for combined tables", async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [DS] });
  mocked.refreshDataset.mockResolvedValue({ datasets: [DS] });
  renderInspector();
  inspectCombined();
  const panel = screen.getByRole("complementary");
  expect(await within(panel).findByRole("heading", { name: "orders + targets" })).toBeInTheDocument();
  expect(within(panel).getByText("orders summed per month and region, joined to targets on month and region")).toBeInTheDocument();
  // the oldest snapshot is the one the data is as fresh as
  expect(within(panel).getByText("Snapshot 2:14 pm")).toBeInTheDocument();
  expect(mocked.getOverview).toHaveBeenCalledWith(WID, "combined", "orders_targets");
  await user.click(within(panel).getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(mocked.refreshDataset).toHaveBeenCalledWith(WID, "D1"));
  await waitFor(() => expect(mocked.getOverview).toHaveBeenCalledTimes(2));
});

test("a partial or broken dataset says what is wrong", async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [{ ...DS, status: "partial", problem: "Only the first 200,000 rows of orders." }] });
  renderInspector();
  inspectCombined();
  expect(await screen.findByText("Only the first 200,000 rows of orders.")).toBeInTheDocument();
});

test("a failed refresh says what happened", async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [DS] });
  mocked.refreshDataset.mockRejectedValue(new Error("Database unavailable."));
  renderInspector();
  inspectCombined();
  await user.click(await screen.findByRole("button", { name: "Refresh" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't refresh: Database unavailable.");
});

test("Combine with… starts the Combine sheet from any table", async () => {
  renderInspector();
  open();
  await user.click(screen.getByRole("button", { name: "Combine with…" }));
  expect(combine).toHaveBeenCalledWith({ inputs: [{ ref: { source: "files", table: "orders" }, filter: [], summarize: null }] });
  expect(mocked.listDatasets).not.toHaveBeenCalled();
});

test("Combine with… on a combined dataset starts from the dataset", async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [DS] });
  renderInspector();
  inspectCombined();
  await screen.findByRole("heading", { name: "orders + targets" });
  await user.click(screen.getByRole("button", { name: "Combine with…" }));
  expect(combine).toHaveBeenCalledWith({ inputs: [{ ref: { dataset: "D1" }, filter: [], summarize: null }] });
});

test("a snapshot that couldn't be refreshed says so", async () => {
  const failed = { ...snap(at(14, 14)), error: "Database unavailable." };
  mocked.listDatasets.mockResolvedValue({ datasets: [{ ...DS, snapshots: [failed] }] });
  renderInspector();
  inspectCombined();
  // left from an earlier refresh: shown, not announced
  expect(await screen.findByRole("status")).toHaveTextContent("Couldn't refresh: Database unavailable. Showing the snapshot from 2:14 pm.");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("a combined table never says it comes from the internal combined source", async () => {
  let resolve: (v: { datasets: DatasetOut[] }) => void = () => {};
  mocked.listDatasets.mockReturnValue(new Promise((r) => (resolve = r)));
  renderInspector();
  inspectCombined();
  expect(screen.queryByText(/From combined/)).not.toBeInTheDocument();
  await act(async () => resolve({ datasets: [DS] }));
  expect(await screen.findByRole("heading", { name: "orders + targets" })).toBeInTheDocument();
  expect(screen.queryByText(/From combined/)).not.toBeInTheDocument();
});
