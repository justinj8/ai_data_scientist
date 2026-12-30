import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownRight, ArrowUpRight, ChevronDown, Database, FlaskConical, Pin, RefreshCw, Upload, X } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState, type ComponentProps, type CSSProperties, type ReactNode } from "react";
import { toast } from "sonner";
import { api, ApiError } from "../../api/client";
import type { Dashboard, DashAgg, DashBreakdown, DashDistribution, DashFormat, DashGrain, DashKpi, PlotlyFigure } from "../../api/types";
import { resolveFigure } from "../../components/chartTheme";
import type { ChartPoint } from "../../components/PlotlyChart";
import { loadPlotly } from "../../components/chartLibrary";
import type { ViewProps } from "../../shell/views";
import { useDataActions } from "../../shell/useDataActions";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { IconButton } from "../../ui/IconButton";
import { Shimmer } from "../../ui/Shimmer";
import { Spinner } from "../../ui/Spinner";
import { dataSignature, hasData } from "../briefing/briefingState";
import { CARD_SURFACE } from "../briefing/FindingCard";
import { useCatalog } from "../combine/catalog";
import {
  barHeight,
  breakdownFigure,
  correlationFigure,
  histogramFigure,
  missingFigure,
  OTHER_KEY,
  pivotFigure,
  scatterFigure,
  trendFigure,
} from "./figures";
import { capitalize, formatDelta, formatExact, formatPeriod, formatValue, human, measureLabel } from "./format";
import {
  clearFilters,
  EMPTY_STATE,
  filterCount,
  forTable,
  removeFilter,
  setRange,
  toggleValue,
  toQuery,
  type DashState,
} from "./query";
import { useCountUp } from "../../ui/entrance";
import { Sparkline } from "./Sparkline";
import { concentration, direction, trendSummary, type TrendSummary } from "./insights";

// Loaded on first use, as in the other views: a static import would list the chart chunk in the entry
// bundle's preload map.
const LazyChart = lazy(() => import("../../components/PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

function PlotlyChart(props: ComponentProps<typeof LazyChart>) {
  return (
    <Suspense fallback={<Shimmer className="w-full" style={{ height: props.height }} />}>
      {/* Dashboard charts glide to their new values when a filter or setting changes. */}
      <LazyChart animate {...props} />
    </Suspense>
  );
}

type Ready = Extract<Dashboard, { empty: false }>;

const ICON = { size: 15, strokeWidth: 1.75 } as const;
const GRAINS = ["day", "week", "month", "quarter", "year"] as const;

// Each workspace's dashboard state outlives the tab: switching to Ask and back keeps the filters.
const memory = new Map<string, DashState>();

/** The Dashboard: an automatic, cross-filtering overview of one table or combined dataset. */
export default function DashboardView({ wid }: ViewProps) {
  const qc = useQueryClient();
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sources = schema.data?.sources;
  const withData = sources ? hasData(sources) : false;
  // Any data change (upload, refresh, a new dataset) asks again.
  const signature = sources ? dataSignature(sources) : "";

  const [state, setStateRaw] = useState<DashState>(() => memory.get(wid) ?? EMPTY_STATE);
  const update = (f: (s: DashState) => DashState) =>
    setStateRaw((prev) => {
      const next = f(prev);
      memory.set(wid, next);
      return next;
    });

  const query = toQuery(state);
  const key = ["dashboard", wid, signature, query];
  const dash = useQuery({
    queryKey: key,
    queryFn: () => api.dashboard(wid, query),
    enabled: withData,
    placeholderData: keepPreviousData, // filters change the numbers in place instead of flashing a skeleton
    staleTime: 60_000,
    retry: false,
  });
  const reload = useMutation({
    mutationFn: () => api.dashboard(wid, { ...query, reload: true }),
    onSuccess: (d) => qc.setQueryData(key, d),
  });
  // There is data, so there will be charts: start fetching Plotly (~1.4 MB) now, while the dashboard is
  // still being built, rather than after the first chart mounts. A failed load is retried by the charts.
  useEffect(() => {
    if (withData) loadPlotly().catch(() => {});
  }, [withData]);

  if (schema.isPending) return null;
  if (schema.error) return <Problem title="Couldn't read your data" detail={schema.error.message} onRetry={() => void schema.refetch()} />;
  if (!withData) return <NoData wid={wid} />;
  if (dash.error && !dash.data) {
    const gone = dash.error instanceof ApiError && (dash.error.status === 404 || dash.error.status === 422);
    return (
      <Problem
        title={gone ? "That view isn't available any more" : "Couldn't build the dashboard"}
        detail={dash.error.message}
        onRetry={
          gone
            ? () => {
                update(() => EMPTY_STATE);
                // The automatic dashboard may be the query that failed: ask again rather than show the cached error.
                void qc.resetQueries({ queryKey: ["dashboard", wid] });
              }
            : () => void dash.refetch()
        }
        retryLabel={gone ? "Show the main table" : "Try again"}
      />
    );
  }
  if (!dash.data) return <Skeleton />;
  if (dash.data.empty) return <NoData wid={wid} />;

  return (
    <Board
      wid={wid}
      d={dash.data}
      state={state}
      update={update}
      busy={dash.isFetching || reload.isPending}
      stale={dash.isPlaceholderData}
      error={dash.error?.message ?? null}
      onReload={() => reload.mutate()}
    />
  );
}

// ---------------------------------------------------------------------------------------------- the board

function Board({
  wid,
  d,
  state,
  update,
  busy,
  stale,
  error,
  onReload,
}: {
  wid: string;
  d: Ready;
  state: DashState;
  update: (f: (s: DashState) => DashState) => void;
  busy: boolean;
  stale: boolean;
  error: string | null;
  onReload: () => void;
}) {
  const catalog = useCatalog(wid);
  const tableOption = catalog.options.find((o) => o.inspect.source === d.source && o.inspect.table === d.table);
  const title = tableOption?.label ?? d.table;
  const pin = usePin(wid);
  const onBar = (column: string) => (p: ChartPoint) => {
    const label = Array.isArray(p.customdata) ? String(p.customdata[0]) : String(p.y);
    if (label !== OTHER_KEY) update((s) => toggleValue(s, column, label));
  };
  const n = filterCount(state);
  const measure = measureLabel(d.measure, d.agg);
  // Figures are memoised on the slice of the response they draw. The Board re-renders on every fetch (the busy
  // spinner, the faded stale state), and a new figure object makes its chart run a full Plotly redraw; an
  // unchanged slice keeps the same figure, so only the charts whose data changed redraw. React Query keeps
  // unchanged parts of a refetched response as the same objects.
  const { trend, correlation, scatter, pivot, quality, format, agg } = d;
  // The trend can carry a trailing average: a quarter's worth of months, a month of weeks, a week of days.
  const [smooth, setSmooth] = useState(false);
  const span = trend ? SMOOTH_WINDOW[trend.grain] : 0;
  const canSmooth = Boolean(trend && trend.series.length === 1 && trend.series[0].points.length > span + 1);
  const trendFig = useMemo(
    () =>
      trend &&
      trendFigure(trend, { format, measure: d.measure, agg, from: d.date_from, to: d.date_to, smooth: smooth && canSmooth ? span : 0 }),
    [trend, format, d.measure, agg, d.date_from, d.date_to, smooth, canSmooth, span],
  );
  const summary = useMemo(() => trend && trendSummary(trend), [trend]);
  const correlationFig = useMemo(() => correlation && correlationFigure(correlation), [correlation]);
  const scatterFig = useMemo(() => scatter && scatterFigure(scatter), [scatter]);
  const pivotFig = useMemo(() => pivot && pivotFigure(pivot, format), [pivot, format]);
  const missingFig = useMemo(() => missingFigure(quality), [quality]);

  return (
    <div className="pt-[26px]" aria-busy={busy}>
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div className="min-w-0">
          <h1 className="t-title truncate text-[30px] leading-[36px] text-label">{title}</h1>
          <p className="t-callout mt-0.5 text-secondary tabular-nums">
            {d.rows.toLocaleString("en-US")} {d.rows === 1 ? "row" : "rows"}
            {n > 0 && <> of {d.sample_rows.toLocaleString("en-US")}</>}
            {" · "}
            {d.quality.columns} columns
            {d.sampled && <> · first {d.sample_rows.toLocaleString("en-US")} rows</>}
          </p>
        </div>
        <div className="flex items-center gap-1">
          {busy && <Spinner size={14} label="Updating" />}
          <IconButton label="Reload the data" onClick={onReload} disabled={busy}>
            <RefreshCw {...ICON} />
          </IconButton>
        </div>
      </header>

      <Controls d={d} state={state} update={update} options={catalog.options} />

      <FilterBar d={d} state={state} update={update} />
      {error && (
        <p role="alert" className="t-callout mt-2 text-red">
          {error}
        </p>
      )}

      <div className={`transition-opacity duration-200 ${stale ? "opacity-60" : ""}`}>
        <Kpis kpis={d.kpis} />

        {d.trend && trendFig && (
          <Card
            title={`${measure} over time`}
            subtitle={`By ${d.trend.grain}${d.trend.split ? `, split by ${human(d.trend.split)}` : ""} · drag across the chart to filter dates`}
            onPin={() => pin(`${measure} over time`, trendFig)}
            className="mt-4"
          >
            <PlotlyChart
              figure={trendFig}
              height={300}
              onSelectX={(r) => r && update((s) => setRange(s, r))}
            />
            {summary && (
              <TrendFacts
                s={summary}
                grain={d.trend.grain}
                format={d.format}
                smooth={canSmooth ? { on: smooth, window: span, toggle: () => setSmooth((v) => !v) } : null}
              />
            )}
          </Card>
        )}

        {d.breakdowns.length > 0 && (
          <Section title="Breakdowns" hint="Click a bar to filter everything by it">
            {d.breakdowns.map((b) => (
              <BreakdownCard key={b.column} b={b} format={d.format} agg={d.agg} measure={measure} pin={pin} onBar={onBar(b.column)} />
            ))}
          </Section>
        )}

        {d.distributions.length > 0 && (
          <Section title="Distributions" hint="Dotted line: median">
            {d.distributions.map((dist, i) => (
              <DistributionCard key={dist.column} dist={dist} index={i} pin={pin} />
            ))}
          </Section>
        )}

        {(d.correlation || d.scatter) && (
          <Section title="Relationships">
            {d.correlation && correlationFig && (
              <Card
                title="How the numbers move together"
                subtitle="Correlation: 1 rises together, −1 opposite, 0 unrelated"
                onPin={() => pin("Correlation matrix", correlationFig)}
              >
                <PlotlyChart figure={correlationFig} height={Math.max(220, 34 * d.correlation.columns.length + 70)} />
              </Card>
            )}
            {d.scatter && scatterFig && (
              <Card
                title={`${capitalize(human(d.scatter.y))} vs ${human(d.scatter.x)}`}
                subtitle={`Strongest pair · r = ${d.scatter.r?.toFixed(2) ?? "—"}${d.scatter.n > d.scatter.points.length ? ` · ${d.scatter.points.length.toLocaleString("en-US")} of ${d.scatter.n.toLocaleString("en-US")} points` : ""}`}
                onPin={() => pin(`${human(d.scatter!.y)} vs ${human(d.scatter!.x)}`, scatterFig)}
              >
                <PlotlyChart figure={scatterFig} height={Math.max(220, 34 * (d.correlation?.columns.length ?? 4) + 70)} />
              </Card>
            )}
          </Section>
        )}

        {d.pivot && pivotFig && (
          <Card
            title={
              d.pivot.kind === "calendar"
                ? `${measure} by weekday and ${d.pivot.cols_label}`
                : `${measure} by ${human(d.pivot.rows_label)} and ${human(d.pivot.cols_label)}`
            }
            subtitle={d.pivot.kind === "calendar" ? "When it happens" : "Where it concentrates"}
            onPin={() => pin(`${measure} heatmap`, pivotFig)}
            className="mt-4"
          >
            <PlotlyChart figure={pivotFig} height={Math.max(200, 36 * d.pivot.rows.length + 50)} />
          </Card>
        )}

        <Section title="Data quality">
          <Card title="Completeness" subtitle={`${d.sample_rows.toLocaleString("en-US")} rows read`}>
            <Quality d={d} />
          </Card>
          <Card title="Missing values" subtitle={d.quality.missing.length ? "Share of rows with no value" : "Every column is filled in"}>
            {d.quality.missing.length ? (
              <PlotlyChart figure={missingFig} height={barHeight(d.quality.missing.length)} />
            ) : (
              <Empty>No missing values.</Empty>
            )}
          </Card>
        </Section>
      </div>
    </div>
  );
}

type Pin = (title: string, figure: PlotlyFigure) => void;

function BreakdownCard({
  b,
  format,
  agg,
  measure,
  pin,
  onBar,
}: {
  b: DashBreakdown;
  format: DashFormat;
  agg: DashAgg;
  measure: string;
  pin: Pin;
  onBar: (p: ChartPoint) => void;
}) {
  const t = `${measure} by ${human(b.column)}`;
  const fig = useMemo(() => breakdownFigure(b, format, agg), [b, format, agg]);
  // Shares of a total only mean something for totals and counts, not averages.
  const spread = useMemo(() => concentration(b), [b]);
  return (
    <Card
      title={t}
      subtitle={b.levels > b.bars.length ? `${b.timeline ? "Latest" : "Top"} ${b.bars.length} of ${b.levels}` : `${b.levels} ${b.levels === 1 ? "value" : "values"}`}
      onPin={() => pin(t, fig)}
      active={b.selected.length > 0}
    >
      {b.bars.length ? (
        <PlotlyChart figure={fig} height={barHeight(b.bars.length + (b.other != null ? 1 : 0))} onPointClick={onBar} />
      ) : (
        <Empty>No rows match the other filters.</Empty>
      )}
      {spread && agg !== "mean" && (
        <p className="mt-1 text-[12px] leading-4 text-secondary">
          {spread.half === 1
            ? `${b.bars[0]?.label ?? "The top value"} alone makes ${formatShare(spread.halfShare)} of the total`
            : `The top ${spread.half} make ${formatShare(spread.halfShare)} of the total`}
          {spread.lead != null && spread.lead >= 0.05 && <>, and the leader is {formatShare(spread.lead)} ahead of the next</>}.
        </p>
      )}
    </Card>
  );
}

function DistributionCard({ dist, index, pin }: { dist: DashDistribution; index: number; pin: Pin }) {
  const fig = useMemo(() => histogramFigure(dist, index), [dist, index]);
  return (
    <Card
      title={capitalize(human(dist.column))}
      subtitle={`${dist.count.toLocaleString("en-US")} values`}
      onPin={() => pin(`Distribution of ${human(dist.column)}`, fig)}
    >
      <PlotlyChart figure={fig} height={200} />
      <Stats
        items={[
          ["Median", formatValue(dist.stats.median, dist.format)],
          ["Mean", formatValue(dist.stats.mean, dist.format)],
          ["Middle half", `${formatValue(dist.stats.p25, dist.format)} – ${formatValue(dist.stats.p75, dist.format)}`],
          ["Range", `${formatValue(dist.stats.min, dist.format)} – ${formatValue(dist.stats.max, dist.format)}`],
        ]}
      />
      {dist.clipped > 0 && (
        <p className="t-caption mt-1 text-tertiary">{dist.clipped.toLocaleString("en-US")} extreme values sit outside the chart.</p>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------------------------- controls

function Controls({
  d,
  state,
  update,
  options,
}: {
  d: Ready;
  state: DashState;
  update: (f: (s: DashState) => DashState) => void;
  options: ReturnType<typeof useCatalog>["options"];
}) {
  const groups = [...new Set(options.map((o) => o.group))];
  const current = `${d.source}\u0000${d.table}`;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2" role="group" aria-label="Dashboard options">
      <Picker
        label="Table"
        value={current}
        onChange={(v) => {
          const [source, table] = v.split("\u0000");
          update(() => forTable(source, table));
        }}
      >
        {!options.some((o) => `${o.inspect.source}\u0000${o.inspect.table}` === current) && <option value={current}>{d.table}</option>}
        {groups.map((g) => (
          <optgroup key={g} label={g}>
            {options
              .filter((o) => o.group === g)
              .map((o) => (
                <option key={o.key} value={`${o.inspect.source}\u0000${o.inspect.table}`}>
                  {o.label}
                </option>
              ))}
          </optgroup>
        ))}
      </Picker>
      <Picker
        label="Measure"
        value={d.agg === "count" ? "" : (d.measure ?? "")}
        onChange={(v) => update((s) => ({ ...s, measure: v || null, agg: v ? (s.agg === "count" ? null : s.agg) : "count" }))}
      >
        <option value="">Rows (count)</option>
        {d.columns.numeric.map((c) => (
          <option key={c} value={c}>
            {human(c)}
          </option>
        ))}
      </Picker>
      {d.agg !== "count" && (
        <Segmented
          label="Summary"
          value={d.agg}
          options={[
            ["sum", "Total"],
            ["mean", "Average"],
          ]}
          onChange={(v) => update((s) => ({ ...s, agg: v as "sum" | "mean" }))}
        />
      )}
      {d.trend && (
        <Picker label="Time" value={state.grain ?? ""} onChange={(v) => update((s) => ({ ...s, grain: (v || null) as DashState["grain"] }))}>
          <option value="">Auto ({d.trend.grain})</option>
          {GRAINS.map((g) => (
            <option key={g} value={g}>
              By {g}
            </option>
          ))}
        </Picker>
      )}
      {d.trend && d.columns.category.length > 0 && (
        <Picker label="Split" value={d.split ?? ""} onChange={(v) => update((s) => ({ ...s, split: v || null }))}>
          <option value="">No split</option>
          {d.columns.category.map((c) => (
            <option key={c} value={c}>
              {human(c)}
            </option>
          ))}
        </Picker>
      )}
    </div>
  );
}

/** A labelled pop-up menu styled as a pill. The native select keeps the real menu and keyboard support. */
function Picker({ label, value, onChange, children }: { label: string; value: string; onChange: (v: string) => void; children: ReactNode }) {
  return (
    <label className="glass-control relative inline-flex h-8 items-center gap-1.5 rounded-full pr-7 pl-3 text-[13px] text-label hover:bg-[var(--control-hover)] focus-within:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]">
      <span className="text-secondary">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="max-w-[180px] cursor-pointer appearance-none truncate bg-transparent font-medium outline-none"
      >
        {children}
      </select>
      <ChevronDown aria-hidden="true" size={13} strokeWidth={2} className="pointer-events-none absolute right-2.5 text-tertiary" />
    </label>
  );
}

function Segmented({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: [string, string][];
  onChange: (v: string) => void;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="glass-control inline-flex h-8 items-center rounded-full p-0.5 text-[13px]">
      {options.map(([v, text]) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          className={`h-7 rounded-full px-3 transition-colors ${value === v ? "bg-white/85 font-medium text-label shadow-[0_1px_3px_rgba(14,36,66,.14)] dark:bg-white/[0.16] dark:shadow-[inset_0_0.5px_0_rgba(255,255,255,0.18)]" : "text-secondary hover:text-label"}`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function FilterBar({ d, state, update }: { d: Ready; state: DashState; update: (f: (s: DashState) => DashState) => void }) {
  const n = filterCount(state);
  if (!n) {
    return <p className="t-caption mt-3 text-tertiary">Click any bar to filter the whole dashboard. Drag across the trend to pick dates.</p>;
  }
  return (
    <div className="mt-3 flex flex-wrap items-center gap-1.5" aria-label="Filters">
      {state.filters.map((f) => (
        <Chip key={f.column} onRemove={() => update((s) => removeFilter(s, f.column))} label={`Remove the ${human(f.column)} filter`}>
          <span className="text-secondary">{capitalize(human(f.column))}</span> {f.values.map(String).join(", ")}
        </Chip>
      ))}
      {(state.date_from || state.date_to) && (
        <Chip onRemove={() => update((s) => setRange(s, null))} label="Remove the date filter">
          <span className="text-secondary">{capitalize(human(d.date ?? "date"))}</span>{" "}
          {state.date_from ? formatPeriod(state.date_from, "day") : "…"} – {state.date_to ? formatPeriod(state.date_to, "day") : "…"}
        </Chip>
      )}
      {n > 1 && (
        <Button variant="plain" size="sm" onClick={() => update(clearFilters)}>
          Clear all
        </Button>
      )}
    </div>
  );
}

function Chip({ children, onRemove, label }: { children: ReactNode; onRemove: () => void; label: string }) {
  return (
    <span className="glass-control inline-flex h-7 items-center gap-1 rounded-full bg-[color-mix(in_srgb,var(--accent)_16%,var(--control))] pr-1 pl-3 text-[12.5px] font-medium text-label">
      <span className="max-w-[320px] truncate">{children}</span>
      <button
        type="button"
        aria-label={label}
        onClick={onRemove}
        className="inline-flex h-5 w-5 items-center justify-center rounded-full text-secondary hover:bg-fill hover:text-label"
      >
        <X size={12} strokeWidth={2.2} />
      </button>
    </span>
  );
}

// ---------------------------------------------------------------------------------------------- KPIs

function Kpis({ kpis }: { kpis: DashKpi[] }) {
  return (
    // One readout panel split by hairlines. Each tile draws its left and top hairline; the panel clips the
    // ones on its outer edge.
    <div
      // Two to a row on narrow screens; an odd last tile spans the row rather than leaving a hole.
      className={`${CARD_SURFACE} mt-5 grid grid-cols-2 overflow-hidden rounded-[20px] max-[879px]:[&>*:last-child:nth-child(odd)]:col-span-2 min-[880px]:grid-cols-[repeat(var(--n),minmax(0,1fr))]`}
      style={{ "--n": kpis.length } as CSSProperties}
    >
      {kpis.map((k) => (
        <Kpi key={k.id} k={k} noteRow={kpis.some((x) => x.delta != null || x.of != null)} sparkRow={kpis.some((x) => x.spark)} />
      ))}
    </div>
  );
}

/** `noteRow` / `sparkRow`: some tile has a change line / sparkline, so every tile keeps that row and the
 *  tiles stay aligned; when none has one the row is left out. */
function Kpi({ k, noteRow, sparkRow }: { k: DashKpi; noteRow: boolean; sparkRow: boolean }) {
  const up = k.delta != null && k.delta > 0;
  const down = k.delta != null && k.delta < 0;
  // Counts up the first time, then glides between values as filters change.
  const shown = useCountUp(k.value ?? Number.NaN, `kpi:${k.id}`);
  return (
    <section
      // A size container: the figure scales with the tile (never truncated), and narrow tiles drop the
      // "vs previous month" wording but keep the change itself.
      className="@container flex min-w-0 flex-col px-4 pt-4 pb-3.5 shadow-[-0.5px_0_0_var(--separator),0_-0.5px_0_var(--separator)]"
      aria-label={k.label}
    >
      <span className="truncate text-[12px] leading-4 font-medium text-secondary">{k.label}</span>
      <span className="t-figure mt-1.5 text-[clamp(20px,22cqi,32px)] leading-[1.15] whitespace-nowrap text-label" title={formatExact(k.value, k.format)}>
        <span className="sr-only">{formatValue(k.value, k.format)}</span>
        <span aria-hidden="true">{formatValue(shown, k.format)}</span>
      </span>
      {noteRow && (
        <span className="mt-1 flex min-h-5 items-center gap-1.5 text-[12px] leading-4">
          {k.delta != null ? (
            <>
              <span className={`inline-flex items-center gap-0.5 font-semibold tabular-nums ${up ? "text-green" : down ? "text-red" : "text-secondary"}`}>
                {up ? <ArrowUpRight size={13} strokeWidth={2.2} aria-hidden="true" /> : down ? <ArrowDownRight size={13} strokeWidth={2.2} aria-hidden="true" /> : null}
                {formatDelta(k.delta)}
              </span>
              <span className="truncate text-tertiary @max-[150px]:hidden">{k.delta_label}</span>
            </>
          ) : k.of != null ? (
            <span className="text-tertiary tabular-nums">of {formatValue(k.of, k.format)}</span>
          ) : null}
        </span>
      )}
      {sparkRow && <div className="mt-2 h-7">{k.spark && <Sparkline values={k.spark} playKey={`spark:${k.id}`} />}</div>}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------- pieces

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="mt-8">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="t-heading text-[19px] leading-6 text-label">{title}</h2>
        {hint && <span className="t-caption text-tertiary">{hint}</span>}
      </div>
      <div className="grid grid-cols-1 gap-3 min-[760px]:grid-cols-2">{children}</div>
    </section>
  );
}

function Card({
  title,
  subtitle,
  onPin,
  active,
  className = "",
  children,
}: {
  title: string;
  subtitle?: string;
  onPin?: () => void;
  active?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={title}
      className={`${CARD_SURFACE} group min-w-0 rounded-[20px] px-5 pt-4 pb-3.5 ${active ? "ring-1 ring-accent/50" : ""} ${className}`}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="t-heading truncate text-[15px] leading-5 text-label">{title}</h3>
          {subtitle && <p className="truncate text-[12px] leading-4 text-tertiary">{subtitle}</p>}
        </div>
        {onPin && (
          <IconButton
            label={`Pin “${title}” to Board`}
            onClick={onPin}
            className="-mt-1 -mr-1 h-7 w-7 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
          >
            <Pin size={14} strokeWidth={1.75} />
          </IconButton>
        )}
      </div>
      {children}
    </section>
  );
}

const SMOOTH_WINDOW: Record<DashGrain, number> = { day: 7, week: 4, month: 3, quarter: 4, year: 3 };
const formatShare = (f: number) => `${Math.round(f * 100)}%`;

/** The trend in a sentence of numbers: change over the range, typical period, best and worst, and the
 *  direction a straight line finds, with how well it fits. */
function TrendFacts({
  s,
  grain,
  format,
  smooth,
}: {
  s: TrendSummary;
  grain: DashGrain;
  format: DashFormat;
  smooth: { on: boolean; window: number; toggle: () => void } | null;
}) {
  const dir = direction(s);
  const per = grain === "day" ? "a day" : `a ${grain}`;
  const facts: [string, string, string?][] = [
    [
      `${formatPeriod(s.first.period, grain)} to ${formatPeriod(s.last.period, grain)}`,
      s.change == null ? formatValue(s.last.value - s.first.value, format) : formatDelta(s.change),
    ],
    [`Typical ${grain}`, formatValue(s.mean, format)],
    ["Best", formatValue(s.best.value, format), formatPeriod(s.best.period, grain)],
    ["Lowest", formatValue(s.worst.value, format), formatPeriod(s.worst.period, grain)],
    [
      "Direction",
      dir === "flat" ? "No steady trend" : `${dir === "rising" ? "Up" : "Down"} ${formatValue(Math.abs(s.slope), format)} ${per}`,
      `Line fits ${Math.round(s.r2 * 100)}% of the movement`,
    ],
  ];
  return (
    <div className="mt-2 border-t-[0.5px] border-separator pt-3">
      <dl className="grid grid-cols-[repeat(auto-fit,minmax(140px,1fr))] gap-x-5 gap-y-2.5">
        {facts.map(([k, v, note]) => (
          <div key={k} className="min-w-0">
            <dt className="truncate text-[12px] leading-4 text-tertiary">{k}</dt>
            <dd className="t-figure m-0 truncate text-[17px] leading-[22px] text-label">{v}</dd>
            {note && <dd className="m-0 truncate text-[11.5px] leading-4 text-secondary" title={note}>{note}</dd>}
          </div>
        ))}
      </dl>
      {smooth && (
        <button
          type="button"
          role="switch"
          aria-checked={smooth.on}
          onClick={smooth.toggle}
          className="mt-3 inline-flex items-center gap-2 rounded-full px-2 py-1 -ml-2 text-[12px] leading-4 text-secondary transition-colors duration-150 hover:bg-fill hover:text-label"
        >
          <span aria-hidden="true" className={`relative h-3.5 w-6 rounded-full transition-colors duration-150 ${smooth.on ? "bg-accent" : "bg-fill hairline"}`}>
            <span className={`absolute top-0.5 h-2.5 w-2.5 rounded-full bg-white shadow-sm transition-[left] duration-150 ${smooth.on ? "left-3" : "left-0.5"}`} />
          </span>
          Show the {smooth.window}-{grain} average
        </button>
      )}
    </div>
  );
}

function Stats({ items }: { items: [string, string][] }) {
  return (
    <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] leading-4">
      {items.map(([k, v]) => (
        <div key={k} className="flex min-w-0 justify-between gap-2">
          <dt className="text-tertiary">{k}</dt>
          <dd className="truncate font-medium text-label tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Quality({ d }: { d: Ready }) {
  const q = d.quality;
  const pct = q.complete == null ? null : Math.round(q.complete * 1000) / 10;
  const types = Object.entries(q.types).sort((a, b) => b[1] - a[1]);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-end gap-3">
        <span className="t-figure text-[38px] leading-[42px] text-label">{pct == null ? "—" : `${pct}%`}</span>
        <span className="t-caption mb-1 text-secondary">of all cells filled in</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-fill" aria-hidden="true">
        <div className="h-full rounded-full bg-green" style={{ width: `${pct ?? 0}%` }} />
      </div>
      <Stats
        items={[
          ["Columns", String(q.columns)],
          ["Duplicate rows", q.duplicates.toLocaleString("en-US")],
          ...types.map(([t, c]): [string, string] => [TYPE_LABEL[t] ?? capitalize(t), String(c)]),
        ]}
      />
    </div>
  );
}

const TYPE_LABEL: Record<string, string> = {
  numeric: "Number columns",
  categorical: "Category columns",
  datetime: "Date columns",
  boolean: "Yes/no columns",
  text: "Text columns",
  id: "ID columns",
};

function Empty({ children }: { children: ReactNode }) {
  return <p className="t-callout py-8 text-center text-tertiary">{children}</p>;
}

function usePin(wid: string) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  return (title: string, figure: PlotlyFigure) => {
    api
      .createInsight(wid, { title, block: { type: "chart", figure: resolveFigure(figure), title } })
      .then((insight) => {
        void qc.invalidateQueries({ queryKey: ["insights", wid] });
        toast("Pinned to Board", {
          action: {
            label: "Open Board",
            onClick: () => {
              store.dispatch(wid, { type: "focus", insightId: insight.id });
              store.dispatch(wid, { type: "view", view: "board" });
            },
          },
        });
      })
      .catch((e: Error) => toast.error(`Couldn't pin: ${e.message}`));
  };
}

// ---------------------------------------------------------------------------------------------- states

function Skeleton() {
  return (
    <div className="pt-[26px]" aria-busy="true" aria-label="Building the dashboard">
      <Shimmer className="h-8 w-64 rounded-lg" />
      <Shimmer className="mt-2 h-4 w-48 rounded" />
      <div className="mt-6 grid grid-cols-2 gap-3 min-[880px]:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Shimmer key={i} className="h-[118px] rounded-[18px]" />
        ))}
      </div>
      <Shimmer className="mt-4 h-[340px] rounded-[18px]" />
      <div className="mt-8 grid grid-cols-1 gap-3 min-[760px]:grid-cols-2">
        {[0, 1].map((i) => (
          <Shimmer key={i} className="h-[220px] rounded-[18px]" />
        ))}
      </div>
    </div>
  );
}

function Problem({ title, detail, onRetry, retryLabel = "Try again" }: { title: string; detail: string; onRetry: () => void; retryLabel?: string }) {
  return (
    <div className="glass mx-auto flex flex-col items-center rounded-[var(--r-pane)] px-8 py-9 text-center max-[560px]:px-5 mt-[72px] max-w-[560px]">
      <h1 className="t-title text-label">{title}</h1>
      <p role="alert" className="t-callout mt-2 text-secondary">
        {detail}
      </p>
      <Button variant="primary" className="mt-5" onClick={onRetry}>
        {retryLabel}
      </Button>
    </div>
  );
}

function NoData({ wid }: { wid: string }) {
  const data = useDataActions(wid);
  return (
    <div className="glass mx-auto flex flex-col items-center rounded-[var(--r-pane)] px-8 py-9 text-center max-[560px]:px-5 mt-[72px] max-w-[560px]">
      <h1 className="t-title text-label">Add data to build a dashboard</h1>
      <p className="t-callout mt-2 text-secondary">Every table and combined dataset gets one automatically: headline numbers, trends, breakdowns and more.</p>
      <div className="mt-6 flex flex-wrap justify-center gap-2">
        <Button variant="primary" onClick={data.pickFiles} disabled={data.busy}>
          <Upload {...ICON} />
          Upload files
        </Button>
        {data.canConnect && (
          <Button onClick={data.openConnect} disabled={data.busy}>
            <Database {...ICON} />
            Connect a database
          </Button>
        )}
        <Button onClick={data.loadSample} disabled={data.busy}>
          <FlaskConical {...ICON} />
          Load sample data
        </Button>
      </div>
      {data.busy && (
        <p className="mt-4 flex items-center justify-center gap-2 text-[13px] text-secondary">
          <Spinner size={14} label="Loading data" />
          {data.uploading ? "Loading files…" : "Loading sample data…"}
        </p>
      )}
      {data.error && (
        <p role="alert" className="t-callout mt-4 text-red">
          {data.error.message}
        </p>
      )}
      {data.host}
    </div>
  );
}
