import { api } from "../../api/client";
import type { AgentEvent } from "../../api/types";
import type { WorkspaceStore } from "../../state/workspaces";
import { newTurnKey } from "./reducer";

const known = (store: WorkspaceStore, wid: string) => wid in store.getState().workspaces;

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
export async function runAsk(store: WorkspaceStore, wid: string, question: string, model: string | null): Promise<void> {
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

  store.dispatch(wid, { type: "ask", question: text, key: turn });
  store.dispatch(wid, { type: "stream", controller });
  // Stop frees the composer at once instead of waiting for the request to unwind.
  controller.signal.addEventListener("abort", () => {
    if (alive()) store.dispatch(wid, { type: "stopped", turn });
    settle();
  });

  try {
    await api.streamAsk(wid, text, model, controller.signal, send);
    send({ type: "error", message: "The connection closed before the answer finished. Try again.", user_action: "retry" });
  } catch (e) {
    send({
      type: "error",
      message: e instanceof Error ? `Couldn't reach the backend: ${e.message}` : "Couldn't reach the backend.",
      user_action: "retry",
    });
  } finally {
    settle();
    if (alive() && !store.getWorkspace(wid).hydrated) void loadHistory(store, wid);
  }
}

/** Stops the workspace's running question, if any. */
export function stopAsk(store: WorkspaceStore, wid: string): void {
  store.getWorkspace(wid).streaming?.abort();
}
