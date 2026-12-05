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
    datasets: [],
    actions: {
      newWorkspace: act("a"), upload: act("b"), connect: act("c"), sample: act("d"), regenerate: act("e"),
      exportNotebook: act("f"), exportReport: act("g"), toggleTheme: act("h"), openSettings: act("i"),
      switchWorkspace: vi.fn(), openTable: vi.fn(), useModel: vi.fn(),
      combine: vi.fn(), openDataMap: vi.fn(), refreshSnapshots: vi.fn(),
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
    datasets: [],
    actions: {
      newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
      exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: noop, useModel: noop,
      combine: noop, openDataMap: noop, refreshSnapshots: noop,
    },
  });
  const tables = cmds.filter((c) => c.group === "Tables").map((c) => [c.title, c.subtitle]);
  expect(tables).toEqual([
    ["Open orders", "files"],
    ["Open orders", "retail_sqlite"],
    ["Open customers", undefined],
  ]);
});

test("palette has Combine…, Open Data map, Refresh all snapshots, Open <dataset>", () => {
  const noop = vi.fn();
  const actions = {
    newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
    exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: vi.fn(), useModel: noop,
    combine: vi.fn(), openDataMap: vi.fn(), refreshSnapshots: vi.fn(),
  };
  const cmds = buildCommands({
    workspaces: [],
    activeId: null,
    tables: [{ source: "files", table: "orders" }, { source: "db", table: "targets" }],
    datasets: [{ name: "orders + targets", slug: "orders_targets", snapshots: [{ key: "k", source: "db", table: "targets", taken_at: "2026-11-30T14:14:00Z", rows: 48, truncated: false, total_rows: 48 }] }],
    models: [],
    currentModel: "opus",
    actions,
  });
  const by = (title: string) => cmds.find((c) => c.title === title)!;
  expect(by("Combine…").group).toBe("Actions");
  by("Combine…").run();
  expect(actions.combine).toHaveBeenCalledOnce();
  by("Open Data map").run();
  expect(actions.openDataMap).toHaveBeenCalledOnce();
  by("Refresh all snapshots").run();
  expect(actions.refreshSnapshots).toHaveBeenCalledOnce();
  const open = by("Open orders + targets");
  expect(open.group).toBe("Combined");
  open.run();
  expect(actions.openTable).toHaveBeenCalledWith({ source: "combined", table: "orders_targets" });
  expect(cmds.filter((c) => c.group === "Tables").map((c) => c.title)).toEqual(["Open orders", "Open targets"]);
});

test("Combine… needs two tables and Refresh all snapshots needs a snapshot", () => {
  const noop = vi.fn();
  const cmds = buildCommands({
    workspaces: [],
    activeId: null,
    tables: [{ source: "files", table: "orders" }],
    // a dataset of uploads only has no snapshots to refresh
    datasets: [{ name: "orders + returns", slug: "orders_returns", snapshots: [] }],
    models: [],
    currentModel: "opus",
    actions: {
      newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
      exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: noop, useModel: noop,
      combine: noop, openDataMap: noop, refreshSnapshots: noop,
    },
  });
  const titles = cmds.map((c) => c.title);
  expect(titles).toContain("Open Data map");
  expect(titles).toContain("Combine…");
  expect(titles).not.toContain("Refresh all snapshots");
});

test("Combine… is left out with a single table", () => {
  const noop = vi.fn();
  const cmds = buildCommands({
    workspaces: [],
    activeId: null,
    tables: [{ source: "files", table: "orders" }],
    datasets: [],
    models: [],
    currentModel: "opus",
    actions: {
      newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
      exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: noop, useModel: noop,
      combine: noop, openDataMap: noop, refreshSnapshots: noop,
    },
  });
  expect(cmds.map((c) => c.title)).not.toContain("Combine…");
});

test("palette opens the Dashboard", () => {
  const noop = vi.fn();
  const openDashboard = vi.fn();
  const cmds = buildCommands({
    workspaces: [],
    activeId: null,
    tables: [],
    datasets: [],
    models: [],
    currentModel: "opus",
    actions: {
      newWorkspace: noop, upload: noop, connect: noop, sample: noop, regenerate: noop, exportNotebook: noop,
      exportReport: noop, toggleTheme: noop, openSettings: noop, switchWorkspace: noop, openTable: noop, useModel: noop,
      combine: noop, openDataMap: noop, refreshSnapshots: noop, openDashboard,
    },
  });
  const cmd = cmds.find((c) => c.title === "Open Dashboard")!;
  expect(cmd.keywords).toContain("charts");
  cmd.run();
  expect(openDashboard).toHaveBeenCalledOnce();
});

test("Keyboard shortcuts is listed when the shell can show them", () => {
  const ctx = {
    workspaces: [],
    activeId: "W1",
    tables: [],
    models: [],
    currentModel: "opus",
    datasets: [],
    actions: {
      newWorkspace: vi.fn(), upload: vi.fn(), sample: vi.fn(), regenerate: vi.fn(),
      exportNotebook: vi.fn(), exportReport: vi.fn(), toggleTheme: vi.fn(), openSettings: vi.fn(),
      switchWorkspace: vi.fn(), openTable: vi.fn(), useModel: vi.fn(),
      combine: vi.fn(), openDataMap: vi.fn(), refreshSnapshots: vi.fn(),
    },
  };
  expect(buildCommands(ctx).map((c) => c.title)).not.toContain("Keyboard shortcuts");
  const showShortcuts = vi.fn();
  const cmds = buildCommands({ ...ctx, actions: { ...ctx.actions, showShortcuts } });
  const found = filterCommands(cmds, "hotkeys")[0];
  expect(found.title).toBe("Keyboard shortcuts");
  found.run();
  expect(showShortcuts).toHaveBeenCalledOnce();
});
