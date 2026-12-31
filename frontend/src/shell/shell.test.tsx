import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import type { DatasetOut, Insight, SourceOut, Workspace } from "../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type View, type WorkspaceStore } from "../state/workspaces";
import { OPEN_PALETTE_EVENT } from "../palette/openPalette";
import { AppShell, type ViewComponents } from "./AppShell";
import type { ViewProps } from "./views";
import { openShortcuts } from "./shortcuts";

vi.mock("../api/client", async (importActual) => ({
  ...(await importActual<typeof import("../api/client")>()),
  api: {
    getConfig: vi.fn(),
    addSampleDatabase: vi.fn(),
    listWorkspaces: vi.fn(),
    createWorkspace: vi.fn(),
    updateWorkspace: vi.fn(),
    duplicateWorkspace: vi.fn(),
    deleteWorkspace: vi.fn(),
    getSchema: vi.fn(),
    getInsights: vi.fn(),
    uploadFile: vi.fn(),
    loadSample: vi.fn(),
    reconnectSource: vi.fn(),
    removeSource: vi.fn(),
    refreshSource: vi.fn(),
    models: vi.fn(),
    allModels: vi.fn(),
    credentials: vi.fn(),
    testConnection: vi.fn(),
    addConnection: vi.fn(),
    getOverview: vi.fn(),
    listDatasets: vi.fn(),
    refreshDataset: vi.fn(),
    updateDataset: vi.fn(),
    deleteDataset: vi.fn(),
    previewDataset: vi.fn(),
    suggestKeys: vi.fn(),
  },
}));
vi.mock("../components/PlotlyChart", () => ({ PlotlyChart: () => <div data-testid="chart" /> }));

import { api, ApiError } from "../api/client";
const mocked = vi.mocked(api);

const ws = (id: string, name: string, model_key: string | null = null): Workspace => ({
  id,
  name,
  created_at: "2026-11-20T10:00:00Z",
  updated_at: "2026-11-20T10:00:00Z",
  model_key,
});

const ORDERS: SourceOut = {
  name: "files",
  kind: "file",
  status: "ok",
  tables: [{ name: "orders", columns: [], row_count: 71630 }],
};

const model = (key: "opus" | "sonnet", label: string) => ({
  key,
  label,
  available: true,
  model: { id: `claude-${key}`, provider: "anthropic" as const, family: key, display_name: label, supports_tools: true },
});

// Radix menus, selects and sheets chain several async steps; give them headroom on a loaded machine.
const RADIX = { timeout: 15_000 };

const stubViews: ViewComponents = {
  briefing: () => (
    <div>
      <p>Briefing content</p>
      <input aria-label="Stub field" />
    </div>
  ),
  dashboard: () => <p>Dashboard content</p>,
  ask: () => <p>Ask content</p>,
  board: () => <p>Board content</p>,
  data: () => <p>Data content</p>,
  context: () => <p>Context content</p>,
};

let user: ReturnType<typeof userEvent.setup>;
let store: WorkspaceStore;

beforeAll(() => {
  // Radix Select needs these in jsdom.
  Element.prototype.scrollIntoView ??= () => {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
});

beforeEach(() => {
  user = userEvent.setup();
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

function renderShell(
  opts: {
    views?: ViewComponents;
    schema?: SourceOut[];
    insights?: Insight[];
    workspaces?: Workspace[];
    narrow?: boolean;
    datasets?: DatasetOut[];
    public?: boolean;
    demoDb?: boolean;
    /** The active workspace answers 404 "Workspace not found." and the list no longer has it. */
    gone?: string;
  } = {},
) {
  const workspaces = opts.workspaces ?? [ws("W1", "Retail", "opus"), ws("W2", "Churn")];
  mocked.listDatasets.mockResolvedValue({ datasets: opts.datasets ?? [] });
  mocked.listWorkspaces.mockResolvedValue({ workspaces });
  mocked.getConfig.mockResolvedValue({ public: !!opts.public, demo_db: !!opts.demoDb });
  mocked.getSchema.mockImplementation(async (wid) => {
    if (wid === opts.gone) throw new ApiError(404, "Workspace not found.");
    return { sources: opts.schema ?? [ORDERS] };
  });
  if (opts.gone) mocked.listWorkspaces.mockResolvedValue({ workspaces: workspaces.filter((w) => w.id !== opts.gone) });
  mocked.createWorkspace.mockResolvedValue(ws("W9", "New"));
  mocked.getInsights.mockResolvedValue({ insights: opts.insights ?? [] });
  mocked.models.mockResolvedValue({ default: "opus", choices: [model("opus", "Claude Opus"), model("sonnet", "Claude Sonnet")] });
  mocked.allModels.mockResolvedValue({ models: [] });
  mocked.updateWorkspace.mockImplementation(async (wid, patch) => ({ ...ws(wid, "Retail"), ...patch }));
  vi.stubGlobal(
    "matchMedia",
    vi.fn((q: string) => ({
      matches: !!opts.narrow && q.includes("max-width"),
      media: q,
      addEventListener: () => {},
      removeEventListener: () => {},
    })),
  );
  store = createWorkspaceStore();
  store.setActive(workspaces[0]?.id ?? null);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <AppShell views={opts.views ?? stubViews} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

test("a view whose code is still loading shows a placeholder, then the view, without Suspense", RADIX, async () => {
  let arrive!: () => void;
  const factory = vi.fn(
    () => new Promise<{ default: ViewComponents["board"] }>((resolve) => {
      arrive = () => resolve({ default: () => <p>Slow board</p> });
    }),
  );
  const { lazyRetry } = await import("../ui/lazyRetry");
  const board = lazyRetry(factory, { message: "Couldn't load this view." });
  vi.stubGlobal("requestIdleCallback", undefined); // keep the idle preload out of the way
  renderShell({ views: { ...stubViews, board } });
  await user.click(screen.getByRole("tab", { name: "Board" }));
  await waitFor(() => expect(factory).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("Slow board")).toBeNull();
  await act(async () => arrive());
  expect(await screen.findByText("Slow board")).toBeInTheDocument();
});

test("the other views load while the browser is idle", RADIX, async () => {
  const idle: (() => void)[] = [];
  vi.stubGlobal("requestIdleCallback", (fn: () => void) => idle.push(fn));
  vi.stubGlobal("cancelIdleCallback", () => {});
  const preload = vi.fn();
  const views = Object.fromEntries(
    Object.entries(stubViews).map(([k, V]) => [k, Object.assign((p: ViewProps) => <V {...p} />, { preload })]),
  ) as unknown as ViewComponents;
  renderShell({ views });
  await screen.findByText("Briefing content");
  expect(preload).not.toHaveBeenCalled();
  act(() => idle.forEach((fn) => fn()));
  expect(preload).toHaveBeenCalledTimes(6);
});

const view = (): View => store.getWorkspace(store.getState().activeId!).view;

test("tabs switch the view and support arrow keys", RADIX, async () => {
  renderShell();
  await user.click(screen.getByRole("tab", { name: "Board" }));
  expect(screen.getByRole("tab", { name: "Board" })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByText("Board content")).toBeInTheDocument();
  await user.keyboard("{ArrowLeft}");
  expect(screen.getByRole("tab", { name: "Ask" })).toHaveFocus();
  expect(view()).toBe("ask");
  await user.keyboard("{End}");
  expect(screen.getByRole("tab", { name: "Context" })).toHaveFocus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("tab", { name: "Briefing" })).toHaveFocus();
});

test("only the selected tab is in the tab order", () => {
  renderShell();
  const tabs = screen.getAllByRole("tab");
  expect(tabs.map((t) => t.getAttribute("tabindex"))).toEqual(["0", "-1", "-1", "-1", "-1", "-1"]);
  expect(screen.getByRole("tablist")).toBeInTheDocument();
  expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", tabs[0].id);
});

test("Ctrl+number switches tabs", async () => {
  renderShell();
  await user.keyboard("{Control>}2{/Control}");
  expect(view()).toBe("dashboard");
  await user.keyboard("{Control>}3{/Control}");
  expect(view()).toBe("ask");
  await user.keyboard("{Control>}4{/Control}");
  expect(view()).toBe("board");
  await user.keyboard("{Control>}1{/Control}");
  expect(view()).toBe("briefing");
});

test("⌘5 switches to the Data tab", async () => {
  Object.defineProperty(navigator, "platform", { value: "MacIntel", configurable: true });
  try {
    renderShell();
    const tab = screen.getByRole("tab", { name: "Data" });
    expect(tab).toHaveAttribute("aria-keyshortcuts", "Meta+5");
    await user.keyboard("{Meta>}5{/Meta}");
    expect(view()).toBe("data");
    expect(await screen.findByText("Data content")).toBeInTheDocument();
    expect(tab).toHaveAttribute("aria-selected", "true");
  } finally {
    delete (navigator as { platform?: string }).platform;
  }
});

test("view shortcuts are ignored while typing", async () => {
  renderShell();
  await user.click(await screen.findByRole("textbox", { name: "Stub field" }));
  await user.keyboard("{Control>}2{/Control}");
  expect(view()).toBe("briefing");
});

test("? shows the keyboard shortcuts, but not while typing", RADIX, async () => {
  renderShell();
  await user.click(await screen.findByRole("textbox", { name: "Stub field" }));
  await user.keyboard("?");
  expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument();
  await user.click(document.body);
  await user.keyboard("?");
  const sheet = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
  // The view shortcuts are listed by name, in tab order.
  const views = within(within(sheet).getByRole("region", { name: "Views" })).getAllByRole("term");
  expect(views.map((t) => t.textContent)).toEqual(["Briefing", "Dashboard", "Ask", "Board", "Data", "Context"]);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument());
  // The palette (or anything else) can ask for them too.
  act(() => openShortcuts());
  expect(await screen.findByRole("dialog", { name: "Keyboard shortcuts" })).toBeInTheDocument();
});

test("Ctrl+K opens the command palette, even from a text field", RADIX, async () => {
  renderShell();
  await user.keyboard("{Control>}k{/Control}");
  expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
  expect(view()).toBe("briefing");
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Command palette" })).not.toBeInTheDocument());
  await user.click(await screen.findByRole("textbox", { name: "Stub field" }));
  await user.keyboard("{Control>}k{/Control}");
  expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
  expect(view()).toBe("briefing");
});

test("Ctrl+K leaves the view alone when something else claims the palette", async () => {
  renderShell();
  const claim = vi.fn((e: Event) => e.preventDefault());
  window.addEventListener(OPEN_PALETTE_EVENT, claim, { capture: true });
  await user.keyboard("{Control>}k{/Control}");
  expect(claim).toHaveBeenCalledOnce();
  window.removeEventListener(OPEN_PALETTE_EVENT, claim, { capture: true });
});

test("source options are reachable from the keyboard and Remove confirms", RADIX, async () => {
  mocked.removeSource.mockResolvedValue(undefined);
  renderShell();
  const options = await screen.findByRole("button", { name: "Options for files" });
  act(() => options.focus());
  await user.keyboard("{Enter}");
  expect(await screen.findByRole("menuitem", { name: "Refresh schema" })).toBeInTheDocument();
  await user.keyboard("{ArrowDown}{Enter}");
  const dialog = await screen.findByRole("dialog", { name: "Remove files?" });
  expect(within(dialog).getByText("Its tables leave this workspace.")).toBeInTheDocument();
  expect(mocked.removeSource).not.toHaveBeenCalled();
  await user.click(within(dialog).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(mocked.removeSource).toHaveBeenCalledWith("W1", "files"));
});

test("Refresh schema re-reads the source on the server, then refetches", RADIX, async () => {
  mocked.refreshSource.mockResolvedValue({ name: "files", tables: [] });
  renderShell();
  await user.click(await screen.findByRole("button", { name: "Options for files" }));
  await waitFor(() => expect(mocked.getSchema).toHaveBeenCalledTimes(1));
  await user.click(await screen.findByRole("menuitem", { name: "Refresh schema" }));
  await waitFor(() => expect(mocked.refreshSource).toHaveBeenCalledWith("W1", "files"));
  await waitFor(() => expect(mocked.getSchema).toHaveBeenCalledTimes(2));
});

test("a failed refresh says what happened", RADIX, async () => {
  mocked.refreshSource.mockRejectedValue(new Error("Could not refresh 'files'. Check the connection and try again."));
  renderShell();
  await user.click(await screen.findByRole("button", { name: "Options for files" }));
  await user.click(await screen.findByRole("menuitem", { name: "Refresh schema" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not refresh 'files'.");
});

test("Refresh schema on an unavailable source opens Reconnect", RADIX, async () => {
  renderShell({ schema: [{ name: "pg", kind: "database", status: "unavailable", error: "timeout", tables: [] }] });
  await user.click(await screen.findByRole("button", { name: "Options for pg" }));
  await user.click(await screen.findByRole("menuitem", { name: "Refresh schema" }));
  expect(await screen.findByRole("dialog", { name: "Reconnect pg" })).toBeInTheDocument();
  expect(mocked.refreshSource).not.toHaveBeenCalled();
});

test("cancelling Remove keeps the source", RADIX, async () => {
  renderShell();
  await user.click(await screen.findByRole("button", { name: "Options for files" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const dialog = await screen.findByRole("dialog", { name: "Remove files?" });
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(mocked.removeSource).not.toHaveBeenCalled();
});

test("unavailable source shows Reconnect", async () => {
  renderShell({ schema: [{ name: "pg", kind: "database", status: "unavailable", error: "timeout", tables: [] }] });
  expect(await screen.findByText("Unavailable")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /reconnect/i })).toBeInTheDocument();
});

test("reconnect sends the new password", RADIX, async () => {
  mocked.reconnectSource.mockResolvedValue({ name: "pg", tables: [] });
  renderShell({ schema: [{ name: "pg", kind: "database", status: "unavailable", error: "password authentication failed", tables: [] }] });
  await user.click(await screen.findByRole("button", { name: /reconnect/i }));
  const dialog = await screen.findByRole("dialog", { name: "Reconnect pg" });
  expect(within(dialog).getByText("password authentication failed")).toBeInTheDocument();
  await user.type(within(dialog).getByLabelText("Password"), "s3cret");
  await user.click(within(dialog).getByRole("button", { name: "Reconnect" }));
  await waitFor(() => expect(mocked.reconnectSource).toHaveBeenCalledWith("W1", "pg", "s3cret"));
});

test("Combine… in the Data + menu opens the Combine sheet, and Escape hands focus back", RADIX, async () => {
  const TARGETS: SourceOut = { name: "db", kind: "database", dialect: "postgresql", status: "ok", tables: [{ name: "targets", columns: [], row_count: 48 }] };
  mocked.listDatasets.mockResolvedValue({ datasets: [] });
  renderShell({ schema: [ORDERS, TARGETS] });
  await screen.findByText("targets");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  await user.click(await screen.findByRole("menuitem", { name: "Combine…" }));
  const sheet = await screen.findByRole("dialog", { name: "Combine two tables" }, RADIX);
  expect(await within(sheet).findByLabelText("First table", {}, RADIX)).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), RADIX);
  await waitFor(() => expect(screen.getByRole("button", { name: "Add data" })).toHaveFocus(), RADIX);
});

test("Connect a database hands focus back to the + button on close", RADIX, async () => {
  renderShell();
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  await user.click(await screen.findByRole("menuitem", { name: "Connect a database" }));
  await screen.findByRole("dialog", { name: "Connect a database" }, RADIX);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), RADIX);
  await waitFor(() => expect(screen.getByRole("button", { name: "Add data" })).toHaveFocus(), RADIX);
});

test("Combine… is off until there are two tables", RADIX, async () => {
  renderShell();
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  expect(await screen.findByRole("menuitem", { name: "Combine…" })).toHaveAttribute("aria-disabled", "true");
});

test("tables list their row counts and open the inspector", async () => {
  renderShell();
  const row = await screen.findByRole("button", { name: /orders/ });
  expect(within(row).getByText("71,630")).toBeInTheDocument();
  await user.click(row);
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "files", table: "orders" });
});

test("a sidebar table opens the inspector over the view, and Escape closes it", async () => {
  mocked.getOverview.mockResolvedValue({
    metrics: [{ label: "Rows", value: "71,630" }],
    warnings: [],
    distributions: [],
    correlation: null,
    columns: [],
    sampled: false,
    preview: { columns: ["order_id"], rows: [[1], [2]] },
  });
  renderShell();
  await user.click(await screen.findByRole("button", { name: /orders/ }));
  const panel = await screen.findByRole("complementary", { name: "orders" });
  expect(await within(panel).findByText("71,630")).toBeInTheDocument();
  expect(screen.getByText("Briefing content")).toBeInTheDocument();
  expect(mocked.getOverview).toHaveBeenCalledWith("W1", "files", "orders");
  await user.keyboard("{Escape}");
  expect(store.getWorkspace("W1").inspector).toBeNull();
  await waitFor(() => expect(screen.queryByRole("complementary")).not.toBeInTheDocument());
});

test("workspaces list switches the active workspace", async () => {
  renderShell();
  const nav = screen.getByRole("navigation", { name: "Sidebar" });
  await user.click(await within(nav).findByRole("button", { name: "Churn" }));
  expect(store.getState().activeId).toBe("W2");
  expect(within(nav).getByRole("button", { name: "Churn" })).toHaveAttribute("aria-current", "true");
});

test("pinned items open the board focused on the card", async () => {
  const insight: Insight = {
    id: "i1",
    title: "Revenue by region",
    block: { type: "text", text: "x", format: "plain" },
    order: 0,
    created_at: "2026-11-20T10:00:00Z",
  };
  renderShell({ insights: [insight] });
  await user.click(await screen.findByRole("button", { name: "Revenue by region" }));
  expect(view()).toBe("board");
  expect(store.getWorkspace("W1").focusInsight).toBe("i1");
});

test("rename edits the name inline", RADIX, async () => {
  renderShell();
  await user.click(await screen.findByRole("button", { name: /workspace menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const input = await screen.findByRole("textbox", { name: "Workspace name" });
  await user.clear(input);
  await user.type(input, "Retail 2026{Enter}");
  await waitFor(() => expect(mocked.updateWorkspace).toHaveBeenCalledWith("W1", { name: "Retail 2026" }));
});

test("rename is cancelled with Escape", RADIX, async () => {
  renderShell();
  await user.click(await screen.findByRole("button", { name: /workspace menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const input = await screen.findByRole("textbox", { name: "Workspace name" });
  await user.type(input, "zzz{Escape}");
  expect(screen.queryByRole("textbox", { name: "Workspace name" })).not.toBeInTheDocument();
  expect(mocked.updateWorkspace).not.toHaveBeenCalled();
});

test("delete confirms in a sheet, then switches to another workspace", RADIX, async () => {
  mocked.deleteWorkspace.mockResolvedValue(undefined);
  renderShell();
  const c = new AbortController();
  act(() => store.dispatch("W1", { type: "stream", controller: c }));
  await user.click(await screen.findByRole("button", { name: /workspace menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
  const dialog = await screen.findByRole("dialog", { name: "Delete “Retail”?" });
  mocked.listWorkspaces.mockResolvedValue({ workspaces: [ws("W2", "Churn")] });
  await user.click(within(dialog).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(store.getState().activeId).toBe("W2"));
  expect(mocked.deleteWorkspace).toHaveBeenCalledWith("W1");
  expect(c.signal.aborted).toBe(true);
});

test("cancelling the delete confirm hands focus back to the workspace menu", RADIX, async () => {
  renderShell();
  const trigger = await screen.findByRole("button", { name: /workspace menu/i });
  await user.click(trigger);
  await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
  const dialog = await screen.findByRole("dialog", { name: "Delete “Retail”?" }, RADIX);
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), RADIX);
  await waitFor(() => expect(screen.getByRole("button", { name: /workspace menu/i })).toHaveFocus(), RADIX);
});

test("deleting the last workspace creates a new one", RADIX, async () => {
  mocked.deleteWorkspace.mockResolvedValue(undefined);
  mocked.createWorkspace.mockResolvedValue(ws("W9", "Untitled"));
  renderShell({ workspaces: [ws("W1", "Retail")] });
  await user.click(await screen.findByRole("button", { name: /workspace menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
  mocked.listWorkspaces.mockResolvedValue({ workspaces: [] });
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(store.getState().activeId).toBe("W9"));
});

test("model picker saves the choice on the workspace", RADIX, async () => {
  renderShell();
  const trigger = await screen.findByRole("combobox", { name: "Model" });
  await waitFor(() => expect(trigger).toHaveTextContent("Claude Opus"));
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name: /Claude Sonnet/ }));
  await waitFor(() => expect(mocked.updateWorkspace).toHaveBeenCalledWith("W1", { model_key: "sonnet" }));
});

test("below 900 px the sidebar is an overlay opened from the toolbar", RADIX, async () => {
  renderShell({ narrow: true });
  expect(screen.queryByRole("navigation", { name: "Sidebar" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Show sidebar" }));
  const dialog = await screen.findByRole("dialog", { name: "Sidebar" });
  expect(within(dialog).getByText("Workspaces")).toBeInTheDocument();
});

test("wide layouts have no sidebar toggle", () => {
  renderShell();
  expect(screen.queryByRole("button", { name: "Show sidebar" })).not.toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
});

// Combined datasets: their own section under Data; the `combined` source is not listed as a source.
const DB: SourceOut = { name: "db", kind: "database", dialect: "postgresql", status: "ok", tables: [{ name: "targets", columns: [], row_count: 48 }] };
const VIEWS: SourceOut = { name: "combined", kind: "combined", status: "ok", tables: [{ name: "orders_targets", columns: [], row_count: 48 }] };
const dataset = (over: Partial<DatasetOut> = {}): DatasetOut => ({
  id: "D1",
  name: "orders + targets",
  slug: "orders_targets",
  status: "ok",
  rows: 48,
  snapshots: [],
  updated_at: "2026-11-30T14:14:00Z",
  recipe: {
    name: "orders + targets",
    kind: "join",
    inputs: [
      { ref: { source: "files", table: "orders" }, filter: [], summarize: null },
      { ref: { source: "db", table: "targets" }, filter: [], summarize: null },
    ],
    keys: [{ left: "region", right: "region" }],
    keep: "left",
    normalize: false,
  },
  ...over,
});
const PARTIAL = dataset({ status: "partial", problem: "Only the first 200,000 rows of targets." });
const BROKEN = dataset({ id: "D2", name: "q1 sales", slug: "q1_sales", status: "broken", rows: null, problem: "Missing input: targets" });
const apiError = (status: number, message: string, usedBy?: string[]) => Object.assign(new Error(message), { status, usedBy });

test("sidebar Combined section shows badges and Refresh", RADIX, async () => {
  mocked.refreshDataset.mockResolvedValue({ datasets: [PARTIAL, BROKEN] });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL, BROKEN] });
  const row = await screen.findByRole("button", { name: /^orders \+ targets/ });
  expect(screen.getByText("Combined")).toBeInTheDocument();
  expect(within(row).getByText("Partial")).toBeInTheDocument();
  expect(within(row).getByText("48")).toBeInTheDocument();
  expect(within(screen.getByRole("button", { name: /^q1 sales/ })).getByText("Broken")).toBeInTheDocument();
  // the views' source is not a source of its own (R2)
  expect(screen.queryByRole("button", { name: "Options for combined" })).not.toBeInTheDocument();
  expect(screen.queryByText("orders_targets")).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Options for orders + targets" }));
  const menu = await screen.findByRole("menu");
  expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Refresh", "Edit", "Rename", "Delete"]);
  await user.click(within(menu).getByRole("menuitem", { name: "Refresh" }));
  await waitFor(() => expect(mocked.refreshDataset).toHaveBeenCalledWith("W1", "D1"));
  await waitFor(() => expect(mocked.listDatasets).toHaveBeenCalledTimes(2));

  await user.click(row);
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "combined", table: "orders_targets" });
});

test("a snapshot whose refresh failed shows quietly on its row", RADIX, async () => {
  const stale = dataset({
    snapshots: [
      { key: "k1", source: "db", table: "targets", taken_at: "2026-11-30T14:14:00Z", rows: 48, truncated: false, total_rows: 48, error: "Connection refused." },
    ],
  });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [stale] });
  const row = await screen.findByRole("button", { name: /^orders \+ targets/ });
  const note = within(row).getByText("Stale");
  expect(note.closest("[title]")?.getAttribute("title")).toMatch(/^Couldn't refresh: Connection refused\. Showing the snapshot from /);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("renaming says which name queries will use", RADIX, async () => {
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  fireEvent.contextMenu(await screen.findByRole("button", { name: /^orders \+ targets/ }));
  await user.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Rename" }));
  const field = await screen.findByRole("textbox", { name: "Dataset name" });
  await waitFor(() => expect(field).toHaveFocus());
  await user.clear(field);
  await user.type(field, "Targets by region");
  expect(field).toHaveAccessibleDescription('Queries use the new name: combined."targets_by_region"');
});

test("a broken dataset can't be refreshed", RADIX, async () => {
  renderShell({ schema: [ORDERS, VIEWS], datasets: [BROKEN] });
  await user.click(await screen.findByRole("button", { name: "Options for q1 sales" }));
  expect(await screen.findByRole("menuitem", { name: "Refresh" })).toHaveAttribute("aria-disabled", "true");
});

test("the context menu offers the same actions, and Rename saves the new name", RADIX, async () => {
  mocked.updateDataset.mockResolvedValue({ ...PARTIAL, name: "Targets by region" });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  fireEvent.contextMenu(await screen.findByRole("button", { name: /^orders \+ targets/ }));
  const menu = await screen.findByRole("menu");
  expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Refresh", "Edit", "Rename", "Delete"]);
  await user.click(within(menu).getByRole("menuitem", { name: "Rename" }));
  const field = await screen.findByRole("textbox", { name: "Dataset name" });
  await waitFor(() => expect(field).toHaveFocus());
  await user.clear(field);
  await user.type(field, "Targets by region{Enter}");
  await waitFor(() => expect(mocked.updateDataset).toHaveBeenCalledWith("W1", "D1", { ...PARTIAL.recipe, name: "Targets by region" }));
});

test("Rename is cancelled with Escape", RADIX, async () => {
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  await user.click(await screen.findByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const field = await screen.findByRole("textbox", { name: "Dataset name" });
  await waitFor(() => expect(field).toHaveFocus());
  await user.type(field, "x{Escape}");
  expect(screen.queryByRole("textbox", { name: "Dataset name" })).not.toBeInTheDocument();
  expect(mocked.updateDataset).not.toHaveBeenCalled();
});

test("Delete confirms first, then deletes the dataset", RADIX, async () => {
  mocked.deleteDataset.mockResolvedValue(undefined);
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  act(() => store.dispatch("W1", { type: "inspect", target: { source: "combined", table: "orders_targets" } }));
  await user.click(await screen.findByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  const sheet = await screen.findByRole("dialog", { name: "Delete orders + targets?" });
  expect(mocked.deleteDataset).not.toHaveBeenCalled();
  await user.click(within(sheet).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(mocked.deleteDataset).toHaveBeenCalledWith("W1", "D1"));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), RADIX);
  expect(store.getWorkspace("W1").inspector).toBeNull();
});

test("Edit opens the Combine sheet on the saved dataset", RADIX, async () => {
  mocked.suggestKeys.mockResolvedValue({ suggestions: [], summarize: null });
  mocked.previewDataset.mockResolvedValue({ columns: [], rows: [], row_count: 0, match: null, warnings: [], estimated_rows: 0 });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  await user.click(await screen.findByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const sheet = await screen.findByRole("dialog", { name: "Combine two tables" }, RADIX);
  expect(await within(sheet).findByDisplayValue("orders + targets", {}, RADIX)).toBeInTheDocument();
});

test("removing a used source asks first and forces on confirm", RADIX, async () => {
  // names can hold " + " themselves: each is quoted so the list reads one way only
  mocked.removeSource
    .mockRejectedValueOnce(apiError(409, "Used by orders + targets and revenue vs target.", ["orders + targets", "revenue vs target"]))
    .mockResolvedValueOnce(undefined);
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  await user.click(await screen.findByRole("button", { name: "Options for db" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const sheet = await screen.findByRole("dialog", { name: "Remove db?" });
  await user.click(within(sheet).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(mocked.removeSource).toHaveBeenCalledWith("W1", "db"));
  expect(await within(sheet).findByText('Used by "orders + targets" and "revenue vs target".')).toBeInTheDocument();
  expect(mocked.removeSource).toHaveBeenCalledTimes(1);
  await user.click(within(sheet).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(mocked.removeSource).toHaveBeenLastCalledWith("W1", "db", { force: true }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), RADIX);
  // the datasets that read it are shown as broken now
  await waitFor(() => expect(mocked.listDatasets).toHaveBeenCalledTimes(2));
});

test("removing the uploads while combined datasets exist shows why, with no way to force it", RADIX, async () => {
  mocked.removeSource.mockRejectedValue(apiError(409, "Used by orders + targets. Delete those combined datasets first.", ["orders + targets"]));
  const detail = 'Used by "orders + targets". Delete those combined datasets first.';
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  await user.click(await screen.findByRole("button", { name: "Options for files" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const sheet = await screen.findByRole("dialog", { name: "Remove files?" });
  await user.click(within(sheet).getByRole("button", { name: "Remove" }));
  expect(await within(sheet).findByRole("alert")).toHaveTextContent(detail);
  expect(within(sheet).queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  expect(mocked.removeSource).toHaveBeenCalledTimes(1);
  expect(mocked.removeSource).not.toHaveBeenCalledWith("W1", "files", { force: true });
});

test("a dataset refresh that couldn't pull says which snapshot is still shown", RADIX, async () => {
  const taken = new Date();
  taken.setHours(14, 14, 0, 0);
  const failed = { key: "k", source: "db", table: "targets", taken_at: taken.toISOString(), rows: 48, truncated: false, total_rows: 48, error: "Database unavailable." };
  mocked.refreshDataset.mockResolvedValue({ datasets: [{ ...PARTIAL, snapshots: [failed] }] });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL] });
  await user.click(await screen.findByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Refresh" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't refresh: Database unavailable. Showing the snapshot from 2:14 pm.");
});

test("deleting a dataset that others read says they will show as Broken", RADIX, async () => {
  const reader = dataset({
    id: "D3",
    name: "q1 sales",
    slug: "q1_sales",
    recipe: { ...PARTIAL.recipe, inputs: [{ ref: { dataset: "D1" }, filter: [], summarize: null }, PARTIAL.recipe.inputs[1]] },
  });
  renderShell({ schema: [ORDERS, DB, VIEWS], datasets: [PARTIAL, reader] });
  await user.click(await screen.findByRole("button", { name: "Options for orders + targets" }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  const sheet = await screen.findByRole("dialog", { name: "Delete orders + targets?" });
  expect(within(sheet).getByText(/"q1 sales" reads it and will show as Broken\./)).toBeInTheDocument();
});

test("public mode offers the sample database and the visitor's own, without SQLite or URLs", RADIX, async () => {
  mocked.addSampleDatabase.mockResolvedValue({ name: "retail_postgres", tables: [] });
  renderShell({ public: true, demoDb: true });
  await screen.findByText(/^Apollo public demo\./);
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  await user.click(await screen.findByRole("menuitem", { name: "Connect a database" }));
  const sheet = await screen.findByRole("dialog", { name: "Connect a database" }, RADIX);
  expect(within(sheet).getByRole("button", { name: "PostgreSQL" })).toBeInTheDocument();
  expect(within(sheet).queryByRole("button", { name: "SQLite" })).toBeNull();
  expect(within(sheet).queryByText("Use a connection URL instead")).toBeNull();
  expect(within(sheet).getByText("Must be reachable from the internet.")).toBeInTheDocument();
  expect(within(sheet).getByText(/never saved/)).toBeInTheDocument();
  await user.click(within(sheet).getByRole("button", { name: "Connect sample" }));
  await waitFor(() => expect(mocked.addSampleDatabase).toHaveBeenCalledWith("W1"));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Connect a database" })).toBeNull(), RADIX);
});

test("connect a database is offered when not public", RADIX, async () => {
  renderShell({ public: false });
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  expect(await screen.findByRole("menuitem", { name: "Connect a database" })).toBeInTheDocument();
  expect(screen.queryByText(/^Apollo public demo\./)).toBeNull();
});

test("without a sample database the connect sheet shows only the visitor's own", RADIX, async () => {
  renderShell({ public: true });
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Add data" }));
  await user.click(await screen.findByRole("menuitem", { name: "Connect a database" }));
  const sheet = await screen.findByRole("dialog", { name: "Connect a database" }, RADIX);
  expect(within(sheet).queryByText("Sample database")).toBeNull();
  expect(within(sheet).getByText("Database type")).toBeInTheDocument();
});

test("recovers_when_current_workspace_404s", RADIX, async () => {
  renderShell({ gone: "W1", workspaces: [ws("W1", "Retail", "opus"), ws("W2", "Churn")] });
  await waitFor(() => expect(store.getState().activeId).toBe("W2"), RADIX);
});

test("recovery makes a workspace when none are left", RADIX, async () => {
  renderShell({ gone: "W1", workspaces: [ws("W1", "Retail", "opus")] });
  await waitFor(() => expect(store.getState().activeId).toBe("W9"), RADIX);
  expect(mocked.createWorkspace).toHaveBeenCalledTimes(1);
});
