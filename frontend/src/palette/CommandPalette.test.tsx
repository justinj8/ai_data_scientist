import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../state/workspaces";
import { CommandPalette } from "./CommandPalette";
import { openPalette } from "./openPalette";

vi.mock("../api/client", () => ({
  api: {
    listWorkspaces: vi.fn(),
    createWorkspace: vi.fn(),
    updateWorkspace: vi.fn(),
    getSchema: vi.fn(),
    models: vi.fn(),
    allModels: vi.fn(),
    regenerateBriefing: vi.fn(),
    exportUrl: vi.fn(),
    uploadFile: vi.fn(),
    loadSample: vi.fn(),
    testConnection: vi.fn(),
    addConnection: vi.fn(),
    listDatasets: vi.fn(),
    refreshSnapshots: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

import { toast } from "sonner";
import { api } from "../api/client";
const mocked = vi.mocked(api);

const SLOW = { timeout: 15_000 };
const ws = (id: string, name: string) => ({ id, name, created_at: "", updated_at: "", model_key: "opus" });
const model = (key: "opus" | "sonnet", label: string) => ({
  key,
  label,
  available: true,
  model: { id: key, provider: "anthropic" as const, family: key, display_name: label, supports_tools: true },
});

let store: WorkspaceStore;
let user: ReturnType<typeof userEvent.setup>;
const onOpenSettings = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  user = userEvent.setup();
  localStorage.clear();
  store = createWorkspaceStore();
  store.setActive("W1");
  mocked.listWorkspaces.mockResolvedValue({ workspaces: [ws("W1", "Retail"), ws("W2", "Churn")] });
  mocked.getSchema.mockResolvedValue({
    sources: [{ name: "files", kind: "file", status: "ok", tables: [{ name: "orders", columns: [] }] }],
  });
  mocked.models.mockResolvedValue({ default: "opus", choices: [model("opus", "Claude Opus"), model("sonnet", "Claude Sonnet")] });
  mocked.allModels.mockResolvedValue({ models: [] });
  mocked.listDatasets.mockResolvedValue({ datasets: [] });
  mocked.regenerateBriefing.mockResolvedValue(undefined);
  mocked.updateWorkspace.mockImplementation(async (wid, patch) => ({ ...ws(wid, "Retail"), ...patch }));
});

function renderPalette() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <input aria-label="Outside field" />
        <CommandPalette wid="W1" onOpenSettings={onOpenSettings} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

const dialog = () => screen.queryByRole("dialog", { name: "Command palette" });
const search = () => screen.getByRole("combobox", { name: "Search commands" });

async function open() {
  act(() => void openPalette());
  await screen.findByRole("dialog", { name: "Command palette" });
}

test("opening the palette claims the event and focuses the search field", SLOW, async () => {
  renderPalette();
  let claimed = false;
  act(() => {
    claimed = openPalette();
  });
  expect(claimed).toBe(true);
  expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
  expect(search()).toHaveFocus();
});

test("typing then Enter runs the top command", SLOW, async () => {
  renderPalette();
  await open();
  await screen.findByRole("option", { name: "Open orders" });
  await user.keyboard("regen");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(mocked.regenerateBriefing).toHaveBeenCalledWith("W1"));
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
  expect(store.getWorkspace("W1").view).toBe("briefing");
});

test("arrow keys move the selection", SLOW, async () => {
  renderPalette();
  await open();
  await screen.findByRole("option", { name: "Open orders" });
  const first = screen.getAllByRole("option")[0];
  expect(first).toHaveAttribute("aria-selected", "true");
  await user.keyboard("{ArrowDown}");
  expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
});

test("Escape closes it", SLOW, async () => {
  renderPalette();
  await open();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
});

test("Ask sends the typed question in the Ask view", SLOW, async () => {
  renderPalette();
  await open();
  await user.keyboard("zzz what sells most");
  expect(await screen.findByRole("option", { name: "Ask: zzz what sells most" })).toBeInTheDocument();
  await user.keyboard("{Enter}");
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
  expect(store.getWorkspace("W1").view).toBe("ask");
  expect(store.getWorkspace("W1").queuedAsk).toBe("zzz what sells most");
});

test("Open <table> closes the palette first, then opens the inspector", SLOW, async () => {
  renderPalette();
  await open();
  await user.type(search(), "orders");
  await user.click(await screen.findByRole("option", { name: "Open orders" }));
  expect(dialog()).not.toBeInTheDocument();
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "files", table: "orders" });
});

test("Switch to <workspace> activates it", SLOW, async () => {
  renderPalette();
  await open();
  await user.click(await screen.findByRole("option", { name: "Switch to Churn" }));
  expect(store.getState().activeId).toBe("W2");
});

test("Use <model> changes the model and the toast offers Undo", SLOW, async () => {
  renderPalette();
  await open();
  await user.click(await screen.findByRole("option", { name: "Use Claude Sonnet" }));
  await waitFor(() => expect(mocked.updateWorkspace).toHaveBeenCalledWith("W1", { model_key: "sonnet" }));
  const call = vi.mocked(toast).mock.calls.at(-1)!;
  expect(call[0]).toBe("Using Claude Sonnet");
  const action = (call[1] as { action: { label: string; onClick: () => void } }).action;
  expect(action.label).toBe("Undo");
  act(() => action.onClick());
  await waitFor(() => expect(mocked.updateWorkspace).toHaveBeenCalledTimes(2));
  expect(mocked.updateWorkspace).toHaveBeenLastCalledWith("W1", { model_key: "opus" });
});

test("a command that moves nothing hands focus back to where the palette opened", SLOW, async () => {
  renderPalette();
  const field = screen.getByRole("textbox", { name: "Outside field" });
  await user.click(field);
  await open();
  await user.type(search(), "toggle");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
  await waitFor(() => expect(field).toHaveFocus());
});

test("Open settings hands over to the settings sheet", SLOW, async () => {
  renderPalette();
  await open();
  await user.type(search(), "settings");
  await user.keyboard("{Enter}");
  expect(onOpenSettings).toHaveBeenCalledOnce();
});

test("a failed regenerate says so in a toast", SLOW, async () => {
  mocked.regenerateBriefing.mockRejectedValue(new Error("boom"));
  renderPalette();
  await open();
  await user.type(search(), "regenerate");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't regenerate the briefing."));
});

test("Export report downloads from the export URL", SLOW, async () => {
  mocked.exportUrl.mockReturnValue("/api/workspaces/W1/export/report");
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  renderPalette();
  await open();
  await user.type(search(), "export report");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(click).toHaveBeenCalledOnce());
  expect(mocked.exportUrl).toHaveBeenCalledWith("W1", "report");
  click.mockRestore();
});

test("Export report (HTML) downloads the HTML report", SLOW, async () => {
  mocked.exportUrl.mockReturnValue("/api/workspaces/W1/export/report.html");
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  renderPalette();
  await open();
  await user.type(search(), "report html");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(click).toHaveBeenCalledOnce());
  expect(mocked.exportUrl).toHaveBeenCalledWith("W1", "report-html");
  click.mockRestore();
});

test("Escape gives focus back; running a command does not", SLOW, async () => {
  renderPalette();
  const field = screen.getByRole("textbox", { name: "Outside field" });
  await user.click(field);
  await open();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
  await waitFor(() => expect(field).toHaveFocus());

  field.blur();
  await user.click(field);
  await open();
  await user.keyboard("anything");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(dialog()).not.toBeInTheDocument());
  await new Promise((r) => setTimeout(r, 50));
  expect(field).not.toHaveFocus();
});

test("tables with the same name in two sources are told apart by their source", SLOW, async () => {
  mocked.getSchema.mockResolvedValue({
    sources: [
      { name: "files", kind: "file", status: "ok", tables: [{ name: "orders", columns: [] }] },
      { name: "retail_sqlite", kind: "database", status: "ok", tables: [{ name: "orders", columns: [] }] },
    ],
  });
  renderPalette();
  await open();
  await user.type(search(), "orders");
  expect(await screen.findByRole("option", { name: "Open orders files" })).toBeInTheDocument();
  await user.click(screen.getByRole("option", { name: "Open orders retail_sqlite" }));
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "retail_sqlite", table: "orders" });
});

const DATASET = {
  id: "D1",
  name: "orders + targets",
  slug: "orders_targets",
  status: "ok" as const,
  rows: 48,
  snapshots: [{ key: "k", source: "db", table: "targets", taken_at: "2026-11-30T14:14:00Z", rows: 48, truncated: false, total_rows: 48 }],
  updated_at: "",
  recipe: { name: "orders + targets", kind: "join" as const, inputs: [], keys: [], keep: "left" as const, normalize: false },
};

test("combined datasets open by name in their own group, not as tables of the combined source", SLOW, async () => {
  mocked.getSchema.mockResolvedValue({
    sources: [
      { name: "files", kind: "file", status: "ok", tables: [{ name: "orders", columns: [] }] },
      { name: "combined", kind: "combined", status: "ok", tables: [{ name: "orders_targets", columns: [] }] },
    ],
  });
  mocked.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  renderPalette();
  await open();
  await user.type(search(), "orders");
  const option = await screen.findByRole("option", { name: "Open orders + targets" });
  expect(screen.queryByRole("option", { name: /orders_targets/ })).not.toBeInTheDocument();
  expect(screen.getByText("Combined")).toBeInTheDocument();
  await user.click(option);
  expect(store.getWorkspace("W1").inspector).toEqual({ source: "combined", table: "orders_targets" });
});

test("Open Data map switches to the Data tab", SLOW, async () => {
  renderPalette();
  await open();
  await user.type(search(), "data map");
  await user.click(await screen.findByRole("option", { name: "Open Data map" }));
  expect(store.getWorkspace("W1").view).toBe("data");
});

test("Refresh all snapshots refreshes on the server and says so", SLOW, async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  mocked.refreshSnapshots.mockResolvedValue({ datasets: [DATASET] });
  renderPalette();
  await open();
  await user.type(search(), "refresh all");
  await user.click(await screen.findByRole("option", { name: "Refresh all snapshots" }));
  await waitFor(() => expect(mocked.refreshSnapshots).toHaveBeenCalledWith("W1"));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Refreshed all snapshots"));
});

test("a failed snapshot refresh says so in a toast", SLOW, async () => {
  mocked.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  mocked.refreshSnapshots.mockRejectedValue(new Error("Database unavailable."));
  renderPalette();
  await open();
  await user.type(search(), "refresh all");
  await user.click(await screen.findByRole("option", { name: "Refresh all snapshots" }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't refresh: Database unavailable."));
});

test("a snapshot refresh that couldn't pull says which snapshot is still shown", SLOW, async () => {
  const taken = new Date();
  taken.setHours(14, 14, 0, 0);
  const failed = { key: "k", source: "db", table: "orders", taken_at: taken.toISOString(), rows: 1, truncated: false, total_rows: 1, error: "Database unavailable." };
  mocked.listDatasets.mockResolvedValue({ datasets: [DATASET] });
  mocked.refreshSnapshots.mockResolvedValue({ datasets: [{ ...DATASET, snapshots: [failed] }] });
  renderPalette();
  await open();
  await user.type(search(), "refresh all");
  await user.click(await screen.findByRole("option", { name: "Refresh all snapshots" }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't refresh: Database unavailable. Showing the snapshot from 2:14 pm."));
  expect(toast).not.toHaveBeenCalledWith("Refreshed all snapshots");
});
