import type * as PlotlyTypes from "plotly.js-dist-min";
import { useEffect, useMemo, useRef, useState } from "react";
import type { PlotlyFigure } from "../api/types";
import { Button } from "../ui/Button";
import { useReducedMotionSafe } from "../ui/motion";
import { Shimmer } from "../ui/Shimmer";
import { donutTotal, hasLegend, layer, styleLayout, styleTraces, themeColorAxis, tidyLayout } from "./chartStyle";
import { colorway, cssVar, recolor } from "./chartTheme";
import { loadPlotly, needsFullPlotly, type PlotlyApi } from "./chartLibrary";

const UI_FONT = "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, sans-serif";
const DISPLAY_FONT = "Instrument Sans Variable, -apple-system, BlinkMacSystemFont, sans-serif";
const TRANSITION_MS = 450;

/** Charts draw one at a time: each Plotly draw blocks the main thread for tens of milliseconds, so a page of
 * charts drawn at once freezes scrolling and input for most of a second. After each draw the queue waits for
 * the next frame (and the task after it) so the browser can paint and handle input in between. */
const drawQueue: (() => Promise<void>)[] = [];
let draining = false;

function nextTurn(): Promise<void> {
  return new Promise((resolve) => {
    const later = () => setTimeout(resolve, 0);
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(later);
    else later();
  });
}

async function drain() {
  if (draining) return;
  draining = true;
  try {
    while (drawQueue.length) {
      try {
        await drawQueue.shift()!();
      } catch {
        // A draw reports its own failure; the charts after it still draw.
      }
      await nextTurn();
    }
  } finally {
    draining = false;
  }
}

/** Queues a draw and returns a function that takes it back out if it hasn't started yet. */
function queueDraw(draw: () => Promise<void>): () => void {
  drawQueue.push(draw);
  void drain();
  return () => {
    const i = drawQueue.indexOf(draw);
    if (i >= 0) drawQueue.splice(i, 1);
  };
}

/** The nearest scrolling ancestor. The app scrolls inside a pane, not the window, and an observer rooted at the
 * viewport can't see past that pane's edge, so the look-ahead margin has to be measured from the pane. */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    if (/(auto|scroll)/.test(getComputedStyle(p).overflowY)) return p;
  }
  return null;
}

/** How far outside the scroll area a chart starts drawing, so it is usually ready by the time it scrolls in. */
const LOOKAHEAD = "300px";

/** The clicked point: its x and y, and the trace's customdata for that point when it has one. */
export type ChartPoint = { x: unknown; y: unknown; customdata?: unknown; curveNumber: number };

type GraphDiv = HTMLDivElement & {
  on?: (event: string, fn: (e: unknown) => void) => void;
  removeAllListeners?: (event: string) => void;
};

/** Renders a Plotly figure from the backend, restyled to match the app theme. ``onPointClick`` makes points
 * clickable; ``onSelectX`` reports a horizontal drag-selection (the figure sets dragmode "select") and null
 * when it is cleared with a double-click. */
export function PlotlyChart({
  figure,
  height = 320,
  onPointClick,
  onSelectX,
  animate = false,
}: {
  figure: PlotlyFigure;
  height?: number;
  /** Morph from the previous figure when a new one arrives (bars and lines glide to their new values). */
  animate?: boolean;
  onPointClick?: (point: ChartPoint) => void;
  onSelectX?: (range: [string, string] | null) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const api = useRef<PlotlyApi | undefined>(undefined);
  // Handlers live in a ref so a new closure each render doesn't redraw the chart.
  const handlers = useRef({ onPointClick, onSelectX });
  useEffect(() => {
    handlers.current = { onPointClick, onSelectX };
  });
  const clickable = onPointClick !== undefined;
  const { reduced } = useReducedMotionSafe();
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [theme, setTheme] = useState(0); // bumped on a light/dark switch to redraw in the new colors
  // Most charts draw with Plotly's smaller cartesian bundle; a trace type it lacks switches to the full one.
  const full = useMemo(() => needsFullPlotly(figure.data), [figure.data]);
  // A chart draws only once it is near the scroll area: a dashboard of a dozen charts then draws the few on
  // screen first instead of all of them at once. Without IntersectionObserver (old browsers, tests) every
  // chart counts as visible.
  const [visible, setVisible] = useState(() => typeof IntersectionObserver === "undefined");

  useEffect(() => {
    const el = ref.current;
    if (visible || !el) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        observer.disconnect(); // once drawn, a chart stays drawn
        setVisible(true);
      },
      { root: scrollParent(el), rootMargin: LOOKAHEAD },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible, failed]); // after a failed load, Retry renders a new plot div to watch

  // Load Plotly once per mount (or retry), follow the theme, and free the chart on unmount. Drawing is a
  // separate effect, so a new figure updates the chart in place and can animate from the old one.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let cancelled = false;
    const previous = api.current;
    api.current = undefined;
    if (previous) setReady(false); // switching to the full bundle: draw again once it is in
    void loadPlotly(full).then(
      (loaded) => {
        if (cancelled) return;
        api.current = loaded;
        setReady(true);
      },
      (error) => {
        console.error("Couldn't draw the chart", error);
        if (!cancelled) {
          setFailed(true);
          setReady(true);
        }
      },
    );
    const redraw = () => setTheme((n) => n + 1);
    const observer = new MutationObserver(redraw); // re-theme on a light/dark switch
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    // Under the "system" theme there is no data-theme change, only the OS flipping its color scheme.
    const scheme = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onScheme = () => {
      if (!document.documentElement.dataset.theme) redraw();
    };
    scheme?.addEventListener?.("change", onScheme);
    return () => {
      cancelled = true;
      observer.disconnect();
      scheme?.removeEventListener?.("change", onScheme);
      (api.current ?? previous)?.purge(el);
    };
  }, [attempt, full]);

  useEffect(() => {
    const el = ref.current;
    const plot = api.current;
    if (!el || !plot || !ready || failed || !visible) return;
    // Styling reads the theme when the draw runs, not when it was queued.
    const draw = (): Promise<void> => {
      const secondary = cssVar("--secondary");
      const grid = cssVar("--separator");
      const colors = colorway();
      const muted = cssVar("--tertiary") || secondary;
      const data = styleTraces(recolor(figure.data, colors) as unknown[], cssVar("--raised") || "#fff", colors);
      const styled = styleLayout(data, { grid, muted });
      // Only a chart that is already on screen animates: the first draw appears at once. Plotly can't transition
      // a gradient fill (it throws mid-draw and the chart is lost), so charts with one update in place instead.
      const drawn = ((el as GraphDiv & { data?: unknown[] }).data?.length ?? 0) > 0;
      const gradient = data.some((t) => typeof t === "object" && t !== null && "fillgradient" in t);
      const own = themeColorAxis(tidyLayout(figure.layout ?? {}, data), {
        positive: colors[0],
        negative: cssVar("--chart-4") || "#e98400",
        // Opaque, so Plotly picks readable text for the cells near zero in both themes.
        middle: cssVar("--glass-solid") || "#f3f6fa",
        muted,
      });
      const total = own.annotations === undefined ? donutTotal(data, cssVar("--label"), muted) : undefined;
      const titled = Boolean(own.title);
      // A title and a legend share the top: the title sits at the top edge and the legend in a row beneath
      // it, instead of both drawing on the same line.
      const legend = hasLegend(data, own);
      const top = titled ? (legend ? 62 : 40) : legend ? 30 : 16;
      const layout = {
        bargap: styled.bargap,
        ...(styled.hovermode ? { hovermode: styled.hovermode } : {}),
        ...own,
        ...(total ? { annotations: total.map((a) => ({ ...a, font: { family: DISPLAY_FONT, ...(a.font as object) } })) } : {}),
        template: undefined,
        height,
        autosize: true,
        paper_bgcolor: "rgba(0,0,0,0)",
        plot_bgcolor: "rgba(0,0,0,0)",
        font: { family: UI_FONT, size: 12, color: secondary },
        // Hover cards match the app's raised panes rather than Plotly's coloured boxes.
        hoverlabel: {
          bgcolor: cssVar("--raised"),
          bordercolor: grid,
          font: { family: UI_FONT, size: 12, color: cssVar("--label") },
          ...((figure.layout?.hoverlabel as object) ?? {}),
        },
        colorway: colors,
        margin: { l: 48, r: 12, t: top, b: 36, ...((own.margin as object) ?? {}) },
        // automargin grows the margins to fit tick and axis labels, so category names are never clipped.
        xaxis: { ...layer(styled.xaxis as Record<string, unknown>, own.xaxis), automargin: true },
        yaxis: { ...layer(styled.yaxis as Record<string, unknown>, own.yaxis), automargin: true },
        legend: {
          orientation: "h",
          x: 0,
          y: 1,
          yanchor: "bottom",
          font: { size: 11, color: secondary },
          itemsizing: "constant",
          ...((own.legend as object) ?? {}),
          title: { font: { size: 11, color: muted }, ...(((own.legend as { title?: object } | undefined)?.title) ?? {}) },
        },
        title: titled
          ? {
              ...(typeof own.title === "string" ? { text: own.title } : (own.title as object)),
              font: { family: DISPLAY_FONT, size: 14, color: cssVar("--label") },
              x: 0,
              xanchor: "left",
              xref: "container",
              y: 1,
              yref: "container",
              yanchor: "top",
              pad: { t: 6 },
            }
          : undefined,
        transition: animate && drawn && !reduced && !gradient ? { duration: TRANSITION_MS, easing: "cubic-in-out" } : undefined,
      };
      return Promise.resolve(
        plot.react(el, data as PlotlyTypes.Data[], recolor(layout, colors) as Partial<PlotlyTypes.Layout>, {
          responsive: true,
          displaylogo: false,
          displayModeBar: false,
        }),
      )
        .then(() => {
          const gd = el as GraphDiv;
          if (typeof gd.on !== "function") return;
          for (const ev of ["plotly_click", "plotly_selected", "plotly_deselect"]) gd.removeAllListeners?.(ev);
          gd.on("plotly_click", (e) => {
            const p = (e as { points?: ChartPoint[] }).points?.[0];
            if (p) handlers.current.onPointClick?.(p);
          });
          gd.on("plotly_selected", (e) => {
            const x = (e as { range?: { x?: [unknown, unknown] } } | undefined)?.range?.x;
            if (x) handlers.current.onSelectX?.([String(x[0]), String(x[1])]);
          });
          gd.on("plotly_deselect", () => handlers.current.onSelectX?.(null));
        })
        .catch((error: unknown) => {
          console.error("Couldn't draw the chart", error);
          setFailed(true);
        });
    };
    return queueDraw(draw);
  }, [figure, height, ready, failed, theme, animate, reduced, visible]);

  if (failed) {
    return (
      <div role="alert" className="flex items-center gap-3 py-6" style={{ minHeight: height }}>
        <p className="t-callout text-secondary">Couldn't load the chart.</p>
        <Button
          size="sm"
          onClick={() => {
            setFailed(false);
            setReady(false);
            setAttempt((n) => n + 1);
          }}
        >
          Retry
        </Button>
      </div>
    );
  }

  return (
    <>
      {/* The shimmer is only for a chart on screen that is waiting for Plotly. Off screen, the empty plot div
          holds the chart's height instead: a dozen animated shimmers cost frames while scrolling. */}
      {visible && !ready && <Shimmer className="w-full rounded-none" style={{ height }} />}
      <div
        ref={ref}
        // Clickable charts show a pointer over the plot area instead of Plotly's crosshair.
        className={`w-full ${clickable ? "[&_.nsewdrag]:!cursor-pointer" : ""}`}
        style={{ minHeight: ready || !visible ? height : 0 }}
      />
    </>
  );
}

/** Saves a drawn chart as a PNG. On screen a chart is see-through over the glass; the file gets the pane's
 *  solid color behind it instead, so light text in dark mode doesn't vanish on a white page. */
export async function downloadChartPng(el: HTMLElement, name: string) {
  const plot = el.querySelector(".js-plotly-plot") as (HTMLElement & { data?: unknown[]; layout?: Record<string, unknown> }) | null;
  if (!plot) return;
  const api = await loadPlotly(needsFullPlotly(plot.data));
  const options = { format: "png" as const, filename: name, width: 1200, height: 700 };
  const solid = cssVar("--glass-solid") || "#ffffff";
  if (plot.data && plot.layout) {
    // A file needs a border the pane gave it on screen: room around the plot and the title off the edge.
    const margin = { ...((plot.layout.margin as object) ?? {}) } as Record<string, number>;
    const title = plot.layout.title as Record<string, unknown> | undefined;
    const layout = {
      ...plot.layout,
      paper_bgcolor: solid,
      plot_bgcolor: solid,
      width: undefined,
      height: undefined,
      margin: { ...margin, l: (margin.l ?? 48) + 24, r: (margin.r ?? 12) + 24, t: (margin.t ?? 16) + 20, b: (margin.b ?? 36) + 16 },
      ...(title ? { title: { ...title, pad: { t: 20, l: 24 } } } : {}),
    };
    await api.downloadImage({ data: plot.data, layout } as unknown as HTMLElement, options);
  } else {
    await api.downloadImage(plot, options);
  }
}

export default PlotlyChart;
