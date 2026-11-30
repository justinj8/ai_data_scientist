import { expect, test } from "vitest";
import { formatDuration, splitFollowUps, splitHeadline } from "./headline";

test("splitHeadline", () => {
  expect(splitHeadline("**The West, by about 11%.**\nWest orders…")).toEqual({ headline: "The West, by about 11%.", body: "West orders…" });
  expect(splitHeadline("Just one line").headline).toBeNull();
  expect(splitHeadline("x".repeat(200) + "\nbody").headline).toBeNull();
});

test("splitHeadline skips blank lines and strips heading marks and underscores", () => {
  expect(splitHeadline("\n\n## __Churn is flat.__\n\nDetails")).toEqual({ headline: "Churn is flat.", body: "Details" });
});

test("splitHeadline leaves a list or table first line alone", () => {
  expect(splitHeadline("- one\n- two").headline).toBeNull();
  expect(splitHeadline("| a | b |\n|---|---|").headline).toBeNull();
});

test("splitFollowUps takes a trailing list of questions and its lead-in", () => {
  const md = "West leads.\n\n**Suggested follow-ups:**\n- Is it seasonal?\n- What about margins?";
  expect(splitFollowUps(md)).toEqual({ body: "West leads.", followUps: ["Is it seasonal?", "What about margins?"] });
});

test("splitFollowUps accepts a follow-up heading even without question marks", () => {
  const md = "Body.\n\n### Next steps to explore\n1. Break it down by month\n2. Compare to last year";
  expect(splitFollowUps(md).followUps).toEqual(["Break it down by month", "Compare to last year"]);
  expect(splitFollowUps(md).body).toBe("Body.");
});

test("splitFollowUps leaves ordinary bullet lists in the body", () => {
  const md = "Key points:\n- West is up 11%\n- East is flat";
  expect(splitFollowUps(md)).toEqual({ body: md, followUps: [] });
});

test("formatDuration", () => {
  expect(formatDuration(4.2)).toBe("4.2s");
  expect(formatDuration(72)).toBe("1m 12s");
});
