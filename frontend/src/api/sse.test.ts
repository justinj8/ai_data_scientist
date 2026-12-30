import { afterEach, describe, expect, it, vi } from "vitest";
import { clearModelKey, setModelKey } from "./publicMode";
import { SSEParser, streamAsk } from "./sse";

describe("SSEParser", () => {
  it("handles a frame split across chunks", () => {
    const got: unknown[] = [];
    const p = new SSEParser((e) => got.push(e));
    p.push('event: plan\ndata: {"type":"plan",');
    expect(got).toEqual([]);
    p.push('"text":"Plan: 1."}\n\n');
    expect(got).toEqual([{ type: "plan", text: "Plan: 1." }]);
  });

  it("handles two frames in one chunk, CRLF line endings and comments", () => {
    const got: unknown[] = [];
    const p = new SSEParser((e) => got.push(e));
    p.push(': ping\r\n\r\nevent: a\r\ndata: {"type":"text_delta","text":"x"}\r\n\r\ndata: {"type":"done","answer":"y"}\n\n');
    expect(got).toEqual([{ type: "text_delta", text: "x" }, { type: "done", answer: "y" }]);
  });

  it("joins multi-line data fields", () => {
    const got: unknown[] = [];
    const p = new SSEParser((e) => got.push(e));
    p.push('data: {"type":"note",\ndata: "text":"two lines"}\n\n');
    expect(got).toEqual([{ type: "note", text: "two lines" }]);
  });
});

describe("streamAsk key headers", () => {
  const stubFetch = () => {
    const fetchMock = vi.fn(async () => new Response("", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  };
  const sentHeaders = (f: ReturnType<typeof stubFetch>) => (f.mock.calls[0] as unknown as [string, RequestInit])[1].headers as Record<string, string>;
  afterEach(() => {
    clearModelKey();
    vi.unstubAllGlobals();
  });

  it("ask sends key headers when set", async () => {
    setModelKey("openai", "sk-test-123");
    const f = stubFetch();
    await streamAsk("W1", "q", "gpt", undefined, () => {});
    expect(sentHeaders(f)).toMatchObject({ "X-Model-Provider": "openai", "X-Model-Key": "sk-test-123" });
  });

  it("ask sends no key headers when unset", async () => {
    const f = stubFetch();
    await streamAsk("W1", "q", null, undefined, () => {});
    const h = sentHeaders(f);
    expect(h).not.toHaveProperty("X-Model-Key");
    expect(h).not.toHaveProperty("X-Model-Provider");
  });
});

describe("SSEParser resilience", () => {
  it("skips a malformed frame and keeps reading", () => {
    const seen: unknown[] = [];
    const p = new SSEParser((e) => seen.push(e));
    p.push('data: {"type":"text_delta","text":"a"}\n\ndata: {not json\n\ndata: {"type":"text_delta","text":"b"}\n\n');
    expect(seen).toEqual([
      { type: "text_delta", text: "a" },
      { type: "text_delta", text: "b" },
    ]);
  });
});
