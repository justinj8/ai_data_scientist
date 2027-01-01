import { expect, test } from "vitest";
import { applyDraft, describedCount, duplicateName, editOf, noteFor, sameEdit, setNote, toSave } from "./contextEdit";

test("toSave drops blanks and unfinished metrics", () => {
  const out = toSave({
    about: "  A shop.  ",
    rules: ["  Keep  ", " "],
    metrics: [
      { name: "Net revenue ", definition: " Revenue minus refunds", sql: " ", unit: "" },
      { name: "Half", definition: "" },
    ],
    columns: [
      { source: "s", table: "t", column: "a", description: " x " },
      { source: "s", table: "t", column: "b", description: "  " },
    ],
  });
  expect(out.about).toBe("A shop.");
  expect(out.rules).toEqual(["Keep"]);
  expect(out.metrics).toEqual([{ name: "Net revenue", definition: "Revenue minus refunds", sql: null, unit: null, source: null }]);
  expect(out.columns).toEqual([{ source: "s", table: "t", column: "a", description: "x" }]);
});

test("duplicateName ignores case and unfinished metrics", () => {
  expect(duplicateName([{ name: "Rev", definition: "a" }, { name: "rev ", definition: "b" }])).toBe("rev");
  expect(duplicateName([{ name: "Rev", definition: "a" }, { name: "Rev", definition: "" }])).toBeNull();
});

test("notes are set, replaced and cleared per column", () => {
  let cols = setNote([], "s", "t", "a", "first");
  cols = setNote(cols, "s", "t", "a", "second");
  expect(noteFor(cols, "s", "t", "a")).toBe("second");
  expect(cols).toHaveLength(1);
  expect(setNote(cols, "s", "t", "a", "")).toEqual([]);
});

test("applyDraft fills only columns without a note", () => {
  const cols = setNote([], "s", "t", "a", "Mine");
  const { columns, filled } = applyDraft(cols, "s", "t", { a: "Drafted a", b: "Drafted b" });
  expect(filled).toBe(1);
  expect(noteFor(columns, "s", "t", "a")).toBe("Mine");
  expect(noteFor(columns, "s", "t", "b")).toBe("Drafted b");
  expect(describedCount(columns, "s", "t")).toBe(2);
});

test("sameEdit compares what would be saved", () => {
  const a = editOf({ about: "x", rules: [], metrics: [], columns: [], verified: [] });
  expect(sameEdit(a, { ...a, rules: [" "] })).toBe(true);
  expect(sameEdit(a, { ...a, about: "y" })).toBe(false);
});
