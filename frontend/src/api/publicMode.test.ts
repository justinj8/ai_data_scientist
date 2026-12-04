import { afterEach, describe, expect, test } from "vitest";
import { clearModelKey, getModelKey, setModelKey } from "./publicMode";

afterEach(() => {
  clearModelKey();
  localStorage.clear();
});

describe("model key", () => {
  test("model key lives in sessionStorage only", () => {
    setModelKey("anthropic", "sk-test-123");
    expect(localStorage.length).toBe(0);
    expect(JSON.parse(sessionStorage.getItem("adsci.modelKey")!)).toMatchObject({ provider: "anthropic", key: "sk-test-123" });
    expect(getModelKey()).toMatchObject({ provider: "anthropic", key: "sk-test-123" });
  });

  test("clearing removes it", () => {
    setModelKey("openai", "sk-test-123");
    clearModelKey();
    expect(getModelKey()).toBeNull();
    expect(sessionStorage.getItem("adsci.modelKey")).toBeNull();
  });

  test("garbage in storage reads as no key", () => {
    sessionStorage.setItem("adsci.modelKey", "{not json");
    expect(getModelKey()).toBeNull();
    sessionStorage.setItem("adsci.modelKey", JSON.stringify({ provider: 3 }));
    expect(getModelKey()).toBeNull();
  });
});
