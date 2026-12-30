import { getModelKey } from "./publicMode";
import type { AgentEvent } from "./types";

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

/** POST a question and stream the agent's events until the response ends. */
export async function streamAsk(
  workspaceId: string,
  question: string,
  model: string | null | undefined,
  signal: AbortSignal | undefined,
  onEvent: (e: AgentEvent) => void,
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
    body: JSON.stringify({ question, model: model ?? null }),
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
    onEvent({ type: "error", message, user_action: "retry" });
    return;
  }
  const parser = new SSEParser(onEvent);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    parser.push(value);
  }
}
