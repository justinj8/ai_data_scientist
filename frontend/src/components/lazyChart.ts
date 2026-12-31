import type { PlotlyFigure } from "../api/types";
import { preloadable } from "../ui/preloadable";
import { loadPlotly, needsFullPlotly } from "./chartLibrary";

/** The chart component, loaded on first use and shared by every view. Its own chunk is small; Plotly loads
 * separately (see chartLibrary). The name leaves out "plotly" for the reason chartLibrary gives. */
export const Chart = preloadable(() => import("./PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

/** Start loading what a page of charts needs, before its charts mount: the chart component, so no Suspense
 * fallback shows (React then holds the charts back for 300 ms), and the Plotly bundle the figures need. */
export function preloadCharts(figures?: readonly (PlotlyFigure | undefined)[]): void {
  Chart.preload();
  const full = (figures ?? []).some((f) => needsFullPlotly(f?.data));
  loadPlotly(full).catch(() => {}); // a failed load is retried, and reported, by the charts
}

/** `preloadCharts` once the browser is idle, so the download and parse don't compete with the page's first render. */
export function preloadChartsWhenIdle(): () => void {
  if (typeof requestIdleCallback !== "function") {
    const t = setTimeout(() => preloadCharts(), 300);
    return () => clearTimeout(t);
  }
  const cancel = cancelIdleCallback;
  const id = requestIdleCallback(() => preloadCharts(), { timeout: 2000 });
  return () => cancel(id);
}
