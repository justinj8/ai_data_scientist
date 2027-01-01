import { getModelKey } from "./publicMode";
import type { AgentEvent, AskMode } from "./types";

/** Incremental Server-Sent Events parser: feed it text chunks, it calls back once per complete frame. */
export class SSEParser {
  private buffer = "";
  private readonly onEvent: (e: AgentEvent) => void;

  constructor(onEvent: (e: AgentEvent) => void) {
    this.onEvent = onEvent;
  }

  push(chunk: string): void {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = this.buffer.indexOf("\n\n")) !== -1) {
      const frame = this.buffer.slice(0, idx);
      this.buffer = this.buffer.slice(idx + 2);
      const data = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).replace(/^ /, ""))
        .join("\n");
      if (!data) continue;
      let event: AgentEvent;
      try {
        event = JSON.parse(data) as AgentEvent;
      } catch {
        // One malformed frame (a proxy splicing in text, say) must not end the whole answer: skip it.
        console.warn("Skipped an unreadable stream frame", data.slice(0, 200));
        continue;
      }
      this.onEvent(event);
    }
  }
}

/** The server sends a ping every 15s, so this long without a byte means the connection is gone. */
export const STREAM_IDLE_MS = 45_000;

/** The stream went silent for `STREAM_IDLE_MS`: it was closed here, and the answer may still be saved. */
export class StreamIdleError extends Error {
  constructor() {
    super("The connection went quiet.");
    this.name = "StreamIdleError";
  }
}

/** 409: the workspace is still answering another question (often one whose stream just dropped). */
export class WorkspaceBusyError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WorkspaceBusyError";
  }
}

/**
 * POST a question and stream the agent's events until the response ends. Throws `WorkspaceBusyError` on 409,
 * and `StreamIdleError` when nothing arrives for `idleMs` (the request is aborted then).
 */
export async function streamAsk(
  workspaceId: string,
  question: string,
  model: string | null | undefined,
  signal: AbortSignal | undefined,
  onEvent: (e: AgentEvent) => void,
  idleMs: number = STREAM_IDLE_MS,
  mode: AskMode = "ask",
): Promise<void> {
  // Our own controller, so the idle watchdog can end the request without it looking like the user's Stop.
  const local = new AbortController();
  const forward = () => local.abort(signal?.reason);
  if (signal?.aborted) forward();
  signal?.addEventListener("abort", forward);
  let idle = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      idle = true;
      local.abort();
    }, idleMs);
  };
  try {
    arm();
    await readStream(workspaceId, question, model, local.signal, onEvent, arm, mode);
  } catch (e) {
    if (idle && !signal?.aborted) throw new StreamIdleError();
    throw e;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", forward);
  }
}

async function readStream(
  workspaceId: string,
  question: string,
  model: string | null | undefined,
  signal: AbortSignal,
  onEvent: (e: AgentEvent) => void,
  alive: () => void,
  mode: AskMode,
): Promise<void> {
  // The hosted demo asks with the visitor's own key, sent per request.
  const own = getModelKey();
  const res = await fetch(`/api/workspaces/${workspaceId}/ask`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...(own && { "X-Model-Provider": own.provider, "X-Model-Key": own.key }),
    },
    body: JSON.stringify({ question, model: model ?? null, ...(mode === "investigate" && { mode }) }),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = `Request failed (${res.status}).`;
    try {
      const detail = (await res.json()).detail;
      if (detail) message = typeof detail === "string" ? detail : JSON.stringify(detail);
    } catch {
      /* keep the generic message */
    }
    if (res.status === 409) throw new WorkspaceBusyError(message);
    onEvent({ type: "error", message, user_action: "retry" });
    return;
  }
  alive();
  const parser = new SSEParser(onEvent);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    alive();
    parser.push(value);
  }
}
