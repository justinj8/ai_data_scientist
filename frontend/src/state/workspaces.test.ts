import { beforeEach, describe, expect, test, vi } from "vitest";
import { createWorkspaceStore, readLastWorkspace, writeLastWorkspace } from "./workspaces";

describe("workspace store", () => {
  test("workspace switch keeps streams separate", () => {
    const s = createWorkspaceStore();
    s.setActive("A");
    s.dispatch("A", { type: "ask", question: "q" });
    s.setActive("B");
    s.dispatch("A", { type: "event", event: { type: "text_delta", text: "hello" } });
    expect(s.getWorkspace("B").thread.turns).toHaveLength(0);
    expect(s.getWorkspace("A").thread.turns[0].provisional).toBe("hello");
  });

  test("hydrate does not clobber a live thread", () => {
    const s = createWorkspaceStore();
    s.dispatch("A", { type: "ask", question: "q" });
    s.dispatch("A", { type: "stream", controller: new AbortController() });
    s.dispatch("A", { type: "hydrate", questions: [] });
    expect(s.getWorkspace("A").thread.turns).toHaveLength(1);
  });

  test("hydrate runs once", () => {
    const s = createWorkspaceStore();
    const q = { id: "1", question: "a", model_id: "m", steps: [], answer: "x" };
    s.dispatch("A", { type: "hydrate", questions: [q] });
    expect(s.getWorkspace("A").hydrated).toBe(true);
    expect(s.getWorkspace("A").thread.turns).toHaveLength(1);
    s.dispatch("A", { type: "hydrate", questions: [] });
    expect(s.getWorkspace("A").thread.turns).toHaveLength(1);
  });

  test("ask then hydrate puts history before the local turn", () => {
    const s = createWorkspaceStore();
    const q = { id: "1", question: "old", model_id: "m", steps: [], answer: "x" };
    s.dispatch("A", { type: "ask", question: "new" });
    s.dispatch("A", { type: "hydrate", questions: [q] });
    expect(s.getWorkspace("A").thread.turns.map((t) => t.question)).toEqual(["old", "new"]);
    expect(s.getWorkspace("A").hydrated).toBe(true);
  });

  test("hydrate twice does not duplicate", () => {
    const s = createWorkspaceStore();
    const q = { id: "1", question: "old", model_id: "m", steps: [], answer: "x" };
    s.dispatch("A", { type: "ask", question: "new" });
    s.dispatch("A", { type: "hydrate", questions: [q] });
    s.dispatch("A", { type: "hydrate", questions: [q] });
    expect(s.getWorkspace("A").thread.turns).toHaveLength(2);
  });

  test("a no-op event does not notify", () => {
    const s = createWorkspaceStore();
    s.dispatch("A", { type: "ask", question: "q" });
    const fn = vi.fn();
    s.subscribe(fn);
    s.dispatch("A", { type: "event", event: { type: "usage", usage: { input_tokens: 1, output_tokens: 1, billed_to: "x" }, model_id: "m" } });
    expect(fn).not.toHaveBeenCalled();
  });

  test("setActive remembers the workspace", () => {
    localStorage.clear();
    const s = createWorkspaceStore();
    s.setActive("W9");
    expect(readLastWorkspace()).toBe("W9");
  });

  test("view is remembered per workspace", () => {
    const s = createWorkspaceStore();
    s.dispatch("A", { type: "view", view: "board" });
    expect(s.getWorkspace("A").view).toBe("board");
    expect(s.getWorkspace("B").view).toBe("briefing");
  });

  test("inspect, focus and stream actions", () => {
    const s = createWorkspaceStore();
    const c = new AbortController();
    s.dispatch("A", { type: "inspect", target: { source: "files", table: "orders" } });
    s.dispatch("A", { type: "focus", insightId: "i1" });
    s.dispatch("A", { type: "stream", controller: c });
    expect(s.getWorkspace("A").inspector).toEqual({ source: "files", table: "orders" });
    expect(s.getWorkspace("A").focusInsight).toBe("i1");
    expect(s.getWorkspace("A").streaming).toBe(c);
    s.dispatch("A", { type: "stream", controller: null });
    expect(s.getWorkspace("A").streaming).toBeNull();
  });

  test("draft keeps each workspace's unsent question", () => {
    const s = createWorkspaceStore();
    expect(s.getWorkspace("A").draft).toBe("");
    s.dispatch("A", { type: "draft", text: "Which region" });
    expect(s.getWorkspace("A").draft).toBe("Which region");
    expect(s.getWorkspace("B").draft).toBe("");
    const before = s.getState();
    s.dispatch("A", { type: "draft", text: "Which region" });
    expect(s.getState()).toBe(before);
  });

  test("prefill holds a draft for the Ask composer until cleared", () => {
    const s = createWorkspaceStore();
    expect(s.getWorkspace("A").prefill).toBeNull();
    s.dispatch("A", { type: "prefill", text: "Tell me more about: X" });
    expect(s.getWorkspace("A").prefill).toBe("Tell me more about: X");
    expect(s.getWorkspace("B").prefill).toBeNull();
    s.dispatch("A", { type: "prefill", text: null });
    expect(s.getWorkspace("A").prefill).toBeNull();
  });

  test("subscribers are notified and state identity changes", () => {
    const s = createWorkspaceStore();
    const fn = vi.fn();
    const off = s.subscribe(fn);
    const before = s.getState();
    s.dispatch("A", { type: "view", view: "ask" });
    expect(fn).toHaveBeenCalledTimes(1);
    expect(s.getState()).not.toBe(before);
    off();
    s.dispatch("A", { type: "view", view: "board" });
    expect(fn).toHaveBeenCalledTimes(1);
  });

  test("remove aborts the stream, drops the state and clears the active id", () => {
    const s = createWorkspaceStore();
    const c = new AbortController();
    s.setActive("A");
    s.dispatch("A", { type: "view", view: "board" });
    s.dispatch("A", { type: "stream", controller: c });
    s.remove("A");
    expect(c.signal.aborted).toBe(true);
    expect(s.getState().workspaces.A).toBeUndefined();
    expect(s.getState().activeId).toBeNull();
    expect(s.getWorkspace("A").view).toBe("briefing");
  });

  test("remove leaves another active workspace alone", () => {
    const s = createWorkspaceStore();
    s.dispatch("A", { type: "view", view: "ask" });
    s.setActive("B");
    s.remove("A");
    expect(s.getState().activeId).toBe("B");
    const fn = vi.fn();
    s.subscribe(fn);
    s.remove("unknown");
    expect(fn).not.toHaveBeenCalled();
  });

  test("setActive tracks the active workspace", () => {
    const s = createWorkspaceStore();
    expect(s.getState().activeId).toBeNull();
    s.setActive("A");
    expect(s.getState().activeId).toBe("A");
  });
});

describe("lastWorkspace", () => {
  beforeEach(() => localStorage.clear());

  test("round-trips through localStorage", () => {
    expect(readLastWorkspace()).toBeNull();
    writeLastWorkspace("w1");
    expect(localStorage.getItem("adsci.lastWorkspace")).toBe("w1");
    expect(readLastWorkspace()).toBe("w1");
  });

  test("survives storage that throws", () => {
    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readLastWorkspace()).toBeNull();
    expect(() => writeLastWorkspace("w")).not.toThrow();
    spy.mockRestore();
    set.mockRestore();
  });
});
