import { createContext, createElement, useContext, useState, useSyncExternalStore, type ReactNode } from "react";
import type { AgentEvent, AskMode, QuestionRecord } from "../api/types";
import { emptyThread, threadReducer, type ThreadState } from "../views/ask/reducer";

export type View = "briefing" | "dashboard" | "ask" | "board" | "data" | "context";
export type InspectTarget = { source: string; table: string };

export type WorkspaceState = {
  view: View;
  thread: ThreadState;
  hydrated: boolean;
  streaming: AbortController | null;
  inspector: InspectTarget | null;
  focusInsight: string | null;
  /**
   * A draft question for the Ask composer, set by "Ask a follow-up" on a briefing finding.
   * The composer (Task 15) puts it in its input and clears it with `{ type: "prefill", text: null }`.
   */
  prefill: string | null;
  /**
   * A question to send as soon as the Ask composer can (set by the palette's "Ask: …"). The composer sends it
   * through its own send path, focuses itself and clears it; while a question is running it becomes the draft.
   */
  queuedAsk: string | null;
  /** The Ask composer's unsent text, kept here so it survives switching views (the composer unmounts). */
  draft: string;
};

export type WorkspaceAction =
  | { type: "view"; view: View }
  /** `turn` binds the event to the turn with that key (see the Ask stream); without it, the last turn. */
  | { type: "event"; event: AgentEvent; turn?: string }
  | { type: "ask"; question: string; key?: string; mode?: AskMode }
  | { type: "stopped"; turn: string }
  | { type: "hydrate"; questions: QuestionRecord[] }
  /** Saved answers that replace turns whose stream dropped (see the thread reducer); allowed mid-stream. */
  | { type: "recover"; questions: QuestionRecord[]; turn?: string }
  | { type: "stream"; controller: AbortController | null }
  | { type: "inspect"; target: InspectTarget | null }
  | { type: "focus"; insightId: string | null }
  | { type: "prefill"; text: string | null }
  | { type: "queue-ask"; text: string | null }
  | { type: "draft"; text: string };

export type StoreState = {
  activeId: string | null;
  workspaces: Readonly<Record<string, WorkspaceState>>;
};

const INITIAL: WorkspaceState = {
  view: "briefing",
  thread: emptyThread,
  hydrated: false,
  streaming: null,
  inspector: null,
  focusInsight: null,
  prefill: null,
  queuedAsk: null,
  draft: "",
};

function reduce(w: WorkspaceState, a: WorkspaceAction): WorkspaceState {
  switch (a.type) {
    case "view":
      return w.view === a.view ? w : { ...w, view: a.view };
    case "event":
    case "recover":
    case "stopped": {
      const thread = threadReducer(w.thread, a);
      return thread === w.thread ? w : { ...w, thread };
    }
    case "ask":
      return { ...w, thread: threadReducer(w.thread, a) };
    case "hydrate":
      if (w.hydrated || w.streaming) return w;
      return { ...w, hydrated: true, thread: threadReducer(w.thread, a) };
    case "stream":
      return { ...w, streaming: a.controller };
    case "inspect":
      return { ...w, inspector: a.target };
    case "focus":
      return { ...w, focusInsight: a.insightId };
    case "prefill":
      return w.prefill === a.text ? w : { ...w, prefill: a.text };
    case "queue-ask":
      return w.queuedAsk === a.text ? w : { ...w, queuedAsk: a.text };
    case "draft":
      return w.draft === a.text ? w : { ...w, draft: a.text };
  }
}

export type WorkspaceStore = {
  getState: () => StoreState;
  subscribe: (fn: () => void) => () => void;
  setActive: (wid: string | null) => void;
  dispatch: (wid: string, action: WorkspaceAction) => void;
  /** Forget a deleted workspace: abort its stream, drop its state, and clear it if it was active. */
  remove: (wid: string) => void;
  getWorkspace: (wid: string) => WorkspaceState;
};

export function createWorkspaceStore(): WorkspaceStore {
  let state: StoreState = { activeId: null, workspaces: {} };
  const listeners = new Set<() => void>();
  const set = (next: StoreState) => {
    state = next;
    listeners.forEach((fn) => fn());
  };
  const getWorkspace = (wid: string) => state.workspaces[wid] ?? INITIAL;
  return {
    getState: () => state,
    subscribe(fn) {
      listeners.add(fn);
      return () => void listeners.delete(fn);
    },
    setActive(wid) {
      if (wid) writeLastWorkspace(wid);
      if (state.activeId !== wid) set({ ...state, activeId: wid });
    },
    dispatch(wid, action) {
      const cur = getWorkspace(wid);
      const next = reduce(cur, action);
      if (next === cur) return;
      set({ ...state, workspaces: { ...state.workspaces, [wid]: next } });
    },
    remove(wid) {
      const known = wid in state.workspaces;
      if (!known && state.activeId !== wid) return;
      state.workspaces[wid]?.streaming?.abort();
      const workspaces = { ...state.workspaces };
      delete workspaces[wid];
      set({ activeId: state.activeId === wid ? null : state.activeId, workspaces });
    },
    getWorkspace,
  };
}

const Ctx = createContext<WorkspaceStore | null>(null);

export function WorkspaceStoreProvider({ store, children }: { store?: WorkspaceStore; children: ReactNode }) {
  const [own] = useState(createWorkspaceStore);
  return createElement(Ctx.Provider, { value: store ?? own }, children);
}

/** The store itself, for dispatching and reading outside render. */
export function useWorkspaceStoreApi(): WorkspaceStore {
  const store = useContext(Ctx);
  if (!store) throw new Error("useWorkspaceStore must be used inside a WorkspaceStoreProvider.");
  return store;
}

/** Subscribe to a slice of the store. The selector must return a stable value (no fresh objects per call). */
export function useWorkspaceStore<T>(selector: (state: StoreState) => T): T {
  const store = useWorkspaceStoreApi();
  return useSyncExternalStore(
    store.subscribe,
    () => selector(store.getState()),
    () => selector(store.getState()),
  );
}

const LAST_KEY = "adsci.lastWorkspace";

export function readLastWorkspace(): string | null {
  try {
    return localStorage.getItem(LAST_KEY);
  } catch {
    return null;
  }
}

export function writeLastWorkspace(wid: string): void {
  try {
    localStorage.setItem(LAST_KEY, wid);
  } catch {
    /* storage unavailable */
  }
}
