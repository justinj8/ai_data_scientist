import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { toast } from "sonner";
import { api, ApiError } from "./client";
import { StreamIdleError, WorkspaceBusyError } from "./sse";

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

let fetchMock: ReturnType<typeof vi.fn>;
const ok = (body: unknown = {}, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

beforeEach(() => {
  fetchMock = vi.fn(async () => ok());
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const lastCall = () => {
  const [url, init] = fetchMock.mock.calls.at(-1)!;
  return { url: url as string, method: (init?.method ?? "GET") as string, body: init?.body as string | undefined };
};

describe("api client", () => {
  test("workspaces", async () => {
    await api.listWorkspaces();
    expect(lastCall()).toMatchObject({ url: "/api/workspaces", method: "GET" });
    await api.createWorkspace("Sales");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual({ name: "Sales" });
    await api.createWorkspace();
    expect(lastCall().method).toBe("POST");
    await api.updateWorkspace("w1", { model_key: "sonnet" });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1", method: "PATCH" });
    await api.duplicateWorkspace("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/duplicate", method: "POST" });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.deleteWorkspace("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1", method: "DELETE" });
  });

  test("data routes", async () => {
    await api.getSchema("w1");
    expect(lastCall().url).toBe("/api/workspaces/w1/schema");
    await api.loadSample("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/samples/retail", method: "POST" });
    await api.reconnectSource("w1", "my db", "pw");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/sources/my%20db/reconnect", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual({ password: "pw" });
    await api.reconnectSource("w1", "db");
    expect(JSON.parse(lastCall().body!)).toEqual({});
    await api.getOverview("w1", "files", "orders");
    expect(lastCall().url).toBe("/api/workspaces/w1/overview?source=files&table=orders");
    await api.uploadFile("w1", new File(["a"], "a.csv"));
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/files", method: "POST" });
    await api.addConnection("w1", "db", { engine: "sqlite" });
    expect(lastCall().url).toBe("/api/workspaces/w1/connections");
    await api.refreshSource("w1", "my db");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/sources/my%20db/refresh", method: "POST" });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.removeSource("w1", "db");
    expect(lastCall().method).toBe("DELETE");
  });

  test("briefing, questions and board", async () => {
    await api.getBriefing("w1");
    expect(lastCall().url).toBe("/api/workspaces/w1/briefing");
    await api.regenerateBriefing("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/briefing/regenerate", method: "POST" });
    await api.getQuestions("w1");
    expect(lastCall().url).toBe("/api/workspaces/w1/questions");
    await api.getInsights("w1");
    expect(lastCall().url).toBe("/api/workspaces/w1/insights");
    await api.createInsight("w1", { title: "t", block: { type: "text", text: "x", format: "plain" } });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/insights", method: "POST" });
    await api.patchInsight("w1", "i1", { note: "n" });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/insights/i1", method: "PATCH" });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.reorderInsights("w1", ["b", "a"]);
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/insights/order", method: "PUT" });
    expect(JSON.parse(lastCall().body!)).toEqual({ ids: ["b", "a"] });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.deleteInsight("w1", "i1");
    expect(lastCall().method).toBe("DELETE");
  });

  test("exports and preferences", async () => {
    expect(api.exportUrl("w1", "notebook")).toBe("/api/workspaces/w1/export/notebook");
    expect(api.exportUrl("w1", "report")).toBe("/api/workspaces/w1/export/report");
    expect(api.exportUrl("w1", "report-html")).toBe("/api/workspaces/w1/export/report.html");
    expect(api.exportUrl("w1", "notebook-portable")).toBe("/api/workspaces/w1/export/notebook?portable=true");
    await api.getPreferences();
    expect(lastCall().url).toBe("/api/preferences");
    await api.patchPreferences({ ai_briefing: false });
    expect(lastCall()).toMatchObject({ url: "/api/preferences", method: "PATCH" });
    expect(JSON.parse(lastCall().body!)).toEqual({ ai_briefing: false });
  });

  test("streamAsk posts to the workspace and reports failures as an error event", async () => {
    const events: unknown[] = [];
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "broken" }), { status: 500 }));
    await api.streamAsk("w1", "why?", "opus", new AbortController().signal, (e) => events.push(e));
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/ask", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual({ question: "why?", model: "opus" });
    expect(events).toEqual([{ type: "error", message: "broken", user_action: "retry" }]);
  });

  test("streamAsk throws WorkspaceBusyError on 409, so Ask can wait and retry", async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "busy" }), { status: 409 }));
    await expect(api.streamAsk("w1", "why?", "opus", new AbortController().signal, () => {})).rejects.toBeInstanceOf(
      WorkspaceBusyError,
    );
  });

  test("streamAsk gives up on a stream that goes silent, without it looking like Stop", async () => {
    const enc = new TextEncoder();
    let errored = false;
    fetchMock.mockImplementationOnce((_url: string, init: RequestInit) => {
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(enc.encode('data: {"type":"text_delta","text":"hi"}\n\n'));
          // As a real fetch does: aborting the request errors its body.
          init.signal?.addEventListener("abort", () => {
            errored = true;
            c.error(new DOMException("Aborted", "AbortError"));
          });
        },
      });
      return Promise.resolve(new Response(body, { status: 200 }));
    });
    const user = new AbortController();
    const events: unknown[] = [];
    const p = api.streamAsk("w1", "why?", null, user.signal, (e) => events.push(e), 50);
    await expect(p).rejects.toBeInstanceOf(StreamIdleError);
    expect(events).toEqual([{ type: "text_delta", text: "hi" }]);
    expect(user.signal.aborted).toBe(false);
    expect(errored).toBe(true);
  });
  test("combined dataset routes", async () => {
    const recipe = {
      name: "x",
      kind: "join" as const,
      inputs: [
        { ref: { source: "db", table: "o" }, filter: [], summarize: null },
        { ref: { dataset: "d1" }, filter: [], summarize: null },
      ],
      keys: [{ left: "a", right: "b" }],
      keep: "left" as const,
      normalize: false,
    };
    await api.listDatasets("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets", method: "GET" });
    await api.createDataset("w1", recipe);
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual(recipe);
    await api.updateDataset("w1", "d1", recipe);
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets/d1", method: "PUT" });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.deleteDataset("w1", "d1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets/d1", method: "DELETE" });
    await api.previewDataset("w1", recipe);
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets/preview", method: "POST" });
    await api.previewDataset("w1", recipe, "d1");
    expect(lastCall().url).toBe("/api/workspaces/w1/datasets/preview?id=d1");
    await api.suggestKeys("w1", { source: "db", table: "o" }, { dataset: "d1" });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets/suggest", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual({ left: { source: "db", table: "o" }, right: { dataset: "d1" } });
    await api.refreshDataset("w1", "d1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datasets/d1/refresh", method: "POST" });
    await api.refreshSnapshots("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/snapshots/refresh", method: "POST" });
    await api.getDataMap("w1");
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datamap", method: "GET" });
    fetchMock.mockResolvedValueOnce(ok(null, 204));
    await api.saveDataMapLayout("w1", { "db.orders": [1, 2] });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/datamap/layout", method: "PUT" });
    expect(JSON.parse(lastCall().body!)).toEqual({ positions: { "db.orders": [1, 2] } });
  });

  test("removeSource sends force and surfaces used_by on a 409", async () => {
    await api.removeSource("w1", "db", { force: true });
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/sources/db?force=true", method: "DELETE" });
    fetchMock.mockResolvedValueOnce(ok({ detail: "Used by A and B.", used_by: ["A", "B"] }, 409));
    const err = await api.removeSource("w1", "db").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, message: "Used by A and B.", usedBy: ["A", "B"] });
    fetchMock.mockResolvedValueOnce(ok({ detail: ["Join key x not found in o.", "Another."] }, 422));
    const e422 = await api.createDataset("w1", {} as never).catch((e) => e);
    expect(e422.errors).toEqual(["Join key x not found in o.", "Another."]);
    expect(e422.message).toBe("Join key x not found in o.; Another.");
  });

  test("config and key check", async () => {
    await api.getConfig();
    expect(lastCall()).toMatchObject({ url: "/api/config", method: "GET" });
    fetchMock.mockResolvedValueOnce(ok({ models: [] }));
    await api.checkKey("anthropic", "sk-test-123");
    const [, init] = fetchMock.mock.calls.at(-1)!;
    expect(lastCall()).toMatchObject({ url: "/api/public/check-key", method: "POST" });
    expect(init.headers).toMatchObject({ "X-Model-Provider": "anthropic", "X-Model-Key": "sk-test-123" });
  });

  test("429 and 503 show the server message as a toast", async () => {
    fetchMock.mockResolvedValueOnce(ok({ detail: "You've hit the demo's limit for now. Try again later." }, 429));
    await expect(api.listWorkspaces()).rejects.toMatchObject({ status: 429 });
    expect(toast.error).toHaveBeenCalledWith("You've hit the demo's limit for now. Try again later.");
    fetchMock.mockResolvedValueOnce(ok({ detail: "Busy, try again in a minute." }, 503));
    await expect(api.listWorkspaces()).rejects.toMatchObject({ status: 503, message: "Busy, try again in a minute." });
    expect(toast.error).toHaveBeenCalledWith("Busy, try again in a minute.");
  });

  test("the same limit message toasts once in a burst; other errors don't toast", async () => {
    vi.mocked(toast.error).mockClear();
    for (let i = 0; i < 3; i++) {
      fetchMock.mockResolvedValueOnce(ok({ detail: "You can have up to 3 workspaces. Delete one to make another." }, 429));
      await expect(api.createWorkspace()).rejects.toBeInstanceOf(ApiError);
    }
    expect(toast.error).toHaveBeenCalledTimes(1);
    fetchMock.mockResolvedValueOnce(ok({ detail: "nope" }, 400));
    await expect(api.listWorkspaces()).rejects.toBeInstanceOf(ApiError);
    expect(toast.error).toHaveBeenCalledTimes(1);
  });
});
