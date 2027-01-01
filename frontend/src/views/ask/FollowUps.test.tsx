import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import type { WorkspaceContext } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider } from "../../state/workspaces";
import { FollowUps } from "./FollowUps";
import type { Turn } from "./reducer";

vi.mock("../../api/client", () => ({
  api: { getContext: vi.fn(), verifyAnswer: vi.fn(), removeVerified: vi.fn(), createInsight: vi.fn() },
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

import { api } from "../../api/client";
const mocked = vi.mocked(api);

const EMPTY: WorkspaceContext = { about: "", rules: [], metrics: [], columns: [], verified: [] };
const turn = (id: string): Turn => ({
  key: "k", id, question: "Revenue by region?", status: "done", provisional: "", final: true, answer: "West led.",
  revised: false, plan: null, notes: [], steps: [], verification: null, error: null, startedAt: 0, durationS: 1, model: "m",
  mode: "ask", investigation: null,
});

function renderIt(id: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={createWorkspaceStore()}>
        <FollowUps wid="W1" turn={turn(id)} headline={null} chart={null} followUps={[]} disabled={false} onAsk={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

test("Mark verified saves the answer, then toggles back", async () => {
  mocked.getContext.mockResolvedValue(EMPTY);
  const saved = { ...EMPTY, verified: [{ id: "v1", question: "Revenue by region?", answer: "West led.", queries: [], question_id: "q1", created_at: "2026-12-31T00:00:00Z" }] };
  mocked.verifyAnswer.mockResolvedValue(saved);
  mocked.removeVerified.mockResolvedValue(EMPTY);
  const user = userEvent.setup();
  renderIt("q1");
  const button = await screen.findByRole("button", { name: "Mark verified" });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  expect(mocked.verifyAnswer).toHaveBeenCalledWith("W1", "q1");
  const on = await screen.findByRole("button", { name: "Verified" });
  expect(on).toHaveAttribute("aria-pressed", "true");
  await user.click(on);
  expect(mocked.removeVerified).toHaveBeenCalledWith("W1", "v1");
  expect(await screen.findByRole("button", { name: "Mark verified" })).toBeTruthy();
});

test("an answer not yet saved on the server has no Mark verified", () => {
  renderIt("local-1");
  expect(screen.queryByRole("button", { name: /verified/i })).toBeNull();
  expect(mocked.getContext).not.toHaveBeenCalled();
});
