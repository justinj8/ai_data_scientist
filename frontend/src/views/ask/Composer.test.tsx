import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";
import { Composer } from "./Composer";

const WID = "W1";
let store: WorkspaceStore;
let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  user = userEvent.setup();
  store = createWorkspaceStore();
});

function Harness({ running = false, onSend = vi.fn(), onStop = vi.fn() }: { running?: boolean; onSend?: (q: string) => void; onStop?: () => void }) {
  const [shown, setShown] = useState(true);
  return (
    <WorkspaceStoreProvider store={store}>
      <button type="button" onClick={() => setShown((v) => !v)}>
        Toggle
      </button>
      {shown && <Composer key={WID} wid={WID} running={running} placeholder="Ask" onSend={onSend} onStop={onStop} />}
    </WorkspaceStoreProvider>
  );
}

const box = () => screen.getByRole("textbox", { name: "Question" });

test("Escape stops a running question while the composer is focused", async () => {
  const onStop = vi.fn();
  render(<Harness running onStop={onStop} />);
  await user.click(box());
  await user.keyboard("{Escape}");
  expect(onStop).toHaveBeenCalledOnce();
});

test("Escape does nothing when no question is running", async () => {
  const onStop = vi.fn();
  render(<Harness onStop={onStop} />);
  await user.click(box());
  await user.keyboard("{Escape}");
  expect(onStop).not.toHaveBeenCalled();
});

test("ArrowUp in an empty composer recalls the last question of this workspace", async () => {
  store.dispatch(WID, { type: "ask", question: "First question" });
  store.dispatch(WID, { type: "ask", question: "Which region sells most?" });
  store.dispatch("OTHER", { type: "ask", question: "Not this one" });
  render(<Harness />);
  await user.click(box());
  await user.keyboard("{ArrowUp}");
  expect(box()).toHaveValue("Which region sells most?");
});

test("ArrowUp leaves a non-empty draft alone", async () => {
  store.dispatch(WID, { type: "ask", question: "Earlier" });
  render(<Harness />);
  await user.type(box(), "typing");
  await user.keyboard("{ArrowUp}");
  expect(box()).toHaveValue("typing");
});

test("the unsent draft survives the composer unmounting, and clears once sent", async () => {
  const onSend = vi.fn();
  render(<Harness onSend={onSend} />);
  await user.type(box(), "Half a thought");
  expect(store.getWorkspace(WID).draft).toBe("Half a thought");
  await user.click(screen.getByRole("button", { name: "Toggle" }));
  expect(screen.queryByRole("textbox", { name: "Question" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Toggle" }));
  expect(box()).toHaveValue("Half a thought");
  await user.type(box(), "{Enter}");
  expect(onSend).toHaveBeenCalledWith("Half a thought");
  expect(store.getWorkspace(WID).draft).toBe("");
});

test("Investigate sends the next question as an investigation, then switches itself off", async () => {
  const onSend = vi.fn();
  render(<Harness onSend={onSend} />);
  const toggle = screen.getByRole("button", { name: "Investigate" });
  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-pressed", "true");
  expect(box()).toHaveAttribute("placeholder", expect.stringMatching(/why something changed/));
  await user.type(box(), "Why did revenue fall?{Enter}");
  expect(onSend).toHaveBeenCalledWith("Why did revenue fall?", "investigate");
  expect(toggle).toHaveAttribute("aria-pressed", "false");
  await user.type(box(), "And orders?{Enter}");
  expect(onSend).toHaveBeenLastCalledWith("And orders?");
});
