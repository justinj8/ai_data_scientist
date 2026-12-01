import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { SourceOut } from "../../api/types";
import { ConnectionDialog } from "./ConnectionDialog";

vi.mock("../../api/client", () => ({
  api: { testConnection: vi.fn(), addConnection: vi.fn(), reconnectSource: vi.fn() },
}));

import { api } from "../../api/client";
const mocked = vi.mocked(api);

const RADIX = { timeout: 15_000 };
const PG: SourceOut = { name: "pg", kind: "database", dialect: "postgresql", status: "unavailable", error: "password authentication failed", tables: [] };

let user: ReturnType<typeof userEvent.setup>;
beforeEach(() => {
  user = userEvent.setup();
});
afterEach(() => vi.clearAllMocks());

function renderDialog(props: Partial<Parameters<typeof ConnectionDialog>[0]> = {}) {
  const onClose = vi.fn();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <ConnectionDialog open onClose={onClose} sessionId="W1" taken={[]} {...props} />
    </QueryClientProvider>,
  );
  return { onClose };
}

test("connect is a sheet that tests and adds a database with the shared form logic", RADIX, async () => {
  mocked.testConnection.mockResolvedValue({ ok: true, error: null });
  mocked.addConnection.mockResolvedValue({ name: "analytics", tables: [] });
  const { onClose } = renderDialog();
  const sheet = screen.getByRole("dialog", { name: "Connect a database" });
  expect(within(sheet).getByRole("button", { name: "PostgreSQL" })).toHaveAttribute("aria-pressed", "true");
  await user.type(within(sheet).getByLabelText("Host"), "db.local");
  await user.type(within(sheet).getByLabelText("Database"), "analytics");
  await user.click(within(sheet).getByRole("button", { name: "Test connection" }));
  expect(await within(sheet).findByText("Connection works.")).toBeInTheDocument();
  expect(mocked.testConnection).toHaveBeenCalledWith(expect.objectContaining({ engine: "postgresql", host: "db.local", database: "analytics" }));
  await user.click(within(sheet).getByRole("button", { name: "Connect" }));
  await waitFor(() => expect(mocked.addConnection).toHaveBeenCalledWith("W1", expect.any(String), expect.objectContaining({ host: "db.local" })));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
});

test("reconnect mode shows the name and only a password field", RADIX, async () => {
  mocked.reconnectSource.mockResolvedValue({ name: "pg", tables: [] });
  const { onClose } = renderDialog({ reconnect: PG });
  const sheet = screen.getByRole("dialog", { name: "Reconnect pg" });
  expect(within(sheet).getByText("password authentication failed")).toBeInTheDocument();
  expect(within(sheet).getByLabelText("Name")).toHaveValue("pg");
  expect(within(sheet).getByLabelText("Name")).toHaveAttribute("readonly");
  expect(within(sheet).queryByLabelText("Host")).not.toBeInTheDocument();
  expect(within(sheet).queryByRole("button", { name: "PostgreSQL" })).not.toBeInTheDocument();
  await user.type(within(sheet).getByLabelText("Password"), "s3cret");
  await user.click(within(sheet).getByRole("button", { name: "Reconnect" }));
  await waitFor(() => expect(mocked.reconnectSource).toHaveBeenCalledWith("W1", "pg", "s3cret"));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
});

test("reconnect with an empty password retries the saved settings", RADIX, async () => {
  mocked.reconnectSource.mockRejectedValue(new Error("Still can't reach pg. Check that the server is running."));
  renderDialog({ reconnect: PG });
  const sheet = screen.getByRole("dialog", { name: "Reconnect pg" });
  await user.click(within(sheet).getByRole("button", { name: "Reconnect" }));
  await waitFor(() => expect(mocked.reconnectSource).toHaveBeenCalledWith("W1", "pg", undefined));
  expect(await within(sheet).findByRole("alert")).toHaveTextContent("Still can't reach pg.");
});

test("the connect sheet says truthfully where credentials are kept", () => {
  renderDialog();
  const sheet = screen.getByRole("dialog", { name: "Connect a database" });
  expect(within(sheet).getByText(/Saved encrypted on this machine so the workspace can reconnect\./)).toBeInTheDocument();
  expect(within(sheet).queryByText(/in memory/)).not.toBeInTheDocument();
});
