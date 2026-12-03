import { beforeEach, expect, test, vi } from "vitest";
import type { AgentEvent, QuestionRecord } from "../../api/types";
import { createWorkspaceStore, type WorkspaceStore } from "../../state/workspaces";
import { loadHistory, runAsk, stopAsk } from "./stream";

vi.mock("../../api/client", () => ({
  api: { streamAsk: vi.fn(), getQuestions: vi.fn() },
}));

import { api } from "../../api/client";
const mocked = vi.mocked(api);

type Emit = (e: AgentEvent) => void;

/** A stream the test drives by hand: `emit` sends events, `end` finishes it. */
function controllableStream() {
  const ctl: { emit: Emit; end: () => void; signal: AbortSignal | undefined } = {
    emit: () => {},
    end: () => {},
    signal: undefined,
  };
  mocked.streamAsk.mockImplementationOnce(
    (_wid, _q, _m, signal, onEvent) =>
      new Promise<void>((resolve, reject) => {
        ctl.emit = onEvent;
        ctl.end = resolve;
        ctl.signal = signal;
        signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      }),
  );
  return ctl;
}

const model = { id: "m", provider: "anthropic" as const, family: "opus", display_name: "M", supports_tools: true };
const rec = (id: string, question: string): QuestionRecord => ({ id, question, model_id: "m", steps: [], answer: "x" });

let store: WorkspaceStore;
beforeEach(() => {
  vi.clearAllMocks();
  store = createWorkspaceStore();
});

test("the stream dispatches to the workspace it started in", async () => {
  const s = controllableStream();
  mocked.getQuestions.mockResolvedValue({ questions: [] });
  store.setActive("A");
  const done = runAsk(store, "A", "q", "opus");
  store.setActive("B");
  s.emit({ type: "text_delta", text: "hi" });
  expect(store.getWorkspace("A").thread.turns[0].provisional).toBe("hi");
  expect(store.getWorkspace("B").thread.turns).toHaveLength(0);
  s.emit({ type: "done", question_id: "q1", answer: "hi", steps: 0 });
  s.end();
  await done;
  expect(store.getWorkspace("A").streaming).toBeNull();
});

test("a hydrate dropped while streaming is re-run after the stream ends (carry b)", async () => {
  const s = controllableStream();
  mocked.getQuestions.mockResolvedValue({ questions: [rec("q0", "old")] });
  const done = runAsk(store, "A", "new", "opus");
  // The view's first history fetch lands mid-stream and is dropped.
  store.dispatch("A", { type: "hydrate", questions: [rec("q0", "old")] });
  expect(store.getWorkspace("A").hydrated).toBe(false);
  s.emit({ type: "model", question_id: "q1", model, billed_to: "api_key" });
  s.emit({ type: "answer", text: "x", revised: false });
  s.emit({ type: "done", question_id: "q1", answer: "x", steps: 0 });
  mocked.getQuestions.mockResolvedValue({ questions: [rec("q0", "old"), rec("q1", "new")] });
  s.end();
  await done;
  await vi.waitFor(() => expect(store.getWorkspace("A").hydrated).toBe(true));
  expect(mocked.getQuestions).toHaveBeenCalledWith("A");
  // The saved copy of the just-asked question dedupes against the live turn (carry a).
  expect(store.getWorkspace("A").thread.turns.map((t) => t.question)).toEqual(["old", "new"]);
});

test("Stop aborts, frees the composer at once, and drops late events (carry c)", async () => {
  const first = controllableStream();
  mocked.getQuestions.mockResolvedValue({ questions: [] });
  const p1 = runAsk(store, "A", "first", "opus");
  first.emit({ type: "text_delta", text: "a" });
  stopAsk(store, "A");
  expect(first.signal?.aborted).toBe(true);
  expect(store.getWorkspace("A").streaming).toBeNull();
  expect(store.getWorkspace("A").thread.turns[0].status).toBe("stopped");

  const second = controllableStream();
  const p2 = runAsk(store, "A", "second", "opus");
  first.emit({ type: "text_delta", text: "late" });
  expect(store.getWorkspace("A").thread.turns[1].provisional).toBe("");
  second.emit({ type: "text_delta", text: "b" });
  expect(store.getWorkspace("A").thread.turns[1].provisional).toBe("b");
  second.emit({ type: "done", question_id: "q2", answer: "b", steps: 0 });
  second.end();
  await Promise.all([p1, p2]);
  expect(store.getWorkspace("A").thread.turns[0].status).toBe("stopped");
});

test("a stream that closes early reports an error", async () => {
  const s = controllableStream();
  mocked.getQuestions.mockResolvedValue({ questions: [] });
  const p = runAsk(store, "A", "q", "opus");
  s.end();
  await p;
  const t = store.getWorkspace("A").thread.turns[0];
  expect(t.status).toBe("error");
  expect(t.error?.message).toMatch(/closed before the answer finished/);
});

test("a deleted workspace is not brought back by its stream", async () => {
  controllableStream();
  mocked.getQuestions.mockResolvedValue({ questions: [] });
  const p = runAsk(store, "A", "q", "opus");
  store.remove("A");
  await p;
  expect("A" in store.getState().workspaces).toBe(false);
});

test("loadHistory hydrates once and reports failures", async () => {
  mocked.getQuestions.mockRejectedValueOnce(new Error("offline"));
  expect(await loadHistory(store, "A")).toBe(false);
  mocked.getQuestions.mockResolvedValueOnce({ questions: [rec("q0", "old")] });
  expect(await loadHistory(store, "A")).toBe(true);
  expect(store.getWorkspace("A").thread.turns).toHaveLength(1);
  await loadHistory(store, "A");
  expect(mocked.getQuestions).toHaveBeenCalledTimes(2);
});
