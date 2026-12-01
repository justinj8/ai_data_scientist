import { streamAsk } from "./sse";
import type {
  BriefingStatus,
  ConnectionConfig,
  Insight,
  LoadReport,
  ModelChoice,
  ModelInfo,
  Overview,
  Preferences,
  ProviderStatus,
  QuestionRecord,
  SourceOut,
  TableInfo,
  UIBlock,
  Workspace,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body instanceof FormData ? init.headers : { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    let message = `Request failed (${res.status}).`;
    try {
      const detail = (await res.json()).detail;
      if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail)) message = detail.map((d) => d.msg).join("; ");
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) return undefined as T;
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("json") ? res.json() : res.text()) as Promise<T>;
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

const w = (wid: string) => `/api/workspaces/${wid}`;

export const api = {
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
  reconnectSource: (wid: string, name: string, password?: string) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/sources/${encodeURIComponent(name)}/reconnect`, {
      method: "POST",
      ...json(password === undefined ? {} : { password }),
    }),
  refreshSource: (wid: string, name: string) =>
    request<{ name: string; tables: TableInfo[] }>(`${w(wid)}/sources/${encodeURIComponent(name)}/refresh`, {
      method: "POST",
    }),
  removeSource: (wid: string, name: string) =>
    request<void>(`${w(wid)}/sources/${encodeURIComponent(name)}`, { method: "DELETE" }),
  getOverview: (wid: string, source: string, table: string) =>
    request<Overview>(`${w(wid)}/overview?source=${encodeURIComponent(source)}&table=${encodeURIComponent(table)}`),

  // briefing
  getBriefing: (wid: string) => request<BriefingStatus>(`${w(wid)}/briefing`),
  regenerateBriefing: (wid: string) => request<void>(`${w(wid)}/briefing/regenerate`, { method: "POST" }),

  // questions and board
  getQuestions: (wid: string) => request<{ questions: QuestionRecord[] }>(`${w(wid)}/questions`),
  getInsights: (wid: string) => request<{ insights: Insight[] }>(`${w(wid)}/insights`),
  createInsight: (wid: string, body: { title: string; block: UIBlock; question_id?: string | null; note?: string | null }) =>
    request<Insight>(`${w(wid)}/insights`, { method: "POST", ...json(body) }),
  patchInsight: (wid: string, id: string, patch: { title?: string; note?: string; order?: number }) =>
    request<Insight>(`${w(wid)}/insights/${id}`, { method: "PATCH", ...json(patch) }),
  deleteInsight: (wid: string, id: string) => request<void>(`${w(wid)}/insights/${id}`, { method: "DELETE" }),
  reorderInsights: (wid: string, ids: string[]) =>
    request<void>(`${w(wid)}/insights/order`, { method: "PUT", ...json({ ids }) }),

  // exports
  exportUrl: (wid: string, kind: "notebook" | "report") => `${w(wid)}/export/${kind}`,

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
