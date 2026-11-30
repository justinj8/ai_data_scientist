import type { AgentEvent, QuestionRecord } from "../../api/types";

/** One question and its answer. Task 15 grows this with steps, verification and usage. */
export type Turn = {
  id: string;
  question: string;
  status: "running" | "done" | "error";
  /** Streamed text not yet committed as a plan, note or answer. */
  provisional: string;
  answer?: string;
  record?: QuestionRecord;
};

export type ThreadState = { turns: Turn[] };

export type ThreadAction =
  | { type: "ask"; question: string }
  | { type: "event"; event: AgentEvent }
  | { type: "hydrate"; questions: QuestionRecord[] };

export const emptyThread: ThreadState = { turns: [] };

let counter = 0;
const localId = () => `local-${Date.now().toString(36)}-${(counter++).toString(36)}`;

function updateLast(s: ThreadState, fn: (t: Turn) => Turn): ThreadState {
  if (s.turns.length === 0) return s;
  const turns = s.turns.slice();
  turns[turns.length - 1] = fn(turns[turns.length - 1]);
  return { turns };
}

export function threadReducer(s: ThreadState, a: ThreadAction): ThreadState {
  switch (a.type) {
    case "ask":
      return {
        turns: [...s.turns, { id: localId(), question: a.question, status: "running", provisional: "" }],
      };
    case "hydrate": {
      // Merge: saved turns go first; turns already present (by id) and live local turns are kept in order.
      const have = new Set(s.turns.map((t) => t.id));
      const history = a.questions
        .filter((r) => !have.has(r.id))
        .map((r) => ({
          id: r.id,
          question: r.question,
          status: "done" as const,
          provisional: "",
          answer: r.answer,
          record: r,
        }));
      return history.length === 0 ? s : { turns: [...history, ...s.turns] };
    }
    case "event":
      switch (a.event.type) {
        case "text_delta": {
          const text = a.event.text;
          return updateLast(s, (t) => ({ ...t, provisional: t.provisional + text }));
        }
        default:
          // The remaining event types are folded in by Task 15.
          return s;
      }
  }
}
