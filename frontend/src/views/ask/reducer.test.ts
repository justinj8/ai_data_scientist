import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgentEvent, QuestionRecord } from "../../api/types";
import { emptyThread, threadReducer, type ThreadAction, type ThreadState, type Turn } from "./reducer";

const model = { id: "claude-opus-5-5", provider: "anthropic" as const, family: "opus", display_name: "Claude Opus 5.5", supports_tools: true };

const ask = (question: string, key?: string): ThreadAction => ({ type: "ask", question, key });
const delta = (text: string): AgentEvent => ({ type: "text_delta", text });

const THREAD_TYPES = new Set(["ask", "hydrate", "recover", "stopped", "event"]);
const isThreadAction = (a: ThreadAction | AgentEvent): a is ThreadAction => THREAD_TYPES.has(a.type);

/** Folds asks and bare agent events (applied to the last turn) into a thread. */
function run(...steps: (ThreadAction | AgentEvent)[]): ThreadState {
  return steps.reduce<ThreadState>(
    (s, a) => threadReducer(s, isThreadAction(a) ? a : { type: "event", event: a }),
    emptyThread,
  );
}
const last = (s: ThreadState): Turn => s.turns[s.turns.length - 1];

afterEach(() => {
  vi.useRealTimers();
});

describe("threadReducer", () => {
  test("text deltas append to the provisional text", () => {
    const s = run(ask("q"), delta("Hel"), delta("lo"));
    expect(last(s).provisional).toBe("Hello");
    expect(last(s).final).toBe(false);
  });

  test("tool turn text becomes a note and clears provisional", () => {
    const s = run(ask("q"), delta("Let me check"), { type: "note", text: "Let me check" });
    expect(last(s).provisional).toBe("");
    expect(last(s).notes).toEqual(["Let me check"]);
  });

  test("a plan is stored and clears provisional", () => {
    const s = run(ask("q"), delta("Plan: count"), { type: "plan", text: "Plan: count" });
    expect(last(s).plan).toBe("Plan: count");
    expect(last(s).provisional).toBe("");
  });

  test("answer_start marks streamed text final", () => {
    const s = run(ask("q"), delta("**The West.**\nBecause…"), { type: "answer_start" });
    expect(last(s).final).toBe(true);
    expect(last(s).provisional).toContain("The West");
  });

  test("revised answer replaces", () => {
    const s = run(ask("q"), { type: "answer", text: "a", revised: false }, { type: "answer", text: "b", revised: true });
    expect(last(s).answer).toBe("b");
    expect(last(s).revised).toBe(true);
  });

  test("a revision streams again after the first answer (two answer_starts)", () => {
    const s1 = run(
      ask("q"),
      delta("first"),
      { type: "answer_start" },
      { type: "answer", text: "first", revised: false },
      delta("sec"),
    );
    expect(last(s1).final).toBe(false);
    expect(last(s1).provisional).toBe("sec");
    expect(last(s1).answer).toBe("first");
    const s2 = run(
      ask("q"),
      delta("first"),
      { type: "answer_start" },
      { type: "answer", text: "first", revised: false },
      delta("second"),
      { type: "answer_start" },
      { type: "answer", text: "second", revised: true },
    );
    expect(last(s2).answer).toBe("second");
    expect(last(s2).provisional).toBe("");
  });

  test("steps start and fill in their output, remembering notes before them", () => {
    const s = run(
      ask("q"),
      { type: "note", text: "n1" },
      { type: "step_start", step_id: "s1", tool: "run_sql", purpose: "count", code: "select 1", language: "sql", args: {} },
      { type: "step_output", step_id: "s1", blocks: [{ type: "text", text: "1", format: "plain" }], is_error: false, duration_s: 0.2 },
    );
    expect(last(s).steps).toHaveLength(1);
    expect(last(s).steps[0].notesBefore).toBe(1);
    expect(last(s).steps[0].output?.duration_s).toBe(0.2);
    expect(last(s).steps[0].code).toBe("select 1");
  });

  test("verification, error and done", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-11-30T10:00:00Z"));
    let s = run(ask("q"), { type: "answer", text: "a", revised: false });
    s = threadReducer(s, { type: "event", event: { type: "verification", status: "verified", ungrounded: [], issues: [], notes: [] } });
    expect(last(s).verification?.status).toBe("verified");
    vi.setSystemTime(new Date("2026-11-30T10:00:04.2Z"));
    s = threadReducer(s, { type: "event", event: { type: "done", question_id: "q1", answer: "a", steps: 3 } });
    expect(last(s).status).toBe("done");
    expect(last(s).durationS).toBe(4.2);

    const e = run(ask("q"), { type: "error", message: "rate limit", user_action: "switch_model" });
    expect(last(e).status).toBe("error");
    expect(last(e).error).toEqual({ message: "rate limit", action: "switch_model" });
  });

  test("the model event adopts the server question id", () => {
    const s = run(ask("q", "k1"), { type: "model", question_id: "q1", model, billed_to: "api_key" });
    expect(last(s).id).toBe("q1");
    expect(last(s).key).toBe("k1");
    expect(last(s).model).toBe("claude-opus-5-5");
  });

  test("hydrate after a completed local ask does not duplicate it (carry a)", () => {
    let s = run(
      ask("new", "k1"),
      { type: "model", question_id: "q1", model, billed_to: "api_key" },
      { type: "answer", text: "x", revised: false },
      { type: "done", question_id: "q1", answer: "x", steps: 0 },
    );
    const old: QuestionRecord = { id: "q0", question: "old", model_id: "m", steps: [], answer: "y" };
    const saved: QuestionRecord = { id: "q1", question: "new", model_id: "m", steps: [], answer: "x" };
    s = threadReducer(s, { type: "hydrate", questions: [old, saved] });
    expect(s.turns.map((t) => t.question)).toEqual(["old", "new"]);
  });

  test("events bind to their own turn, not the last one (carry c)", () => {
    let s = run(ask("first", "k1"), ask("second", "k2"));
    s = threadReducer(s, { type: "event", turn: "k1", event: delta("late") });
    expect(s.turns[0].provisional).toBe("late");
    expect(s.turns[1].provisional).toBe("");
  });

  test("events for an unknown or stopped turn are ignored", () => {
    let s = run(ask("first", "k1"));
    const same = threadReducer(s, { type: "event", turn: "nope", event: delta("x") });
    expect(same).toBe(s);
    s = threadReducer(s, { type: "stopped", turn: "k1" });
    expect(last(s).status).toBe("stopped");
    expect(threadReducer(s, { type: "event", turn: "k1", event: delta("x") })).toBe(s);
  });

  test("hydrate builds finished turns from saved records", () => {
    const rec: QuestionRecord = {
      id: "q9",
      question: "Q?",
      model_id: "gpt-6.2-astra",
      plan: "Plan",
      answer: "**A.**\nBody",
      steps: [{ step_id: "s", tool: "run_sql", code: "select 1", language: "sql", blocks: [], is_error: false }],
      verification: { status: "warnings", ungrounded: ["31%"], issues: [], notes: [] },
    };
    const s = threadReducer(emptyThread, { type: "hydrate", questions: [rec] });
    const t = last(s);
    expect(t).toMatchObject({ id: "q9", status: "done", final: true, answer: "**A.**\nBody", plan: "Plan", durationS: null });
    expect(t.steps).toHaveLength(1);
    expect(t.verification?.ungrounded).toEqual(["31%"]);
  });
  test("recover replaces a dropped live turn and failed turns with their saved records, keeping keys", () => {
    let s = run(
      ask("first", "k1"),
      { type: "model", question_id: "q1", model, billed_to: "api_key" },
      { type: "error", message: "closed", user_action: "retry" },
      ask("second", "k2"),
      delta("par"),
    );
    const saved = (id: string, question: string): QuestionRecord => ({ id, question, model_id: "m", steps: [], answer: id });
    // The live turn never got the server's id: it matches the newest saved question when that is the same one.
    s = threadReducer(s, { type: "recover", questions: [saved("q1", "first"), saved("q2", "second")], turn: "k2" });
    expect(s.turns.map((t) => [t.key, t.id, t.status, t.answer])).toEqual([
      ["k1", "q1", "done", "q1"],
      ["k2", "q2", "done", "q2"],
    ]);
    expect(threadReducer(s, { type: "recover", questions: [saved("q1", "first")] })).toBe(s);
  });

  test("recover leaves a running turn alone unless it is the one recovering, and never guesses an older match", () => {
    const s = run(ask("same", "k1"), delta("x"));
    const older: QuestionRecord = { id: "q0", question: "same", model_id: "m", steps: [], answer: "old" };
    const other: QuestionRecord = { id: "q5", question: "other", model_id: "m", steps: [], answer: "o" };
    expect(threadReducer(s, { type: "recover", questions: [older] })).toBe(s);
    expect(threadReducer(s, { type: "recover", questions: [older, other], turn: "k1" })).toBe(s);
  });
});
