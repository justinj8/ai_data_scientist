import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Briefing, BriefingStatus, Finding, SourceOut } from "../../api/types";
import { OPEN_PALETTE_EVENT } from "../../palette/openPalette";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";
import BriefingView from "./BriefingView";

vi.mock("../../api/client", () => ({
  api: {
    getSchema: vi.fn(),
    getBriefing: vi.fn(),
    regenerateBriefing: vi.fn(),
    createInsight: vi.fn(),
    uploadFile: vi.fn(),
    loadSample: vi.fn(),
    testConnection: vi.fn(),
    addConnection: vi.fn(),
  },
}));
vi.mock("../../components/PlotlyChart", () => ({
  PlotlyChart: () => <div data-testid="chart" />,
}));
vi.mock("sonner", () => ({ toast: vi.fn() }));

import { toast } from "sonner";
import { api } from "../../api/client";
const mocked = vi.mocked(api);

// Radix dialogs chain several async steps; give them headroom on a loaded machine.
const RADIX = { timeout: 15_000 };
const WID = "W1";

const ORDERS: SourceOut = {
  name: "files",
  kind: "file",
  status: "ok",
  tables: [{ name: "orders", columns: [], row_count: 71630 }],
};

const finding = (i: number, extra: Partial<Finding> = {}): Finding => ({
  id: `f${i}`,
  kind: "trend",
  label: `Label ${i}`,
  value: `+${i}.5%`,
  title: `Finding title ${i}`,
  text: `Sentence for finding ${i}.`,
  metrics: { growth_pct: 8.5, current: 4_660_000, previous: 4_295_000, period: "2025", previous_period: "2024" },
  evidence: {},
  chart: { data: [{ type: "bar", x: [1], y: [2] }] },
  importance: 1 / (i + 1),
  source: "files",
  table: "orders",
  method: "Last full year vs the year before",
  ...extra,
});

const briefing = (n = 5): Briefing => ({
  fingerprint: "fp",
  created_at: "2026-11-30T10:00:00Z",
  headline: "Revenue grew 8.5% in 2025.",
  subtitle: "The West led the growth.",
  findings: Array.from({ length: n }, (_, i) => finding(i)),
  worded_by: "template",
});

const ready = (b = briefing()): BriefingStatus => ({ state: "ready", briefing: b, error: null });

let user: ReturnType<typeof userEvent.setup>;
let store: WorkspaceStore;

beforeEach(() => {
  user = userEvent.setup();
  mocked.getSchema.mockResolvedValue({ sources: [ORDERS] });
  mocked.getBriefing.mockResolvedValue(ready());
  mocked.regenerateBriefing.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.clearAllMocks();
});

function renderView() {
  store = createWorkspaceStore();
  store.setActive(WID);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <BriefingView wid={WID} openSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

test("a ready briefing shows the headline as the h1 and three cards", async () => {
  renderView();
  expect(await screen.findByRole("heading", { level: 1, name: "Revenue grew 8.5% in 2025." })).toBeInTheDocument();
  expect(screen.getByText("The West led the growth.")).toBeInTheDocument();
  expect(screen.getByText("Written when you loaded the data")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Sentence for finding 0\./ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Sentence for finding 2\./ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Sentence for finding 3\./ })).not.toBeInTheDocument();
  expect(screen.getByText("✓ Every number checked against your data")).toBeInTheDocument();
});

test("clicking a card opens it in place, titled with the finding title", RADIX, async () => {
  renderView();
  const face = await screen.findByRole("button", { name: /Sentence for finding 1\./ });
  expect(face).toHaveAttribute("aria-expanded", "false");
  await user.click(face);
  expect(face).toHaveAttribute("aria-expanded", "true");
  const dialog = await screen.findByRole("region", { name: "Finding title 1" });
  expect(await within(dialog).findByTestId("chart")).toBeInTheDocument();
  expect(within(dialog).getByText("Change")).toBeInTheDocument();
  expect(within(dialog).getByText("+8.5%")).toBeInTheDocument();
  expect(within(dialog).getByText("2024 total")).toBeInTheDocument();
  expect(within(dialog).queryByText("Growth pct")).not.toBeInTheDocument();
  expect(within(dialog).getByText(/Last full year vs the year before/)).toBeInTheDocument();
});

test("one card is open at a time, and Escape closes it", RADIX, async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: /Sentence for finding 0\./ }));
  await user.click(screen.getByRole("button", { name: /Sentence for finding 1\./ }));
  expect(screen.getByRole("button", { name: /Sentence for finding 0\./ })).toHaveAttribute("aria-expanded", "false");
  expect(await screen.findByRole("region", { name: "Finding title 1" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Finding title 1" })).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: /Sentence for finding 1\./ })).toHaveFocus();
});

test("Show N more findings reveals the rest", async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: "Show 2 more findings" }));
  expect(screen.getByRole("button", { name: /Sentence for finding 4\./ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /more finding/ })).not.toBeInTheDocument();
});

test("Pin to Board saves the chart with the text as its note, then toasts", RADIX, async () => {
  mocked.createInsight.mockResolvedValue({
    id: "i1",
    title: "Finding title 0",
    block: { type: "text", text: "", format: "plain" },
    order: 0,
    created_at: "x",
  });
  renderView();
  await user.click(await screen.findByRole("button", { name: /Sentence for finding 0\./ }));
  const dialog = await screen.findByRole("region", { name: "Finding title 0" });
  await user.click(within(dialog).getByRole("button", { name: "Pin to Board" }));
  await waitFor(() =>
    expect(mocked.createInsight).toHaveBeenCalledWith(WID, {
      title: "Finding title 0",
      block: { type: "chart", figure: finding(0).chart, title: "Finding title 0" },
      note: "Sentence for finding 0.",
    }),
  );
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Pinned to Board", expect.anything()));
  expect(await within(dialog).findByRole("button", { name: "Pinned" })).toBeDisabled();
});

test("Ask a follow-up switches to Ask with a prefilled question", RADIX, async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: /Sentence for finding 2\./ }));
  const dialog = await screen.findByRole("region", { name: "Finding title 2" });
  await user.click(within(dialog).getByRole("button", { name: "Ask a follow-up" }));
  expect(store.getWorkspace(WID).view).toBe("ask");
  expect(store.getWorkspace(WID).prefill).toBe("Tell me more about: Finding title 2");
});

test("Regenerate asks the backend to rebuild", async () => {
  renderView();
  await user.click(await screen.findByRole("button", { name: "Regenerate" }));
  await waitFor(() => expect(mocked.regenerateBriefing).toHaveBeenCalledWith(WID));
});

test("reading shows shimmer cards, then polls until the briefing is ready", async () => {
  mocked.getBriefing.mockResolvedValueOnce({ state: "running", briefing: null, error: null });
  renderView();
  expect(await screen.findByRole("heading", { level: 1, name: "Reading your data…" })).toBeInTheDocument();
  expect(screen.getAllByTestId("finding-placeholder")).toHaveLength(3);
  expect(
    await screen.findByRole("heading", { level: 1, name: "Revenue grew 8.5% in 2025." }, { timeout: 4000 }),
  ).toBeInTheDocument();
  expect(mocked.getBriefing).toHaveBeenCalledTimes(2);
});

test("a briefing that never starts stops polling after a minute and offers Try again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    mocked.getBriefing.mockResolvedValue({ state: "empty", briefing: null, error: null });
    renderView();
    expect(await screen.findByRole("heading", { level: 1, name: "Reading your data…" })).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(61_000);
    expect(await screen.findByRole("heading", { level: 1, name: "Couldn't write the briefing" })).toBeInTheDocument();
    expect(screen.getByText(/didn't start/)).toBeInTheDocument();
    const calls = mocked.getBriefing.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(mocked.getBriefing.mock.calls.length).toBe(calls);
    mocked.getBriefing.mockResolvedValue(ready());
    screen.getByRole("button", { name: "Try again" }).click();
    await waitFor(() => expect(mocked.regenerateBriefing).toHaveBeenCalledWith(WID));
    expect(await screen.findByRole("heading", { level: 1, name: "Revenue grew 8.5% in 2025." })).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("with no data it offers upload, connect and the sample", async () => {
  mocked.getSchema.mockResolvedValue({ sources: [] });
  mocked.loadSample.mockResolvedValue({ sources: ["files"] });
  renderView();
  expect(await screen.findByRole("heading", { level: 1, name: "Add data to get a briefing" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Upload files" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect a database" })).toBeInTheDocument();
  expect(mocked.getBriefing).not.toHaveBeenCalled();
  await waitFor(() => expect(mocked.getSchema).toHaveBeenCalled());
  const before = mocked.getSchema.mock.calls.length;
  await user.click(screen.getByRole("button", { name: "Load sample data" }));
  await waitFor(() => expect(mocked.loadSample).toHaveBeenCalledWith(WID));
  // Loading the sample refreshes the schema (the same flow as the sidebar's Data + menu).
  await waitFor(() => expect(mocked.getSchema.mock.calls.length).toBeGreaterThan(before));
});

test("a failed build says so and offers to try again", async () => {
  mocked.getBriefing.mockResolvedValue({ state: "error", briefing: null, error: "The planner crashed." });
  renderView();
  expect(await screen.findByRole("heading", { level: 1, name: "Couldn't write the briefing" })).toBeInTheDocument();
  expect(screen.getByText("The planner crashed.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(mocked.regenerateBriefing).toHaveBeenCalledWith(WID));
});

test("the ask bar opens the command palette", async () => {
  const claim = vi.fn((e: Event) => e.preventDefault());
  window.addEventListener(OPEN_PALETTE_EVENT, claim);
  renderView();
  await screen.findByRole("heading", { level: 1, name: "Revenue grew 8.5% in 2025." });
  await user.click(screen.getByRole("button", { name: /Ask anything about your data/ }));
  expect(claim).toHaveBeenCalledOnce();
  expect(store.getWorkspace(WID).view).toBe("briefing");
  window.removeEventListener(OPEN_PALETTE_EVENT, claim);
});
