import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import type { Workspace } from "./api/types";
import App from "./App";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "./state/workspaces";

vi.mock("./api/client", () => ({
  api: {
    getConfig: vi.fn(),
    listWorkspaces: vi.fn(),
    createWorkspace: vi.fn(),
    updateWorkspace: vi.fn(),
    duplicateWorkspace: vi.fn(),
    deleteWorkspace: vi.fn(),
    getSchema: vi.fn(),
    getInsights: vi.fn(),
    models: vi.fn(),
    allModels: vi.fn(),
    credentials: vi.fn(),
  },
}));

// Stub views so the real lazy views (and Plotly) never load in jsdom.
vi.mock("./shell/views", async (importOriginal) => {
  const real = await importOriginal<typeof import("./shell/views")>();
  return {
    ...real,
    // Every view needs a stub: the shell preloads each one shortly after it mounts.
    DEFAULT_VIEWS: Object.fromEntries(
      real.VIEW_ORDER.map((v) => [v, () => <p>{real.VIEW_LABEL[v]} content</p>]),
    ) as unknown as typeof real.DEFAULT_VIEWS,
  };
});

import { api } from "./api/client";
const mocked = vi.mocked(api);
const RADIX = { timeout: 15_000 };

const ws = (id: string, name: string): Workspace => ({
  id,
  name,
  created_at: "2026-11-20T10:00:00Z",
  updated_at: "2026-11-20T10:00:00Z",
  model_key: null,
});

let user: ReturnType<typeof userEvent.setup>;
let store: WorkspaceStore;

beforeAll(() => {
  Element.prototype.scrollIntoView ??= () => {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
});

beforeEach(() => {
  user = userEvent.setup();
  localStorage.clear();
  mocked.getConfig.mockResolvedValue({ public: false });
  mocked.listWorkspaces.mockResolvedValue({ workspaces: [ws("W1", "Retail"), ws("W2", "Churn")] });
  mocked.getSchema.mockResolvedValue({ sources: [] });
  mocked.getInsights.mockResolvedValue({ insights: [] });
  mocked.models.mockResolvedValue({ default: "opus", choices: [] });
  mocked.allModels.mockResolvedValue({ models: [] });
  mocked.deleteWorkspace.mockResolvedValue(undefined);
});

afterEach(() => vi.clearAllMocks());

function renderApp() {
  store = createWorkspaceStore();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <App />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

async function deleteActive() {
  await user.click(await screen.findByRole("button", { name: /workspace menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
  const dialog = await screen.findByRole("dialog", { name: "Delete “Retail”?" });
  await user.click(within(dialog).getByRole("button", { name: "Delete" }));
}

test("deleting the active workspace keeps the shell mounted and opens the next one", RADIX, async () => {
  renderApp();
  await screen.findByRole("navigation", { name: "Sidebar" });
  const seen: (string | null)[] = [];
  store.subscribe(() => seen.push(store.getState().activeId));
  mocked.listWorkspaces.mockResolvedValue({ workspaces: [ws("W2", "Churn")] });
  await deleteActive();
  await waitFor(() => expect(store.getState().activeId).toBe("W2"));
  expect(seen).not.toContain(null);
  expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
  expect(store.getState().workspaces.W1).toBeUndefined();
});

test("a failed follow-up after deleting shows an error with Retry, and Retry recovers", RADIX, async () => {
  renderApp();
  await screen.findByRole("navigation", { name: "Sidebar" });
  mocked.listWorkspaces.mockRejectedValue(new Error("Request failed (502)."));
  await deleteActive();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Request failed (502).");
  expect(mocked.deleteWorkspace).toHaveBeenCalledWith("W1");

  mocked.listWorkspaces.mockResolvedValue({ workspaces: [ws("W2", "Churn")] });
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(store.getState().activeId).toBe("W2"));
  expect(await screen.findByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
});

test("a failed first load offers Retry", RADIX, async () => {
  mocked.listWorkspaces.mockRejectedValueOnce(new Error("Failed to fetch"));
  renderApp();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Failed to fetch");
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(store.getState().activeId).toBe("W1"));
});

test("while config is loading, no local-only UI renders", RADIX, async () => {
  mocked.getConfig.mockReturnValue(new Promise(() => {}));
  renderApp();
  await waitFor(() => expect(mocked.listWorkspaces).toHaveBeenCalled());
  await waitFor(() => expect(store.getState().activeId).toBe("W1"));
  expect(screen.queryByRole("navigation", { name: "Sidebar" })).not.toBeInTheDocument();
  expect(screen.queryByText("Connect a database")).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
});

test("a config failure shows the error with Retry, not local-mode UI", RADIX, async () => {
  mocked.getConfig.mockRejectedValueOnce(new Error("Config unreachable"));
  renderApp();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Config unreachable");
  expect(screen.queryByRole("navigation", { name: "Sidebar" })).not.toBeInTheDocument();
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
});
