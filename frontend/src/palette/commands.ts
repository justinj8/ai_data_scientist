import type { InspectTarget } from "../state/workspaces";

export type CommandGroup = "Ask" | "Actions" | "Workspaces" | "Tables" | "Models";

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
export const GROUP_ORDER: readonly CommandGroup[] = ["Actions", "Workspaces", "Tables", "Models", "Ask"];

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
  tables: InspectTarget[];
  models: { key: string; label: string; available: boolean }[];
  currentModel: string;
  actions: {
    newWorkspace: () => void;
    upload: () => void;
    connect: () => void;
    sample: () => void;
    regenerate: () => void;
    exportNotebook: () => void;
    exportReport: () => void;
    toggleTheme: () => void;
    openSettings: () => void;
    switchWorkspace: (wid: string) => void;
    openTable: (target: InspectTarget) => void;
    useModel: (key: string) => void;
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
    action("connect", "Connect a database", a.connect, ["postgres", "mysql", "sqlite", "bigquery", "add data"]),
    action("sample", "Load sample data", a.sample, ["demo", "example", "add data"]),
    action("regenerate", "Regenerate briefing", a.regenerate, ["refresh", "rebuild", "findings"]),
    action("export-notebook", "Export notebook", a.exportNotebook, ["download", "ipynb", "jupyter"]),
    action("export-report", "Export report", a.exportReport, ["download", "markdown", "md"]),
    action("toggle-theme", "Toggle appearance", a.toggleTheme, ["dark mode", "light mode", "theme"]),
    action("settings", "Open settings", a.openSettings, ["models", "keys", "providers", "preferences"]),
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
    ...ctx.models
      .filter((m) => m.available && m.key !== ctx.currentModel)
      .map<Command>((m) => ({ id: `model:${m.key}`, group: "Models", title: `Use ${m.label}`, run: () => a.useModel(m.key) })),
  ];
}
