import { api } from "../../api/client";
import { StreamIdleError, WorkspaceBusyError } from "../../api/sse";
import type { AgentEvent, AskMode } from "../../api/types";
import type { WorkspaceStore } from "../../state/workspaces";
import { newTurnKey } from "./reducer";

const known = (store: WorkspaceStore, wid: string) => wid in store.getState().workspaces;

/** After a stream drops: how often to look for the saved answer, and for how long while the server still works. */
export const RECOVER_POLL_MS = 2_000;
export const RECOVER_FOR_MS = 180_000;
/** A 409 (still answering, usually a question whose stream dropped) waits this long for it before giving up. */
export const BUSY_WAIT_MS = 60_000;

const CLOSED = "The connection closed before the answer finished. Try again.";
const LOST = "The connection was lost before the answer finished. Try again.";

/** Resolves after `ms`, or at once when `signal` aborts. */
function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const t = setTimeout(done, ms);
    function done() {
      clearTimeout(t);
      signal.removeEventListener("abort", done);
      resolve();
    }
    signal.addEventListener("abort", done);
  });
}

const loading = new WeakMap<WorkspaceStore, Map<string, Promise<boolean>>>();

/**
 * Loads a workspace's saved questions into its thread, once. Resolves false when the fetch failed (a later
 * call retries). The store drops a hydrate that lands mid-stream; `runAsk` calls this again when it ends.
 */
export function loadHistory(store: WorkspaceStore, wid: string): Promise<boolean> {
  if (store.getWorkspace(wid).hydrated) return Promise.resolve(true);
  let byWid = loading.get(store);
  if (!byWid) loading.set(store, (byWid = new Map()));
  const pending = byWid.get(wid);
  if (pending) return pending;
  const existed = known(store, wid);
  const p = api
    .getQuestions(wid)
    .then(({ questions }) => {
      // A workspace deleted meanwhile stays deleted.
      if (!existed || known(store, wid)) store.dispatch(wid, { type: "hydrate", questions });
      return true;
    })
    .catch(() => false)
    .finally(() => byWid.delete(wid));
  byWid.set(wid, p);
  return p;
}

/**
 * Asks a question in workspace `wid` and streams the answer into it. The workspace and the new turn are
 * captured up front, so switching workspaces or asking again never sends events to the wrong place; events
 * that arrive after Stop (or after the workspace is deleted) are dropped.
 */
export async function runAsk(
  store: WorkspaceStore,
  wid: string,
  question: string,
  model: string | null,
  mode: AskMode = "ask",
): Promise<void> {
  const text = question.trim();
  if (!text || store.getWorkspace(wid).streaming) return;
  const turn = newTurnKey();
  const controller = new AbortController();
  const alive = () => known(store, wid);
  const settle = () => {
    if (alive() && store.getWorkspace(wid).streaming === controller) store.dispatch(wid, { type: "stream", controller: null });
  };
  const send = (event: AgentEvent) => {
    if (!controller.signal.aborted && alive()) store.dispatch(wid, { type: "event", event, turn });
  };

  store.dispatch(wid, { type: "ask", question: text, key: turn, ...(mode === "investigate" && { mode }) });
  store.dispatch(wid, { type: "stream", controller });
  // Stop frees the composer at once instead of waiting for the request to unwind.
  controller.signal.addEventListener("abort", () => {
    if (alive()) store.dispatch(wid, { type: "stopped", turn });
    settle();
  });

  const running = () => alive() && store.getWorkspace(wid).thread.turns.find((t) => t.key === turn)?.status === "running";

  /**
   * Polls the saved questions until this turn's answer is there (then shows it), or the server is no longer
   * answering, or `forMs` passes. True when the answer was recovered. Errors while polling (still offline) just
   * mean another try. Every saved record also fixes earlier turns whose stream dropped.
   */
  const recover = async (forMs: number): Promise<boolean> => {
    // Before the server's first event (its id for the question) it may never have started: look once, don't wait.
    const live = store.getWorkspace(wid).thread.turns.find((t) => t.key === turn);
    const until = live && live.id !== live.key ? Date.now() + forMs : 0;
    for (;;) {
      if (controller.signal.aborted || !alive()) return false;
      try {
        const { questions, busy } = await api.getQuestions(wid);
        if (controller.signal.aborted || !alive()) return false;
        store.dispatch(wid, { type: "recover", questions, turn });
        if (!running()) return true;
        if (!busy) return false;
      } catch {
        /* still unreachable: try again */
      }
      if (Date.now() >= until) return false;
      await pause(RECOVER_POLL_MS, controller.signal);
    }
  };

  /** Waits out a 409 (see `recover`), then asks once more. */
  const ask = async (): Promise<void> => {
    try {
      await (mode === "investigate"
        ? api.streamAsk(wid, text, model, controller.signal, send, undefined, mode)
        : api.streamAsk(wid, text, model, controller.signal, send));
    } catch (e) {
      if (!(e instanceof WorkspaceBusyError)) throw e;
      const until = Date.now() + BUSY_WAIT_MS;
      for (;;) {
        await pause(RECOVER_POLL_MS, controller.signal);
        if (controller.signal.aborted || !alive()) return;
        const r = await api.getQuestions(wid).catch(() => null);
        if (r) store.dispatch(wid, { type: "recover", questions: r.questions });
        if (r && !r.busy) break;
        if (Date.now() >= until) throw e;
      }
      await (mode === "investigate"
        ? api.streamAsk(wid, text, model, controller.signal, send, undefined, mode)
        : api.streamAsk(wid, text, model, controller.signal, send));
    }
  };

  try {
    await ask();
    // Ended without "done" or "error": the answer may still be finishing, or saved, on the server.
    if (running() && !(await recover(RECOVER_FOR_MS))) send({ type: "error", message: CLOSED, user_action: "retry" });
  } catch (e) {
    if (e instanceof WorkspaceBusyError) {
      send({ type: "error", message: e.message, user_action: "retry" });
    } else if (controller.signal.aborted) {
      /* Stop: already marked stopped */
    } else if (await recover(RECOVER_FOR_MS)) {
      /* the saved answer is shown */
    } else {
      const reason = e instanceof StreamIdleError ? LOST : null;
      send({
        type: "error",
        message: reason ?? (e instanceof Error ? `Couldn't reach the backend: ${e.message}` : "Couldn't reach the backend."),
        user_action: "retry",
      });
    }
  } finally {
    settle();
    if (alive() && !store.getWorkspace(wid).hydrated) void loadHistory(store, wid);
  }
}

/** Stops the workspace's running question, if any. */
export function stopAsk(store: WorkspaceStore, wid: string): void {
  store.getWorkspace(wid).streaming?.abort();
}
