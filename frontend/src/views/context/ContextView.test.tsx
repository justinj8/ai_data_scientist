import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import type { WorkspaceContext } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";
import ContextView from "./ContextView";

vi.mock("../../api/client", () => ({
  api: {
    getContext: vi.fn(),
    saveContext: vi.fn(),
    getSchema: vi.fn(),
    draftColumns: vi.fn(),
    removeVerified: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

import { api } from "../../api/client";
const mocked = vi.mocked(api);
const WID = "W1";

const EMPTY: WorkspaceContext = { about: "", rules: [], metrics: [], columns: [], verified: [] };
const SCHEMA = {
  sources: [
    {
      name: "files",
      kind: "file" as const,
      status: "ok" as const,
      tables: [{ name: "orders", columns: [{ name: "order_id", dtype: "BIGINT" }, { name: "region", dtype: "VARCHAR" }] }],
    },
  ],
};

let store: WorkspaceStore;
function renderView() {
  store = createWorkspaceStore();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <ContextView wid={WID} openSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

test("typing in About saves after a pause", async () => {
  mocked.getContext.mockResolvedValue(EMPTY);
  mocked.getSchema.mockResolvedValue(SCHEMA as never);
  mocked.saveContext.mockImplementation(async (_w, edit) => ({ ...EMPTY, ...edit }));
  const user = userEvent.setup();
  renderView();
  await user.type(await screen.findByLabelText("About the business", { selector: "textarea" }), "A shop.");
  await waitFor(() => expect(mocked.saveContext).toHaveBeenCalled(), { timeout: 3000 });
  expect(mocked.saveContext.mock.calls.at(-1)?.[1].about).toBe("A shop.");
  expect(await screen.findByText("All changes saved")).toBeTruthy();
});

test("an unfinished metric is not sent, and duplicate names block saving", async () => {
  mocked.getContext.mockResolvedValue(EMPTY);
  mocked.getSchema.mockResolvedValue(SCHEMA as never);
  mocked.saveContext.mockImplementation(async (_w, edit) => ({ ...EMPTY, ...edit }));
  const user = userEvent.setup();
  renderView();
  await user.click(await screen.findByRole("button", { name: "Add metric" }));
  await user.type(screen.getByLabelText("Name"), "Revenue");
  expect(screen.getByText("A metric is saved once it has a name and a definition.")).toBeTruthy();
  await user.type(screen.getByLabelText("Definition"), "Sum of revenue.");
  await waitFor(() => expect(mocked.saveContext.mock.calls.at(-1)?.[1].metrics).toHaveLength(1), { timeout: 3000 });
  await user.click(screen.getByRole("button", { name: "Add metric" }));
  const names = screen.getAllByLabelText("Name");
  const defs = screen.getAllByLabelText("Definition");
  await user.type(names[1], "revenue");
  await user.type(defs[1], "Another.");
  expect(await screen.findByText('Two metrics are named "revenue". Rename one to save.')).toBeTruthy();
});

test("Draft from data fills empty column notes only", async () => {
  mocked.getContext.mockResolvedValue({
    ...EMPTY,
    columns: [{ source: "files", table: "orders", column: "region", description: "Sales region." }],
  });
  mocked.getSchema.mockResolvedValue(SCHEMA as never);
  mocked.saveContext.mockImplementation(async (_w, edit) => ({ ...EMPTY, ...edit }));
  mocked.draftColumns.mockResolvedValue({
    source: "files",
    table: "orders",
    columns: { order_id: "Identifier (unique per row).", region: "Category, 4 values." },
    sampled: false,
  });
  const user = userEvent.setup();
  renderView();
  await user.click(await screen.findByRole("button", { name: "Draft from data" }));
  expect(await screen.findByDisplayValue("Identifier (unique per row).")).toBeTruthy();
  expect(screen.getByDisplayValue("Sales region.")).toBeTruthy();
  expect(mocked.draftColumns).toHaveBeenCalledWith(WID, "files", "orders");
});

test("verified answers list and Ask again prefills the composer", async () => {
  mocked.getContext.mockResolvedValue({
    ...EMPTY,
    verified: [{ id: "v1", question: "Revenue by region?", answer: "West led.", queries: [{ sql: "select 1" }], created_at: "2026-12-31T10:00:00Z" }],
  });
  mocked.getSchema.mockResolvedValue(SCHEMA as never);
  const user = userEvent.setup();
  renderView();
  expect(await screen.findByText("Revenue by region?")).toBeTruthy();
  expect(screen.getByText(/1 query kept/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Ask again" }));
  expect(store.getWorkspace(WID).view).toBe("ask");
});
