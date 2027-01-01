// Mirrors the backend's pydantic models (adsci.*). Keep in sync with the API.

export type Metric = { label: string; value: string; detail?: string | null };
export type TableBlock = { type: "table"; columns: string[]; rows: unknown[][]; total_rows: number };
export type TextBlock = { type: "text"; text: string; format: "plain" | "markdown" };
export type ChartBlock = { type: "chart"; figure: PlotlyFigure; title?: string | null };
export type ImageBlock = { type: "image"; png_b64: string };
export type MetricsBlock = { type: "metrics"; items: Metric[] };
export type ErrorBlock = { type: "error"; message: string; detail?: string | null };
export type UIBlock = TableBlock | TextBlock | ChartBlock | ImageBlock | MetricsBlock | ErrorBlock;
export type PlotlyFigure = { data: Record<string, unknown>[]; layout?: Record<string, unknown> };

export type ColumnInfo = { name: string; dtype: string; nullable: boolean; original_name?: string | null };
export type TableInfo = { name: string; columns: ColumnInfo[]; row_count?: number | null; original_name?: string | null };
export type SourceOut = {
  name: string;
  kind: "file" | "database" | "combined";
  dialect?: string;
  status: "ok" | "unavailable";
  error?: string | null;
  tables: TableInfo[];
};
export type SourceInfo = SourceOut;
export type LoadReport = { table: string; rows: number; warnings: string[] };

export type Engine = "postgresql" | "mysql" | "sqlite" | "mssql" | "snowflake" | "bigquery";
export type ConnectionConfig = {
  engine: Engine;
  host?: string;
  port?: number;
  database?: string;
  username?: string;
  password?: string;
  ssl?: boolean;
  account?: string;
  warehouse?: string;
  role?: string;
  db_schema?: string;
  project?: string;
  dataset?: string;
  credentials_json?: string;
  url?: string;
};

export type Provider = "anthropic" | "openai" | "xai";
export type ModelInfo = {
  id: string;
  provider: Provider | "fake";
  family: string;
  display_name: string;
  created?: string | null;
  supports_tools: boolean;
};
export type ChoiceKey = "opus" | "sonnet" | "gpt" | "grok";
export type ModelChoice = {
  key: ChoiceKey;
  label: string;
  model: ModelInfo;
  available: boolean;
  reason?: string | null;
  billed_to?: string | null;
};
export type ProviderStatus = {
  configured: boolean;
  kind?: string | null;
  masked?: string | null;
  account_label?: string | null;
  has_api_key: boolean;
  has_subscription: boolean;
  from_env: boolean;
  subscription_supported: boolean;
  subscription_experimental: boolean;
  subscription_available: boolean;
  subscription_note: string;
};

export type Usage = { input_tokens: number; output_tokens: number; cost_usd?: number | null; billed_to: string };
export type UserAction = "update_credentials" | "switch_model" | "retry" | "none";

export type AgentEvent =
  | { type: "model"; question_id: string; model: ModelInfo; billed_to?: string | null }
  | { type: "text_delta"; text: string }
  | { type: "plan"; text: string }
  | { type: "note"; text: string }
  | {
      type: "step_start";
      step_id: string;
      tool: string;
      purpose?: string | null;
      code?: string | null;
      language?: "sql" | "python" | null;
      args: Record<string, unknown>;
      hypothesis_id?: string | null;
    }
  | {
      type: "step_output";
      step_id: string;
      blocks: UIBlock[];
      is_error: boolean;
      duration_s: number;
      code?: string | null;
      language?: "sql" | "python" | null;
    }
  | { type: "investigation"; finding: string; hypotheses: Hypothesis[] }
  | { type: "hypothesis"; hypothesis: Hypothesis }
  | { type: "answer_start" }
  | { type: "answer"; text: string; revised: boolean }
  | { type: "verification"; status: "verified" | "warnings"; ungrounded: string[]; issues: string[]; notes: string[] }
  | { type: "usage"; usage: Usage; model_id: string }
  | { type: "done"; question_id: string; answer: string; steps: number }
  | { type: "error"; message: string; user_action: UserAction };

export type Insight = {
  id: string;
  question_id?: string | null;
  title: string;
  block: UIBlock;
  note?: string | null;
  order: number;
  created_at: string;
};

export type DataQualityWarning = { column: string | null; kind: string; message: string };
export type Overview = {
  metrics: Metric[];
  warnings: DataQualityWarning[];
  distributions: ChartBlock[];
  correlation: ChartBlock | null;
  columns: { name: string; semantic: string; missing_pct: number; n_unique: number }[];
  sampled: boolean;
  /** The first rows (at most 200) as JSON-safe values. */
  preview: { columns: string[]; rows: unknown[][] };
};

export type StepRecord = {
  step_id: string;
  tool: string;
  purpose?: string | null;
  code?: string | null;
  language?: string | null;
  blocks: UIBlock[];
  is_error: boolean;
  /** Investigate mode: "scope", "H1"…, or "report". */
  hypothesis_id?: string | null;
};

export type AskMode = "ask" | "investigate";
export type Verdict = "supported" | "partly" | "rejected" | "inconclusive";
/** Investigate mode: one explanation that was tested, and what the evidence said. */
export type Hypothesis = {
  id: string;
  title: string;
  why: string;
  test: string;
  status: "pending" | "running" | "done" | "failed";
  verdict?: Verdict | null;
  confidence?: "high" | "medium" | "low" | null;
  impact: string;
  summary: string;
  detail: string;
  error?: string | null;
};
export type Investigation = { finding: string; hypotheses: Hypothesis[] };
export type QuestionRecord = {
  id: string;
  question: string;
  model_id: string;
  plan?: string | null;
  steps: StepRecord[];
  answer: string;
  verification?: { status: "verified" | "warnings"; ungrounded: string[]; issues: string[]; notes: string[] } | null;
  mode?: AskMode;
  investigation?: Investigation | null;
};

export type Workspace = {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
  model_key?: string | null;
};

export type FindingKind = "trend" | "seasonality" | "anomalies" | "group_difference" | "drivers" | "ab_test" | "data_quality";
export type Finding = {
  id: string;
  kind: FindingKind;
  label: string;
  value: string;
  title: string;
  text: string;
  metrics: Record<string, boolean | number | string | unknown[]>;
  evidence: Record<string, unknown>;
  chart: PlotlyFigure | null;
  importance: number;
  source: string;
  table: string;
  method: string;
};
export type Briefing = {
  fingerprint: string;
  created_at: string;
  headline: string;
  subtitle: string;
  findings: Finding[];
  worded_by: "template" | "model";
  model_id?: string | null;
};
export type BriefingStatus = {
  state: "empty" | "running" | "ready" | "error";
  briefing: Briefing | null;
  error: string | null;
};
export type Preferences = { ai_briefing: boolean };

export type AnswerStartEvent = Extract<AgentEvent, { type: "answer_start" }>;

// Combined datasets (adsci.combine). Recipes forbid unknown keys on the server: never send extra fields.
export type ColType = "number" | "text" | "date" | "bool";
export type Bucket = "day" | "week" | "month" | "quarter" | "year";
export type Agg = "sum" | "mean" | "count" | "min" | "max";
export type Op =
  | "="
  | "!="
  | ">"
  | ">="
  | "<"
  | "<="
  | "between"
  | "in"
  | "contains"
  | "is_empty"
  | "not_empty";
export type Scalar = string | number | boolean | null;
export type Ref = { source: string; table: string } | { dataset: string };
export type Condition = { column: string; op: Op; value?: Scalar | Scalar[] };
export type GroupKey = { column: string; bucket?: Bucket | null };
export type Measure = { column: string; agg: Agg };
export type Summarize = { by: GroupKey[]; measures: Measure[] };
export type RecipeInput = { ref: Ref; filter: Condition[]; summarize: Summarize | null };
export type KeyPair = { left: string; right: string };
export type Recipe = {
  name: string;
  kind: "join" | "stack";
  inputs: RecipeInput[];
  keys: KeyPair[];
  keep: "matches" | "left" | "all";
  normalize: boolean;
};

export type SnapshotInfo = {
  key: string;
  source: string;
  table: string;
  taken_at: string;
  rows: number;
  truncated: boolean;
  total_rows: number | null;
  error?: string | null;
};
export type DatasetStatus = "ok" | "partial" | "broken";
export type DatasetOut = {
  id: string;
  name: string;
  /** Its view's name: the table in the `combined` source. */
  slug: string;
  recipe: Recipe;
  status: DatasetStatus;
  problem?: string | null;
  rows: number | null;
  snapshots: SnapshotInfo[];
  updated_at: string;
};
export type MatchStats = {
  left_matched: number;
  left_total: number;
  right_matched: number;
  right_total: number;
  max_fanout: number;
};
export type PreviewOut = {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  match: MatchStats | null;
  warnings: string[];
  estimated_rows: number;
  /** Editing: output columns the edit drops or adds, and the datasets the drop leaves Broken. */
  removed_columns?: string[];
  added_columns?: string[];
  breaks?: string[];
};
export type Suggestion = {
  left: string;
  right: string;
  score: number;
  overlap: number;
  left_bucket?: Bucket | null;
  right_bucket?: Bucket | null; // exactly one bucket is set for a date-grain pair
  reason: string;
};
export type SummarizeHint = { side: "left" | "right"; by: GroupKey[]; measures: Measure[]; reason: string };
export type SuggestOut = { suggestions: Suggestion[]; summarize: SummarizeHint | null };

export type MapColumn = { name: string; type: ColType; key_like: boolean };
export type MapCard = {
  source: string;
  kind: "file" | "database" | "combined";
  dialect: string;
  table: string;
  name: string;
  rows: number | null;
  columns: MapColumn[];
  snapshot?: SnapshotInfo | null;
  dataset_id?: string | null;
  status: "ok" | "partial" | "broken" | "unavailable";
  problem?: string | null;
};
export type MapEndpoint = { source: string; table: string; column?: string | null; key?: string | null };
export type MapLink = { dataset_id: string; from: MapEndpoint; to: MapEndpoint; kind: "input" | "key" };
export type DataMap = {
  cards: MapCard[];
  links: MapLink[];
  layout: { positions: Record<string, [number, number]> };
};

// ---------------------------------------------------------------------------------------------- dashboard

export type DashAgg = "sum" | "mean" | "count";
export type DashGrain = "day" | "week" | "month" | "quarter" | "year";
export type DashFormat = "money" | "number" | "percent" | "count";
export type DashFilter = { column: string; values: (string | number | boolean)[] };
export type DashboardQuery = {
  source?: string;
  table?: string;
  filters?: DashFilter[];
  date_from?: string | null;
  date_to?: string | null;
  measure?: string | null;
  agg?: DashAgg | null;
  grain?: DashGrain | null;
  split?: string | null;
  reload?: boolean;
};
export type DashKpi = {
  id: string;
  label: string;
  value: number | null;
  format: DashFormat;
  delta: number | null;
  delta_label: string | null;
  spark: (number | null)[] | null;
  of?: number | null;
};
export type DashSeries = { name: string; points: [string, number | null][] };
export type DashTrend = {
  date: string;
  grain: DashGrain;
  split: string | null;
  series: DashSeries[];
  min: string;
  max: string;
  partial_last: boolean;
};
export type DashBreakdown = {
  column: string;
  bars: { label: string; value: number | null; share: number | null }[];
  other: number | null;
  levels: number;
  selected: string[];
  /** The column names periods ("2024-03"): the bars are the latest periods in time order, with no Other bar. */
  timeline?: boolean;
};
export type DashDistribution = {
  column: string;
  bins: { lo: number; hi: number; count: number }[];
  stats: Record<"mean" | "median" | "p25" | "p75" | "min" | "max" | "std", number | null>;
  count: number;
  clipped: number;
  format: DashFormat;
};
export type DashCorrelation = { columns: string[]; matrix: (number | null)[][] };
export type DashScatter = {
  x: string;
  y: string;
  r: number | null;
  slope: number | null;
  intercept: number | null;
  color: string | null;
  n: number;
  points: [number | null, number | null, string | null][];
};
export type DashPivot = {
  kind: "categories" | "calendar";
  rows_label: string;
  cols_label: string;
  rows: string[];
  cols: string[];
  matrix: (number | null)[][];
};
export type DashQuality = {
  columns: number;
  duplicates: number;
  missing: { column: string; pct: number }[];
  types: Record<string, number>;
  complete: number | null;
};
export type Dashboard =
  | { empty: true; source: null; table: null }
  | {
      empty: false;
      source: string;
      table: string;
      table_rows: number | null;
      sampled: boolean;
      rows: number;
      sample_rows: number;
      columns: { numeric: string[]; category: string[]; date: string[]; id: string[] };
      measure: string | null;
      agg: DashAgg;
      format: DashFormat;
      date: string | null;
      grain: DashGrain | null;
      split: string | null;
      filters: DashFilter[];
      date_from: string | null;
      date_to: string | null;
      kpis: DashKpi[];
      trend: DashTrend | null;
      breakdowns: DashBreakdown[];
      distributions: DashDistribution[];
      correlation: DashCorrelation | null;
      scatter: DashScatter | null;
      pivot: DashPivot | null;
      quality: DashQuality;
    };

// business context
export type MetricDef = {
  id?: string;
  name: string;
  definition: string;
  sql?: string | null;
  source?: string | null;
  unit?: string | null;
};
export type ColumnNote = { source: string; table: string; column: string; description: string };
export type VerifiedQuery = { source?: string | null; sql: string; language?: "sql" | "python" };
export type VerifiedAnswer = {
  id: string;
  question: string;
  answer: string;
  queries: VerifiedQuery[];
  question_id?: string | null;
  model_id?: string | null;
  created_at: string;
};
/** The parts of the business context the user edits on the Context page. */
export type ContextEdit = { about: string; rules: string[]; metrics: MetricDef[]; columns: ColumnNote[] };
export type WorkspaceContext = ContextEdit & { verified: VerifiedAnswer[]; updated_at?: string | null };
export type ColumnDraft = { source: string; table: string; columns: Record<string, string>; sampled: boolean };
