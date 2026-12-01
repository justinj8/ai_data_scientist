import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "./client";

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
    await api.getPreferences();
    expect(lastCall().url).toBe("/api/preferences");
    await api.patchPreferences({ ai_briefing: false });
    expect(lastCall()).toMatchObject({ url: "/api/preferences", method: "PATCH" });
    expect(JSON.parse(lastCall().body!)).toEqual({ ai_briefing: false });
  });

  test("streamAsk posts to the workspace and reports failures as an error event", async () => {
    const events: unknown[] = [];
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "busy" }), { status: 409 }));
    await api.streamAsk("w1", "why?", "opus", new AbortController().signal, (e) => events.push(e));
    expect(lastCall()).toMatchObject({ url: "/api/workspaces/w1/ask", method: "POST" });
    expect(JSON.parse(lastCall().body!)).toEqual({ question: "why?", model: "opus" });
    expect(events).toEqual([{ type: "error", message: "busy", user_action: "retry" }]);
  });
});
