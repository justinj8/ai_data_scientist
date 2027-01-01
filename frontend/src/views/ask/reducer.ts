import type { AgentEvent, AskMode, Investigation, QuestionRecord, UIBlock, UserAction } from "../../api/types";

export type StepOutput = { blocks: UIBlock[]; is_error: boolean; duration_s: number };

export type Step = {
  step_id: string;
  tool: string;
  purpose?: string | null;
  code?: string | null;
  language?: string | null;
  output?: StepOutput;
  /** How many notes came before this step, so "How I got this" can interleave them in order. */
  notesBefore: number;
  /** Investigate mode: the branch it ran in ("scope", "H1"…, "report"). */
  hypothesis_id?: string | null;
};

export type Verification = NonNullable<QuestionRecord["verification"]>;
export type TurnStatus = "running" | "done" | "error" | "stopped";

/** One question and its answer. */
export type Turn = {
  /** Stable local key: the stream binds its events to it and React keys on it. */
  key: string;
  /** The question's id: local until the `model` event brings the server's id, which hydrate dedupes on. */
  id: string;
  question: string;
  status: TurnStatus;
  /** Text streamed in the current model turn, not yet committed as a plan, note or answer. */
  provisional: string;
  /** Set by `answer_start`: the provisional text is this turn's answer. */
  final: boolean;
  answer: string | null;
  revised: boolean;
  plan: string | null;
  notes: string[];
  steps: Step[];
  verification: Verification | null;
  error: { message: string; action: UserAction } | null;
  startedAt: number;
  durationS: number | null;
  model: string | null;
  /** "investigate": scoped, tested hypothesis by hypothesis, then answered with a ranked report. */
  mode: AskMode;
  investigation: Investigation | null;
};

export type ThreadState = { turns: Turn[] };

export type ThreadAction =
  | { type: "ask"; question: string; key?: string; mode?: AskMode }
  /** `turn` binds the event to one turn's key; without it the event goes to the last turn. */
  | { type: "event"; event: AgentEvent; turn?: string }
  | { type: "stopped"; turn: string }
  | { type: "hydrate"; questions: QuestionRecord[] }
  /**
   * Saved answers fetched after a stream dropped: each turn that failed or was cut off, and the live turn `turn`,
   * becomes its saved record when the server has one. The live turn matches by id, or by its question when the
   * stream dropped before the server's id arrived.
   */
  | { type: "recover"; questions: QuestionRecord[]; turn?: string };

export const emptyThread: ThreadState = { turns: [] };

let counter = 0;
export const newTurnKey = () => `local-${Date.now().toString(36)}-${(counter++).toString(36)}`;

const elapsed = (t: Turn) => Math.round((Date.now() - t.startedAt) / 100) / 10;

/** Applies `fn` to the turn with `key` (or the last turn), returning the same state when nothing changes. */
function update(s: ThreadState, key: string | undefined, fn: (t: Turn) => Turn): ThreadState {
  const i = key === undefined ? s.turns.length - 1 : s.turns.findIndex((t) => t.key === key);
  if (i < 0) return s;
  const next = fn(s.turns[i]);
  if (next === s.turns[i]) return s;
  const turns = s.turns.slice();
  turns[i] = next;
  return { turns };
}

function fromRecord(r: QuestionRecord): Turn {
  return {
    key: r.id,
    id: r.id,
    question: r.question,
    status: "done",
    provisional: "",
    final: true,
    answer: r.answer,
    revised: false,
    plan: r.plan ?? null,
    notes: [],
    steps: r.steps.map((st) => ({
      step_id: st.step_id,
      tool: st.tool,
      purpose: st.purpose,
      code: st.code,
      language: st.language,
      output: { blocks: st.blocks, is_error: st.is_error, duration_s: 0 },
      notesBefore: 0,
      hypothesis_id: st.hypothesis_id ?? null,
    })),
    verification: r.verification ?? null,
    error: null,
    startedAt: 0,
    durationS: null,
    model: r.model_id,
    mode: r.mode ?? "ask",
    investigation: r.investigation ?? null,
  };
}

function applyEvent(t: Turn, e: AgentEvent): Turn {
  // A finished, failed or stopped turn takes no more events (e.g. late ones from an aborted stream).
  if (t.status !== "running") return t;
  switch (e.type) {
    case "model":
      return { ...t, id: e.question_id, model: e.model.id };
    case "text_delta":
      // After answer_start, new text means a new model turn (the verifier asked for a revision).
      return t.final ? { ...t, final: false, provisional: e.text } : { ...t, provisional: t.provisional + e.text };
    case "plan":
      return { ...t, plan: e.text, provisional: "" };
    case "note":
      return { ...t, notes: [...t.notes, e.text], provisional: "" };
    case "step_start":
      return {
        ...t,
        provisional: "",
        steps: [
          ...t.steps,
          {
            step_id: e.step_id,
            tool: e.tool,
            purpose: e.purpose,
            code: e.code,
            language: e.language,
            notesBefore: t.notes.length,
            hypothesis_id: e.hypothesis_id ?? null,
          },
        ],
      };
    case "step_output":
      return {
        ...t,
        steps: t.steps.map((st) =>
          st.step_id === e.step_id
            ? {
                ...st,
                code: e.code ?? st.code,
                language: e.language ?? st.language,
                output: { blocks: e.blocks, is_error: e.is_error, duration_s: e.duration_s },
              }
            : st,
        ),
      };
    case "investigation":
      return { ...t, provisional: "", investigation: { finding: e.finding, hypotheses: e.hypotheses } };
    case "hypothesis": {
      const inv = t.investigation;
      if (!inv) return t;
      const h = e.hypothesis;
      const known = inv.hypotheses.some((x) => x.id === h.id);
      const hypotheses = known ? inv.hypotheses.map((x) => (x.id === h.id ? h : x)) : [...inv.hypotheses, h];
      return { ...t, investigation: { ...inv, hypotheses } };
    }
    case "answer_start":
      return { ...t, final: true };
    case "answer":
      return { ...t, answer: e.text, revised: e.revised, provisional: "", verification: e.revised ? null : t.verification };
    case "verification":
      return { ...t, verification: { status: e.status, ungrounded: e.ungrounded, issues: e.issues, notes: e.notes } };
    case "usage":
      return t;
    case "done":
      return { ...t, status: "done", answer: t.answer ?? e.answer, provisional: "", durationS: elapsed(t) };
    case "error":
      return {
        ...t,
        status: "error",
        provisional: t.final ? t.provisional : "",
        error: { message: e.message, action: e.user_action },
        durationS: elapsed(t),
      };
  }
}

export function threadReducer(s: ThreadState, a: ThreadAction): ThreadState {
  switch (a.type) {
    case "ask": {
      const key = a.key ?? newTurnKey();
      const turn: Turn = {
        key,
        id: key,
        question: a.question,
        status: "running",
        provisional: "",
        final: false,
        answer: null,
        revised: false,
        plan: null,
        notes: [],
        steps: [],
        verification: null,
        error: null,
        startedAt: Date.now(),
        durationS: null,
        model: null,
        mode: a.mode ?? "ask",
        investigation: null,
      };
      return { turns: [...s.turns, turn] };
    }
    case "hydrate": {
      // Merge: saved turns go first; turns already present (by id) and live local turns keep their order.
      const have = new Set(s.turns.map((t) => t.id));
      const history = a.questions.filter((r) => !have.has(r.id)).map(fromRecord);
      return history.length === 0 ? s : { turns: [...history, ...s.turns] };
    }
    case "recover": {
      const ids = new Set(s.turns.map((t) => t.id));
      let changed = false;
      const turns = s.turns.map((t) => {
        const live = t.key === a.turn;
        if (!live && t.status !== "error" && t.status !== "stopped") return t;
        let r = a.questions.find((q) => q.id === t.id);
        if (!r && live && t.id === t.key) {
          const last = a.questions.at(-1); // the newest saved question, if it is this one
          if (last && last.question === t.question && !ids.has(last.id)) r = last;
        }
        if (!r) return t;
        changed = true;
        ids.add(r.id);
        return { ...fromRecord(r), key: t.key, startedAt: t.startedAt, durationS: t.durationS ?? elapsed(t) };
      });
      return changed ? { turns } : s;
    }
    case "stopped":
      return update(s, a.turn, (t) =>
        t.status === "running"
          ? { ...t, status: "stopped", provisional: t.final ? t.provisional : "", durationS: elapsed(t) }
          : t,
      );
    case "event":
      return update(s, a.turn, (t) => applyEvent(t, a.event));
  }
}
