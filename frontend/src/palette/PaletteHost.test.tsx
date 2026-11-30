import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { createWorkspaceStore, WorkspaceStoreProvider } from "../state/workspaces";
import { openPalette } from "./openPalette";
import { PaletteHost } from "./PaletteHost";

vi.mock("../api/client", () => ({
  api: {
    listWorkspaces: vi.fn().mockResolvedValue({ workspaces: [] }),
    getSchema: vi.fn().mockResolvedValue({ sources: [] }),
    models: vi.fn().mockResolvedValue({ default: "opus", choices: [] }),
    allModels: vi.fn().mockResolvedValue({ models: [] }),
  },
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

const SLOW = { timeout: 15_000 };

beforeEach(() => localStorage.clear());

function renderHost() {
  const store = createWorkspaceStore();
  store.setActive("W1");
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <input aria-label="Outside field" />
        <PaletteHost wid="W1" onOpenSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

test("the first open request is claimed, loads the palette and opens it", SLOW, async () => {
  renderHost();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  let claimed = false;
  act(() => {
    claimed = openPalette();
  });
  expect(claimed).toBe(true); // a caller (the ask bar) must not fall back while the chunk loads
  expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Search commands" })).toHaveFocus();
});

test("Escape hands focus back to where it was, and the next request reopens the palette", SLOW, async () => {
  const user = userEvent.setup();
  renderHost();
  const field = screen.getByRole("textbox", { name: "Outside field" });
  field.focus();
  act(() => void openPalette());
  await screen.findByRole("dialog", { name: "Command palette" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(field).toHaveFocus();

  act(() => void openPalette());
  expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
});
