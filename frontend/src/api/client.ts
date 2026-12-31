import { toast } from "sonner";
import { streamAsk } from "./sse";
import type {
  BriefingStatus,
  ColType,
  ColumnDraft,
  ConnectionConfig,
  ContextEdit,
  Dashboard,
  DashboardQuery,
  DataMap,
  DatasetOut,
  Insight,
  LoadReport,
  ModelChoice,
  ModelInfo,
  Overview,
  Preferences,
  Provider,
  PreviewOut,
  ProviderStatus,
  QuestionRecord,
  Recipe,
  Ref,
  SourceOut,
  SuggestOut,
  TableInfo,
  UIBlock,
  Workspace,
  WorkspaceContext,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  /** Recipe problems from a 422, one sentence each. */
  readonly errors?: string[];
  /** Combined datasets that still read a source (409 on remove). */
  readonly usedBy?: string[];
  /** Datasets an edit would leave Broken, and the columns it removes (409 on save without confirm). */
  readonly breaks?: string[];
  readonly removedColumns?: string[];
  constructor(
    status: number,
    message: string,
    extra: { errors?: string[]; usedBy?: string[]; breaks?: string[]; removedColumns?: string[] } = {},
  ) {
    super(message);
    this.status = status;
    this.errors = extra.errors;
    this.usedBy = extra.usedBy;
    this.breaks = extra.breaks;
    this.removedColumns = extra.removedColumns;
  }
}

// A burst of limited requests shows one toast per message, not one per request.
const TOAST_GAP_MS = 10_000;
const recentToasts = new Map<string, number>();
function toastOnce(message: string) {
  const now = Date.now();
  const last = recentToasts.get(message);
  if (last !== undefined && now - last < TOAST_GAP_MS) return;
  recentToasts.set(message, now);
  toast.error(message);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body instanceof FormData ? init.headers : { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    let message = `Request failed (${res.status}).`;
    let errors: string[] | undefined;
    let usedBy: string[] | undefined;
    let breaks: string[] | undefined;
    let removedColumns: string[] | undefined;
    try {
      const body = await res.json();
      const detail = body.detail;
      if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail)) {
        // combine routes send plain sentences; FastAPI's own validation sends {msg}
        errors = detail.map((d) => (typeof d === "string" ? d : String(d.msg)));
        message = errors.join("; ");
      }
      if (Array.isArray(body.used_by)) usedBy = body.used_by;
      if (Array.isArray(body.breaks)) breaks = body.breaks;
      if (Array.isArray(body.removed_columns)) removedColumns = body.removed_columns;
    } catch {
      /* keep the generic message */
    }
    if (res.status === 429 || res.status === 503) toastOnce(message);
    throw new ApiError(res.status, message, { errors, usedBy, breaks, removedColumns });
  }
  if (res.status === 204) return undefined as T;
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("json") ? res.json() : res.text()) as Promise<T>;
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

const w = (wid: string) => `/api/workspaces/${wid}`;

/** What each export kind downloads: the notebook (live, or portable with its results embedded) or the report. */
const EXPORT_PATH = {
  notebook: "notebook",
  "notebook-portable": "notebook?portable=true",
  report: "report",
  "report-html": "report.html",
} as const;
export type ExportKind = keyof typeof EXPORT_PATH;

export const api = {
  // config and public mode
  getConfig: () => request<{ public: boolean; demo_db?: boolean }>("/api/config"),
  checkKey: (provider: Provider, key: string) =>
    request<{ models: ModelChoice[] }>("/api/public/check-key", {
      method: "POST",
      headers: { "X-Model-Provider": provider, "X-Model-Key": key },
    }),

  // workspaces
  listWorkspaces: () => request<{ workspaces: Workspace[] }>("/api/workspaces"),
  createWorkspace: (name?: string) =>
    request<Workspace>("/api/workspaces", { method: "POST", ...json(name ? { name } : {}) }),
  updateWorkspace: (wid: string, patch: { name?: string; model_key?: string }) =>
    request<Workspace>(w(wid), { method: "PATCH", ...json(patch) }),
  duplicateWorkspace: (wid: string) => request<Workspace>(`${w(wid)}/duplicate`, { method: "POST" }),
  deleteWorkspace: (wid: string) => request<void>(w(wid), { method: "DELETE" }),

  // data
  getSchema: (wid: string) => request<{ sources: SourceOut[] }>(`${w(wid)}/schema`),
  uploadFile: (wid: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ tables: LoadReport[] }>(`${w(wid)}/files`, { method: "POST", body: form });
  },
  loadSample: (wid: string) => request<{ sources: string[] }>(`${w(wid)}/samples/retail`, { method: "POST" }),
  testConnection: (config: ConnectionConfig) =>
    request<{ ok: boolean; error: string | null }>("/api/connections/test", { method: "POST", ...json(config) }),
  addConnection: (wid: string, name: string, config: ConnectionConfig) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/connections`, { method: "POST", ...json({ name, config }) }),
  addSampleDatabase: (wid: string) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/connections/sample`, { method: "POST" }),
  reconnectSource: (wid: string, name: string, password?: string) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/sources/${encodeURIComponent(name)}/reconnect`, {
      method: "POST",
      ...json(password === undefined ? {} : { password }),
    }),
  refreshSource: (wid: string, name: string) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/sources/${encodeURIComponent(name)}/refresh`, {
      method: "POST",
    }),
  removeSource: (wid: string, name: string, opts: { force?: boolean } = {}) =>
    request<void>(`${w(wid)}/sources/${encodeURIComponent(name)}${opts.force ? "?force=true" : ""}`, {
      method: "DELETE",
    }),
  getOverview: (wid: string, source: string, table: string) =>
    request<Overview>(`${w(wid)}/overview?source=${encodeURIComponent(source)}&table=${encodeURIComponent(table)}`),

  // combined datasets
  listDatasets: (wid: string) => request<{ datasets: DatasetOut[] }>(`${w(wid)}/datasets`),
  createDataset: (wid: string, recipe: Recipe) =>
    request<DatasetOut>(`${w(wid)}/datasets`, { method: "POST", ...json(recipe) }),
  /** ``confirmBreaking``: save even though datasets that read this one lose columns they use. */
  updateDataset: (wid: string, id: string, recipe: Recipe, confirmBreaking = false) =>
    request<DatasetOut>(`${w(wid)}/datasets/${encodeURIComponent(id)}${confirmBreaking ? "?confirm_breaking=true" : ""}`, {
      method: "PUT",
      ...json(recipe),
    }),
  deleteDataset: (wid: string, id: string) =>
    request<void>(`${w(wid)}/datasets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  previewDataset: (wid: string, recipe: Recipe, editingId?: string) =>
    request<PreviewOut>(`${w(wid)}/datasets/preview${editingId ? `?id=${encodeURIComponent(editingId)}` : ""}`, {
      method: "POST",
      ...json(recipe),
    }),
  columnTypes: (wid: string, ref: Ref) =>
    request<{ columns: { name: string; type: ColType }[] }>(`${w(wid)}/datasets/columns`, { method: "POST", ...json({ ref }) }),
  suggestKeys: (wid: string, left: Ref, right: Ref) =>
    request<SuggestOut>(`${w(wid)}/datasets/suggest`, { method: "POST", ...json({ left, right }) }),
  refreshDataset: (wid: string, id: string) =>
    request<{ datasets: DatasetOut[] }>(`${w(wid)}/datasets/${encodeURIComponent(id)}/refresh`, { method: "POST" }),
  refreshSnapshots: (wid: string) =>
    request<{ datasets: DatasetOut[] }>(`${w(wid)}/snapshots/refresh`, { method: "POST" }),
  getDataMap: (wid: string) => request<DataMap>(`${w(wid)}/datamap`),
  saveDataMapLayout: (wid: string, positions: Record<string, [number, number]>) =>
    request<void>(`${w(wid)}/datamap/layout`, { method: "PUT", ...json({ positions }) }),

  // briefing
  getBriefing: (wid: string) => request<BriefingStatus>(`${w(wid)}/briefing`),
  regenerateBriefing: (wid: string) => request<void>(`${w(wid)}/briefing/regenerate`, { method: "POST" }),

  // questions and board
  /** `busy`: the workspace is still answering a question (a stream may have dropped while it ran). */
  getQuestions: (wid: string) => request<{ questions: QuestionRecord[]; busy?: boolean }>(`${w(wid)}/questions`),
  dashboard: (wid: string, query: DashboardQuery) =>
    request<Dashboard>(`${w(wid)}/dashboard`, { method: "POST", ...json(query) }),
  getInsights: (wid: string) => request<{ insights: Insight[] }>(`${w(wid)}/insights`),
  createInsight: (wid: string, body: { title: string; block: UIBlock; question_id?: string | null; note?: string | null }) =>
    request<Insight>(`${w(wid)}/insights`, { method: "POST", ...json(body) }),
  patchInsight: (wid: string, id: string, patch: { title?: string; note?: string; order?: number }) =>
    request<Insight>(`${w(wid)}/insights/${id}`, { method: "PATCH", ...json(patch) }),
  deleteInsight: (wid: string, id: string) => request<void>(`${w(wid)}/insights/${id}`, { method: "DELETE" }),
  reorderInsights: (wid: string, ids: string[]) =>
    request<void>(`${w(wid)}/insights/order`, { method: "PUT", ...json({ ids }) }),

  // business context
  getContext: (wid: string) => request<WorkspaceContext>(`${w(wid)}/context`),
  saveContext: (wid: string, edit: ContextEdit) =>
    request<WorkspaceContext>(`${w(wid)}/context`, { method: "PUT", ...json(edit) }),
  verifyAnswer: (wid: string, questionId: string) =>
    request<WorkspaceContext>(`${w(wid)}/context/verified`, { method: "POST", ...json({ question_id: questionId }) }),
  removeVerified: (wid: string, id: string) =>
    request<WorkspaceContext>(`${w(wid)}/context/verified/${encodeURIComponent(id)}`, { method: "DELETE" }),
  draftColumns: (wid: string, source: string, table: string) =>
    request<ColumnDraft>(`${w(wid)}/context/draft`, { method: "POST", ...json({ source, table }) }),

  // exports
  exportUrl: (wid: string, kind: ExportKind) => `${w(wid)}/export/${EXPORT_PATH[kind]}`,

  // preferences
  getPreferences: () => request<Preferences>("/api/preferences"),
  patchPreferences: (patch: Partial<Preferences>) => request<Preferences>("/api/preferences", { method: "PATCH", ...json(patch) }),

  // asking
  streamAsk,

  // models and credentials
  models: () => request<{ default: string; choices: ModelChoice[] }>("/api/models"),
  allModels: () => request<{ models: ModelInfo[] }>("/api/models/all"),
  credentials: () => request<{ providers: Record<string, ProviderStatus> }>("/api/credentials"),
  setApiKey: (provider: string, apiKey: string) =>
    request<{ ok: boolean }>(`/api/credentials/${provider}/api-key`, { method: "PUT", ...json({ api_key: apiKey }) }),
  removeCredentials: (provider: string, kind?: string) =>
    request<void>(`/api/credentials/${provider}${kind ? `?kind=${kind}` : ""}`, { method: "DELETE" }),
  chatgptStart: () => request<{ authorize_url: string }>("/api/auth/chatgpt/start", { method: "POST" }),
  grokStart: () =>
    request<{ verification_uri: string; verification_uri_complete?: string; user_code: string; interval: number }>(
      "/api/auth/grok/start",
      { method: "POST" },
    ),
  grokStatus: () => request<{ status: "pending" | "approved" | "denied" | "expired" }>("/api/auth/grok/status"),
  logout: (provider: string) => request<{ ok: boolean }>(`/api/auth/${provider}/logout`, { method: "POST" }),
};
