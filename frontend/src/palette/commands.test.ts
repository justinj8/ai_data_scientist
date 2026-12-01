import { expect, test, vi } from "vitest";
import { buildCommands, filterCommands, scoreCommand, type Command } from "./commands";

const cmd = (title: string, group: Command["group"] = "Actions", keywords?: string[]): Command => ({
  id: title,
  group,
  title,
  keywords,
  run: () => {},
});

test("prefix beats fuzzy and Ask is last", () => {
  const r = filterCommands([cmd("Open orders"), cmd("Export report"), cmd("Toggle appearance")], "or");
  expect(r[0].title).toBe("Open orders");
  expect(r.at(-1)!.title).toBe("Ask: or");
  expect(r.at(-1)!.group).toBe("Ask");
});

test("empty query lists actions without Ask", () => {
  const r = filterCommands([cmd("New workspace"), cmd("Open orders", "Tables")], "  ");
  expect(r.some((c) => c.group === "Ask")).toBe(false);
  expect(r).toHaveLength(2);
});

test("fuzzy subsequence matches", () => {
  expect(scoreCommand(cmd("Regenerate briefing"), "rgb")).toBeGreaterThan(0);
  expect(scoreCommand(cmd("Regenerate briefing"), "zzz")).toBe(0);
});

test("title prefix outranks word prefix outranks subsequence", () => {
  const prefix = scoreCommand(cmd("Export report"), "exp");
  const word = scoreCommand(cmd("Open export"), "exp");
  const fuzzy = scoreCommand(cmd("Toggle appearance"), "tpr");
  expect(prefix).toBeGreaterThan(word);
  expect(word).toBeGreaterThan(fuzzy);
  expect(fuzzy).toBeGreaterThan(0);
});

test("keywords count", () => {
  expect(scoreCommand(cmd("Toggle appearance", "Actions", ["dark mode"]), "dark")).toBeGreaterThan(0);
});

test("ties keep group order Actions, Workspaces, Tables, Models", () => {
  const r = filterCommands([cmd("Use a", "Models"), cmd("Open a", "Tables"), cmd("Switch a", "Workspaces"), cmd("Do a", "Actions")], "");
  expect(r.map((c) => c.group)).toEqual(["Actions", "Workspaces", "Tables", "Models"]);
});

test("buildCommands lists actions plus workspaces, tables and models", () => {
  const act = (name: string) => vi.fn(() => name);
  const ctx = {
    workspaces: [{ id: "W1", name: "Retail" }, { id: "W2", name: "Churn" }],
    activeId: "W1",
    tables: [{ source: "files", table: "orders" }],
    models: [{ key: "sonnet", label: "Claude Sonnet", available: true }, { key: "grok", label: "Grok", available: false }],
    currentModel: "opus",
    actions: {
      newWorkspace: act("a"), upload: act("b"), connect: act("c"), sample: act("d"), regenerate: act("e"),
      exportNotebook: act("f"), exportReport: act("g"), toggleTheme: act("h"), openSettings: act("i"),
      switchWorkspace: vi.fn(), openTable: vi.fn(), useModel: vi.fn(),
    },
  };
  const cmds = buildCommands(ctx);
  const titles = cmds.map((c) => c.title);
  for (const t of ["New workspace", "Upload files", "Connect a database", "Load sample data", "Regenerate briefing", "Export notebook", "Export report", "Toggle appearance", "Open settings"]) {
    expect(titles).toContain(t);
  }
  expect(titles).toContain("Switch to Churn");
  expect(titles).not.toContain("Switch to Retail");
  expect(titles).toContain("Open orders");
  expect(titles).toContain("Use Claude Sonnet");
  expect(titles).not.toContain("Use Grok");
  cmds.find((c) => c.title === "Open orders")!.run();
  expect(ctx.actions.openTable).toHaveBeenCalledWith({ source: "files", table: "orders" });
  cmds.find((c) => c.title === "Switch to Churn")!.run();
  expect(ctx.actions.switchWorkspace).toHaveBeenCalledWith("W2");
  cmds.find((c) => c.title === "Use Claude Sonnet")!.run();
  expect(ctx.actions.useModel).toHaveBeenCalledWith("sonnet");
});

test("a table name found in more than one source shows its source", () => {
  const noop = vi.fn();
  const cmds = buildCommands({
    workspaces: [],
    activeId: null,
    tables: [
      { source: "files", table: "orders" },
      { source: "retail_sqlite", table: "orders" },
      { source: "files", table: "customers" },
    ],
    models: [],
    currentModel: "opus",
    actions: {
      newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
      exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: noop, useModel: noop,
    },
  });
  const tables = cmds.filter((c) => c.group === "Tables").map((c) => [c.title, c.subtitle]);
  expect(tables).toEqual([
    ["Open orders", "files"],
    ["Open orders", "retail_sqlite"],
    ["Open customers", undefined],
  ]);
});
