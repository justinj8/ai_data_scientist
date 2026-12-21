import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Dashboard, PlotlyFigure, SourceOut } from "../../api/types";
import type { ChartPoint } from "../../components/PlotlyChart";
import { createWorkspaceStore, WorkspaceStoreProvider } from "../../state/workspaces";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ApiError: actual.ApiError,
    api: {
      getSchema: vi.fn(),
      listDatasets: vi.fn(),
      dashboard: vi.fn(),
      createInsight: vi.fn(),
      uploadFile: vi.fn(),
      loadSample: vi.fn(),
    },
  };
});

// Every figure handed to a chart, in render order: a chart redraws whenever its figure is a new object.
const charts = vi.hoisted(() => ({ figures: [] as unknown[] }));
vi.mock("../../components/chartLibrary", () => ({ loadPlotly: vi.fn(() => Promise.resolve({})) }));

// The chart stub exposes its handlers as buttons, so a test can "click a bar" or "drag across the trend".
vi.mock("../../components/PlotlyChart", () => ({
  PlotlyChart: ({
    figure,
    onPointClick,
    onSelectX,
  }: {
    figure: PlotlyFigure;
    onPointClick?: (p: ChartPoint) => void;
    onSelectX?: (r: [string, string] | null) => void;
  }) => {
    charts.figures.push(figure);
    const trace = figure.data[0] as { y?: unknown[]; customdata?: unknown[] };
    return (
      <div data-testid="chart">
        {onPointClick &&
          (trace.customdata ?? []).map((c, i) => (
            <button key={i} type="button" onClick={() => onPointClick({ x: 0, y: trace.y?.[i], customdata: c, curveNumber: 0 })}>
              bar {String((c as unknown[])[0])}
            </button>
          ))}
        {onSelectX && (
          <button type="button" onClick={() => onSelectX(["2024-03-01 00:00", "2024-03-31 12:00"])}>
            select March
          </button>
        )}
      </div>
    );
  },
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

import { toast } from "sonner";
import { api, ApiError } from "../../api/client";
import { loadPlotly } from "../../components/chartLibrary";
import DashboardView from "./DashboardView";
const mocked = vi.mocked(api);

const WID = "W1";
const FILES: SourceOut = {
  name: "files",
  kind: "file",
  status: "ok",
  tables: [
    { name: "orders", columns: [], row_count: 3000, original_name: "orders.csv" },
    { name: "customers", columns: [], row_count: 400, original_name: "customers.csv" },
  ],
};

function dash(extra: Partial<Extract<Dashboard, { empty: false }>> = {}): Dashboard {
  return {
    empty: false,
    source: "files",
    table: "orders",
    table_rows: 3000,
    sampled: false,
    rows: 3000,
    sample_rows: 3000,
    columns: { numeric: ["units", "revenue"], category: ["region", "channel"], date: ["order_date"], id: ["order_id"] },
    measure: "revenue",
    agg: "sum",
    format: "money",
    date: "order_date",
    grain: "month",
    split: null,
    filters: [],
    date_from: null,
    date_to: null,
    kpis: [
      { id: "measure", label: "Total revenue", value: 180_500, format: "money", delta: 0.042, delta_label: "vs previous month", spark: [1, 2, 3] },
      { id: "rows", label: "Rows", value: 3000, format: "count", delta: -0.01, delta_label: "vs previous month", spark: [3, 2, 1] },
    ],
    trend: {
      date: "order_date",
      grain: "month",
      split: null,
      series: [{ name: "revenue", points: [["2024-01-01", 10], ["2024-02-01", 12]] }],
      min: "2024-01-01",
      max: "2024-02-28",
      partial_last: false,
    },
    breakdowns: [
      { column: "region", bars: [{ label: "North", value: 90, share: 0.5 }, { label: "South", value: 90, share: 0.5 }], other: null, levels: 2, selected: [] },
    ],
    distributions: [
      { column: "revenue", bins: [{ lo: 0, hi: 10, count: 5 }], stats: { mean: 5, median: 4, p25: 2, p75: 7, min: 0, max: 10, std: 1 }, count: 5, clipped: 0, format: "money" },
    ],
    correlation: { columns: ["units", "revenue"], matrix: [[1, 0.8], [0.8, 1]] },
    scatter: { x: "units", y: "revenue", r: 0.8, slope: 1, intercept: 0, color: null, n: 2, points: [[1, 2, null], [2, 4, null]] },
    pivot: null,
    quality: { columns: 8, duplicates: 0, missing: [], types: { numeric: 2, categorical: 2 }, complete: 1 },
    ...extra,
  };
}

let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  user = userEvent.setup();
  mocked.getSchema.mockResolvedValue({ sources: [FILES] });
  mocked.listDatasets.mockResolvedValue({ datasets: [] });
  mocked.dashboard.mockImplementation(async (_wid, q) => dash({ filters: q.filters ?? [], date_from: q.date_from ?? null }));
});
afterEach(() => {
  vi.clearAllMocks();
  charts.figures.length = 0;
});

let n = 0;
function renderView() {
  const store = createWorkspaceStore();
  store.setActive(WID);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // A fresh workspace id per test: the dashboard remembers each workspace's filters between tab switches.
  const wid = `${WID}-${n++}`;
  render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <DashboardView wid={wid} openSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
  return wid;
}

test("the automatic dashboard: title, KPIs with change, and every section", async () => {
  renderView();
  expect(await screen.findByRole("heading", { level: 1, name: "orders" })).toBeInTheDocument();
  expect(mocked.dashboard).toHaveBeenCalledWith(expect.any(String), {});
  const kpi = screen.getByRole("region", { name: "Total revenue" });
  expect(within(kpi).getByText("$181K")).toBeInTheDocument();
  expect(within(kpi).getByText("+4.2%")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Rows" })).getByText("−1%")).toBeInTheDocument();
  for (const name of ["Total revenue over time", "Total revenue by region", "Revenue", "How the numbers move together", "Revenue vs units", "Completeness"]) {
    expect(screen.getByRole("region", { name })).toBeInTheDocument();
  }
  expect(screen.getByText("Every column is filled in")).toBeInTheDocument();
});

test("clicking a bar filters the dashboard, and the chip removes it", async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: "bar North" }));
  await waitFor(() =>
    expect(mocked.dashboard).toHaveBeenLastCalledWith(expect.any(String), { filters: [{ column: "region", values: ["North"] }] }),
  );
  const filters = await screen.findByLabelText("Filters");
  expect(within(filters).getByText("North")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Remove the region filter" }));
  // Back to the unfiltered dashboard (served from the cache, so no new request).
  expect(await screen.findByText(/Click any bar to filter/)).toBeInTheDocument();
  expect(screen.queryByLabelText("Filters")).not.toBeInTheDocument();
});

test("dragging across the trend filters by date", async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: "select March" }));
  await waitFor(() =>
    expect(mocked.dashboard).toHaveBeenLastCalledWith(expect.any(String), { date_from: "2024-03-01", date_to: "2024-03-31" }),
  );
  expect(await screen.findByText(/Mar 1, 2024 – Mar 31, 2024/)).toBeInTheDocument();
});

test("the pickers change the table, measure and summary", async () => {
  renderView();
  await screen.findByRole("heading", { level: 1, name: "orders" });
  await user.selectOptions(screen.getByLabelText("Measure"), "units");
  await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith(expect.any(String), { measure: "units" }));
  await user.click(screen.getByRole("radio", { name: "Average" }));
  await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith(expect.any(String), { measure: "units", agg: "mean" }));
  await user.selectOptions(screen.getByLabelText("Table"), "files\u0000customers");
  // A new table starts over from its own automatic dashboard.
  await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith(expect.any(String), { source: "files", table: "customers" }));
});

test("pinning a chart sends it to the Board", async () => {
  mocked.createInsight.mockResolvedValue({ id: "i1" } as never);
  renderView();
  await user.click(await screen.findByRole("button", { name: "Pin “Total revenue by region” to Board" }));
  await waitFor(() => expect(mocked.createInsight).toHaveBeenCalled());
  const body = mocked.createInsight.mock.calls[0][1];
  expect(body.title).toBe("Total revenue by region");
  expect(body.block.type).toBe("chart");
  // Theme tokens are resolved before the chart leaves the dashboard.
  expect(JSON.stringify(body.block)).not.toContain("var(--");
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Pinned to Board", expect.anything()));
});

test("no data offers ways to add some", async () => {
  mocked.getSchema.mockResolvedValue({ sources: [] });
  renderView();
  expect(await screen.findByRole("heading", { name: "Add data to build a dashboard" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Load sample data/ })).toBeInTheDocument();
  expect(mocked.dashboard).not.toHaveBeenCalled();
});

test("a table that's gone offers the main table", async () => {
  mocked.dashboard.mockRejectedValueOnce(new ApiError(404, "No table 'orders' in source 'files'."));
  renderView();
  expect(await screen.findByRole("heading", { name: "That view isn't available any more" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Show the main table" }));
  expect(await screen.findByRole("heading", { level: 1, name: "orders" })).toBeInTheDocument();
});

test("Plotly starts loading as soon as there is data, before the dashboard arrives", async () => {
  mocked.dashboard.mockReturnValue(new Promise(() => {})); // never answers
  renderView();
  await waitFor(() => expect(loadPlotly).toHaveBeenCalled());
  expect(screen.queryByTestId("chart")).toBeNull();
});

test("a refetch with the same data hands every chart the same figure, so none redraws", async () => {
  renderView();
  await screen.findByRole("heading", { level: 1, name: "orders" });
  await waitFor(() => expect(screen.getAllByTestId("chart")).toHaveLength(5));
  const before = new Set(charts.figures);
  charts.figures.length = 0;

  await user.click(screen.getByRole("button", { name: "Reload the data" }));
  await waitFor(() => expect(mocked.dashboard).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole("button", { name: "Reload the data" })).toBeEnabled());
  expect(charts.figures.length).toBeGreaterThan(0); // the board did re-render
  expect(charts.figures.every((f) => before.has(f))).toBe(true);
});
