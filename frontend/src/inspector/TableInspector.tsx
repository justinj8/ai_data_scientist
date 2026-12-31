import { ColumnProfiles } from "./ColumnProfiles";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, CircleCheck, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { Suspense, useCallback, useEffect, useRef, type ReactNode } from "react";
import { api } from "../api/client";
import type { ChartBlock, DatasetOut, Overview, PlotlyFigure, Ref } from "../api/types";
import { DataTable } from "../components/DataTable";
import { useInvalidateCombined } from "../shell/combinedQueries";
import { useDataActions } from "../shell/useDataActions";
import { useWorkspaceStore, useWorkspaceStoreApi, type InspectTarget } from "../state/workspaces";
import { Button } from "../ui/Button";
import { useReducedMotionSafe } from "../ui/motion";
import { Shimmer } from "../ui/Shimmer";
import { COMBINED_SOURCE } from "../views/combine/catalog";
import { refreshFailure, snapshotLabel } from "../views/combine/describe";
import { recipeSummary, refLabel } from "../views/combine/recipe";
import { Chart as PlotlyChart, preloadCharts } from "../components/lazyChart";

// Plotly is large; load it only once a table is inspected.

const ICON = { size: 14, strokeWidth: 1.75 } as const;
const WIDTH = 420;
const DISTRIBUTION_HEIGHT = 180;
const CORRELATION_HEIGHT = 340;
const PREVIEW_HEIGHT = 320;
const SAMPLE_ROWS = 200_000;

/** Keys typed into fields, menus and sheets belong to them, not to the inspector behind. */
function ownedElsewhere(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  return target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false']), [role='dialog'], [role='menu'], [role='listbox']") !== null;
}

/**
 * The table inspector: a translucent panel that slides in from the right over any view, with the
 * inspected table's overview and a preview of its first rows. Opened by dispatching `inspect` (the
 * sidebar's tables, the palette); Escape and the close button dispatch `inspect` with null.
 */
export function TableInspector({ wid }: { wid: string }) {
  // The overview is all charts: load the chart code alongside it rather than after it arrives.
  useEffect(() => preloadCharts(), []);
  const store = useWorkspaceStoreApi();
  const target = useWorkspaceStore((s) => s.workspaces[wid]?.inspector ?? null);
  const { reduced, transition } = useReducedMotionSafe();
  const panel = useRef<HTMLElement>(null);
  const open = target !== null;

  const close = useCallback(() => store.dispatch(wid, { type: "inspect", target: null }), [store, wid]);
  const data = useDataActions(wid);
  // A combined dataset is inspected as its view, `combined.<slug>`; its header names it and says what it does.
  const combined = target?.source === COMBINED_SOURCE;
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid), enabled: combined });
  const all = datasets.data?.datasets ?? [];
  const dataset = combined ? all.find((d) => d.slug === target.table) : undefined;
  const ref: Ref | null = !target ? null : combined ? (dataset && dataset.status !== "broken" ? { dataset: dataset.id } : null) : target;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      const inside = panel.current?.contains(e.target as Node | null) ?? false;
      // A sheet or menu open over the inspector takes Escape first.
      if (!inside && (ownedElsewhere(e.target) || document.querySelector("[role='dialog'], [role='menu']"))) return;
      e.preventDefault();
      close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close]);

  // Opening moves focus into the panel; closing hands it back to where it was.
  useEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    const back = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    el.focus({ preventScroll: true });
    // The panel is still mounted here (it slides out), so focus inside it can be handed back.
    return () => {
      if (back?.isConnected && (document.activeElement === document.body || el.contains(document.activeElement))) {
        back.focus({ preventScroll: true });
      }
    };
  }, [open]);

  return (
    <>
      {data.host}
      <AnimatePresence>
        {target && (
          <motion.aside
            key="inspector"
            ref={panel}
            aria-label={dataset?.name ?? target.table}
            tabIndex={-1}
            initial={reduced ? false : { x: WIDTH + 24 }}
            animate={{ x: 0 }}
            exit={reduced ? { opacity: 0, transition: { duration: 0 } } : { x: WIDTH + 24 }}
            transition={transition}
            className="material fixed inset-y-3 right-3 z-30 flex max-w-[calc(100%-24px)] flex-col overflow-hidden rounded-[var(--r-pane)] text-label shadow-[var(--glass-edge),var(--shadow-float)] outline-none"
            style={{ width: WIDTH }}
          >
            <header className="flex items-start gap-3 px-5 pt-4 pb-3">
              <div className="min-w-0 flex-1">
                <h2 className="t-headline truncate" title={dataset?.name ?? target.table}>
                  {dataset?.name ?? target.table}
                </h2>
                {/* The `combined` source is internal: a dataset is described by its recipe, never "From combined". */}
                {dataset ? (
                  <DatasetHeader key={dataset.id} wid={wid} dataset={dataset} label={refLabel(all)} />
                ) : combined ? (
                  datasets.isPending && <Shimmer className="mt-1 h-3 w-48" />
                ) : (
                  <p className="t-caption truncate text-secondary">From {target.source}</p>
                )}
                {ref && (
                  <button
                    type="button"
                    onClick={() => data.combine({ inputs: [{ ref, filter: [], summarize: null }] })}
                    className="t-caption mt-1 rounded-[4px] font-medium text-accent hover:underline"
                  >
                    Combine with…
                  </button>
                )}
              </div>
              <button
                type="button"
                aria-label="Close inspector"
                onClick={close}
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-fill text-secondary transition-colors duration-150 hover:text-label"
              >
                <X size={14} strokeWidth={1.75} />
              </button>
            </header>
            <InspectorBody key={`${target.source}\u0000${target.table}`} wid={wid} target={target} />
          </motion.aside>
        )}
      </AnimatePresence>
    </>
  );
}

/** What a combined dataset does, how fresh its database inputs are (the oldest snapshot) and what is wrong. */
function DatasetHeader({ wid, dataset, label }: { wid: string; dataset: DatasetOut; label: (ref: Ref) => string }) {
  const qc = useQueryClient();
  const invalidate = useInvalidateCombined(wid);
  const refresh = useMutation({
    mutationFn: () => api.refreshDataset(wid, dataset.id),
    onSettled: () => {
      invalidate();
      void qc.invalidateQueries({ queryKey: ["overview", wid, COMBINED_SOURCE, dataset.slug] });
    },
  });
  const oldest = dataset.snapshots.map((s) => s.taken_at).sort()[0];
  // A failed pull keeps the old snapshot and notes the error on it, until a refresh succeeds. A refresh run here
  // that fails is announced; an error left from an earlier refresh is only shown.
  const fresh = refresh.error ? `Couldn't refresh: ${refresh.error.message}` : refresh.data ? refreshFailure(refresh.data.datasets) : null;
  const earlier = fresh ? null : refreshFailure([dataset]);
  return (
    <div className="t-caption space-y-0.5">
      <p className="text-secondary">{recipeSummary(dataset, label)}</p>
      {oldest && (
        <p className="flex items-center gap-1 text-tertiary">
          <span>{`Snapshot ${snapshotLabel(oldest)}`}</span>
          <span aria-hidden="true">·</span>
          <button
            type="button"
            onClick={() => refresh.mutate()}
            disabled={refresh.isPending || dataset.status === "broken"}
            className="rounded-[4px] font-medium text-accent hover:underline disabled:opacity-50"
          >
            {refresh.isPending ? "Refreshing…" : "Refresh"}
          </button>
        </p>
      )}
      {dataset.status !== "ok" && dataset.problem && (
        <p className={dataset.status === "broken" ? "text-red" : "text-orange"}>{dataset.problem}</p>
      )}
      {fresh && (
        <p role="alert" className="text-red">
          {fresh}
        </p>
      )}
      {earlier && (
        <p role="status" className="text-red">
          {earlier}
        </p>
      )}
    </div>
  );
}

function InspectorBody({ wid, target }: { wid: string; target: InspectTarget }) {
  const overview = useQuery({
    queryKey: ["overview", wid, target.source, target.table],
    queryFn: () => api.getOverview(wid, target.source, target.table),
  });

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-8">
      {overview.isPending && <Loading />}
      {overview.error && (
        <div className="pt-2">
          <p role="alert" className="t-callout text-red">
            Couldn't load {target.table}. {overview.error.message}
          </p>
          <Button size="sm" className="mt-3" onClick={() => void overview.refetch()} disabled={overview.isFetching}>
            {overview.isFetching ? "Trying again…" : "Try again"}
          </Button>
        </div>
      )}
      {overview.data && <OverviewSections table={target.table} data={overview.data} />}
    </div>
  );
}

function OverviewSections({ table, data }: { table: string; data: Overview }) {
  return (
    <div className="space-y-7 pt-1">
      <section aria-label="Summary">
        <dl className="grid grid-cols-[repeat(auto-fill,minmax(80px,1fr))] gap-x-3 gap-y-3">
          {data.metrics.map((m) => (
            // Label first for assistive technology; the value reads first on screen.
            <div key={m.label} className={`flex flex-col-reverse ${m.value.length > 12 ? "col-span-full" : ""}`}>
              <dt className="t-caption text-secondary">
                {m.label}
                {m.detail && <span className="text-tertiary"> in {m.detail}</span>}
              </dt>
              <dd className="t-headline truncate text-label" title={m.value}>
                {m.value}
              </dd>
            </div>
          ))}
        </dl>
        {data.sampled && (
          <p className="t-caption mt-3 text-tertiary">Figures use the first {SAMPLE_ROWS.toLocaleString()} rows.</p>
        )}
      </section>

      <Section title="Quality">
        {data.warnings.length > 0 ? (
          <ul className="space-y-2">
            {data.warnings.map((w, i) => (
              <li key={`${w.column}:${w.kind}:${i}`} className="t-callout flex gap-2">
                <CircleAlert {...ICON} className="mt-[3px] shrink-0 text-orange" aria-hidden="true" />
                <span>{w.message}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="t-callout flex items-center gap-2 text-secondary">
            <CircleCheck {...ICON} className="shrink-0 text-green" aria-hidden="true" /> No quality warnings.
          </p>
        )}
      </Section>

      {data.columns.length > 0 && (
        <Section title="Columns" aside={`${data.columns.length}`}>
          <ColumnProfiles columns={data.columns} />
        </Section>
      )}

      {data.distributions.length > 0 && (
        <Section title="Distributions">
          <div className="space-y-2">
            {data.distributions.map((c, i) => (
              <Chart key={`${c.title}:${i}`} figure={c.figure} height={DISTRIBUTION_HEIGHT} />
            ))}
          </div>
        </Section>
      )}

      {data.correlation && (
        <Section title="Correlations">
          <Chart figure={untitled(data.correlation)} height={CORRELATION_HEIGHT} />
        </Section>
      )}

      <Section title="Preview" aside={`First ${data.preview.rows.length.toLocaleString()} rows`}>
        {data.preview.columns.length > 0 ? (
          <DataTable columns={data.preview.columns} rows={data.preview.rows} height={PREVIEW_HEIGHT} label={`Preview of ${table}`} />
        ) : (
          <p className="t-callout text-secondary">This table has no columns to show.</p>
        )}
      </Section>
    </div>
  );
}

function Section({ title, aside, children }: { title: string; aside?: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h3 className="t-callout font-semibold text-label">{title}</h3>
        {aside && <span className="t-caption text-tertiary">{aside}</span>}
      </div>
      {children}
    </section>
  );
}

function Chart({ figure, height }: { figure: PlotlyFigure; height: number }) {
  return (
    <div className="overflow-hidden rounded-card bg-surface px-3 py-2 hairline">
      <Suspense fallback={<Shimmer className="w-full rounded-none" style={{ height }} />}>
        <PlotlyChart figure={figure} height={height} />
      </Suspense>
    </div>
  );
}

/** The section heading already says "Correlations"; drop the figure's own title and its top margin. */
function untitled(c: ChartBlock): PlotlyFigure {
  const margin = { ...((c.figure.layout?.margin as object) ?? {}), t: 16 };
  return { ...c.figure, layout: { ...(c.figure.layout ?? {}), title: undefined, margin } };
}

function Loading() {
  return (
    <div className="space-y-6 pt-1" aria-busy="true" aria-label="Loading the table overview">
      <div className="grid grid-cols-4 gap-3">
        {[0, 1, 2, 3].map((i) => (
          <Shimmer key={i} className="h-10" />
        ))}
      </div>
      <Shimmer className="h-4 w-3/4" />
      <Shimmer className="h-44 rounded-card" />
      <Shimmer className="h-44 rounded-card" />
    </div>
  );
}
