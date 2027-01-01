import type { DatasetOut } from "../api/types";
import type { InspectTarget } from "../state/workspaces";
import { COMBINED_SOURCE } from "../views/combine/catalog";

export type CommandGroup = "Ask" | "Actions" | "Workspaces" | "Tables" | "Combined" | "Models";

export type Command = {
  id: string;
  group: CommandGroup;
  title: string;
  /** Quiet second line, e.g. the source of a table whose name occurs in more than one source. */
  subtitle?: string;
  keywords?: string[];
  run: () => void;
};

/** The order groups appear in when scores tie. Ask is always appended last on its own. */
export const GROUP_ORDER: readonly CommandGroup[] = ["Actions", "Workspaces", "Tables", "Combined", "Models", "Ask"];

const PREFIX = 1000;
const WORD_PREFIX = 600;
const SUBSTRING = 300;
const FUZZY = 100;
/** A keyword match is worth less than the same match in the title. */
const KEYWORD_FACTOR = 0.5;

function scoreText(text: string, q: string): number {
  const t = text.toLowerCase();
  if (t.startsWith(q)) return PREFIX - Math.min(t.length - q.length, 99);
  if (t.split(/[^a-z0-9]+/).some((w) => w.startsWith(q))) return WORD_PREFIX - Math.min(t.length - q.length, 99);
  if (t.includes(q)) return SUBSTRING - Math.min(t.indexOf(q), 99);
  // In-order subsequence: fewer gaps score higher.
  let at = -1;
  let gaps = 0;
  for (const ch of q) {
    const next = t.indexOf(ch, at + 1);
    if (next < 0) return 0;
    if (at >= 0) gaps += next - at - 1;
    at = next;
  }
  return Math.max(1, FUZZY - Math.min(gaps, 90));
}

/** 0 means no match. A title prefix scores highest, then a word prefix, a substring, then a fuzzy subsequence. */
export function scoreCommand(cmd: Command, query: string): number {
  const q = query.trim().toLowerCase();
  if (!q) return 1;
  const title = scoreText(cmd.title, q);
  const keyword = Math.max(0, ...(cmd.keywords ?? []).map((k) => Math.floor(scoreText(k, q) * KEYWORD_FACTOR)));
  return Math.max(title, keyword);
}

/** Matching commands, best first; with a query, "Ask: <query>" is always the last item. */
export function filterCommands(cmds: Command[], query: string, ask?: (question: string) => void): Command[] {
  const q = query.trim();
  const ranked = cmds
    .filter((c) => c.group !== "Ask")
    .map((c, i) => ({ c, i, s: scoreCommand(c, q) }))
    .filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s || GROUP_ORDER.indexOf(a.c.group) - GROUP_ORDER.indexOf(b.c.group) || a.i - b.i)
    .map((x) => x.c);
  if (!q) return ranked;
  return [...ranked, { id: "ask", group: "Ask", title: `Ask: ${q}`, run: () => ask?.(q) }];
}

export type CommandContext = {
  workspaces: { id: string; name: string }[];
  activeId: string | null;
  /** Tables of the workspace's sources (not the `combined` source: datasets are listed by name instead). */
  tables: InspectTarget[];
  /** Saved combined datasets; each opens as its view, `combined.<slug>`. */
  datasets: Pick<DatasetOut, "name" | "slug" | "snapshots">[];
  models: { key: string; label: string; available: boolean }[];
  currentModel: string;
  actions: {
    newWorkspace: () => void;
    upload: () => void;
    /** Left out where databases can't be connected (the public demo). */
    connect?: () => void;
    sample: () => void;
    regenerate: () => void;
    exportNotebook: () => void;
    exportReport: () => void;
    /** Optional so callers built before the HTML report still type-check. */
    exportReportHtml?: () => void;
    toggleTheme: () => void;
    openSettings: () => void;
    switchWorkspace: (wid: string) => void;
    openTable: (target: InspectTarget) => void;
    useModel: (key: string) => void;
    combine: () => void;
    openDataMap: () => void;
    openContext?: () => void;
    /** Optional so callers built before the Dashboard tab still type-check. */
    openDashboard?: () => void;
    refreshSnapshots: () => void;
    /** Optional so callers built before the shortcuts sheet still type-check. */
    showShortcuts?: () => void;
  };
};

export function buildCommands(ctx: CommandContext): Command[] {
  const a = ctx.actions;
  const tableCount = new Map<string, number>();
  for (const t of ctx.tables) tableCount.set(t.table, (tableCount.get(t.table) ?? 0) + 1);
  const action = (id: string, title: string, run: () => void, keywords?: string[]): Command => ({ id, group: "Actions", title, run, keywords });
  return [
    action("new-workspace", "New workspace", a.newWorkspace, ["create", "add"]),
    action("upload", "Upload files", a.upload, ["csv", "excel", "xlsx", "add data", "import"]),
    ...(a.connect ? [action("connect", "Connect a database", a.connect, ["postgres", "mysql", "sqlite", "bigquery", "add data"])] : []),
    action("sample", "Load sample data", a.sample, ["demo", "example", "add data"]),
    // Combining needs two tables (combined datasets count); refreshing needs a dataset with snapshots to refresh.
    ...(ctx.tables.length + ctx.datasets.length >= 2 ? [action("combine", "Combine…", a.combine, ["join", "merge", "stack", "match"])] : []),
    ...(a.openDashboard ? [action("dashboard", "Open Dashboard", a.openDashboard, ["charts", "kpis", "overview", "graphs"])] : []),
    action("data-map", "Open Data map", a.openDataMap, ["data tab", "sources", "relationships"]),
    ...(a.openContext
      ? [action("context", "Open Context", a.openContext, ["business context", "metrics", "definitions", "glossary", "verified answers", "column descriptions"])]
      : []),
    ...(ctx.datasets.some((d) => d.snapshots.length) ? [action("refresh-snapshots", "Refresh all snapshots", a.refreshSnapshots, ["combined", "reload", "update"])] : []),
    action("regenerate", "Regenerate briefing", a.regenerate, ["refresh", "rebuild", "findings"]),
    action("export-notebook", "Export notebook", a.exportNotebook, ["download", "ipynb", "jupyter"]),
    action("export-report", "Export report", a.exportReport, ["download", "markdown", "md"]),
    ...(a.exportReportHtml
      ? [action("export-report-html", "Export report (HTML)", a.exportReportHtml, ["download", "html", "charts", "web page"])]
      : []),
    action("toggle-theme", "Toggle appearance", a.toggleTheme, ["dark mode", "light mode", "theme"]),
    action("settings", "Open settings", a.openSettings, ["models", "keys", "providers", "preferences"]),
    ...(a.showShortcuts ? [action("shortcuts", "Keyboard shortcuts", a.showShortcuts, ["keys", "hotkeys", "help"])] : []),
    ...ctx.workspaces
      .filter((w) => w.id !== ctx.activeId)
      .map<Command>((w) => ({ id: `workspace:${w.id}`, group: "Workspaces", title: `Switch to ${w.name}`, run: () => a.switchWorkspace(w.id) })),
    ...ctx.tables.map<Command>((t) => ({
      id: `table:${t.source}.${t.table}`,
      group: "Tables",
      title: `Open ${t.table}`,
      subtitle: (tableCount.get(t.table) ?? 0) > 1 ? t.source : undefined,
      keywords: [t.source],
      run: () => a.openTable(t),
    })),
    ...ctx.datasets.map<Command>((d) => ({
      id: `dataset:${d.slug}`,
      group: "Combined",
      title: `Open ${d.name}`,
      keywords: ["combined"],
      run: () => a.openTable({ source: COMBINED_SOURCE, table: d.slug }),
    })),
    ...ctx.models
      .filter((m) => m.available && m.key !== ctx.currentModel)
      .map<Command>((m) => ({ id: `model:${m.key}`, group: "Models", title: `Use ${m.label}`, run: () => a.useModel(m.key) })),
  ];
}
