import type * as PlotlyTypes from "plotly.js-dist-min";
import { useEffect, useRef, useState } from "react";
import type { PlotlyFigure } from "../api/types";
import { Button } from "../ui/Button";
import { Shimmer } from "../ui/Shimmer";

type PlotlyApi = (typeof import("plotly.js-dist-min"))["default"];

let plotly: Promise<PlotlyApi> | undefined;

/** Plotly is ~4 MB, so it loads on the first chart and is shared by every chart (and the PNG export) after. */
function loadPlotly(): Promise<PlotlyApi> {
  plotly ??= import("plotly.js-dist-min").then((m) => m.default).catch((e) => {
    plotly = undefined; // let the next chart retry after a failed load
    throw e;
  });
  return plotly;
}

const COLORWAY = ["#0F7C86", "#4C51BF", "#C98A1B", "#C2416B", "#5B6B7F", "#2E7D4F", "#8B5CF6", "#D97706"];

// Plotly Express hard-codes its default palette into each trace; map it onto ours.
const PLOTLY_DEFAULTS = ["#636efa", "#ef553b", "#00cc96", "#ab63fa", "#ffa15a", "#19d3f3", "#ff6692", "#b6e880"];

function recolor<T>(value: T): T {
  if (typeof value === "string") {
    const i = PLOTLY_DEFAULTS.indexOf(value.toLowerCase());
    return (i === -1 ? value : COLORWAY[i % COLORWAY.length]) as T;
  }
  if (Array.isArray(value)) return value.map(recolor) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, recolor(v)])) as T;
  }
  return value;
}

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Renders a Plotly figure from the backend, restyled to match the app theme. */
export function PlotlyChart({ figure, height = 320 }: { figure: PlotlyFigure; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let cancelled = false;
    let api: PlotlyApi | undefined;
    const fail = (error: unknown) => {
      console.error("Couldn't draw the chart", error);
      if (!cancelled) setFailed(true);
    };
    const draw = () => {
      if (!api) return;
      const secondary = cssVar("--secondary");
      const grid = cssVar("--separator");
      const layout = {
        ...(figure.layout ?? {}),
        template: undefined,
        height,
        autosize: true,
        paper_bgcolor: "rgba(0,0,0,0)",
        plot_bgcolor: "rgba(0,0,0,0)",
        font: { family: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, sans-serif", size: 12, color: secondary },
        colorway: COLORWAY,
        margin: { l: 56, r: 16, t: 44, b: 48, ...((figure.layout?.margin as object) ?? {}) },
        xaxis: { gridcolor: grid, zerolinecolor: grid, ...((figure.layout?.xaxis as object) ?? {}) },
        yaxis: { gridcolor: grid, zerolinecolor: grid, ...((figure.layout?.yaxis as object) ?? {}) },
        legend: { orientation: "h", y: -0.2, ...((figure.layout?.legend as object) ?? {}) },
        title: figure.layout?.title
          ? { ...(figure.layout.title as object), font: { size: 13, color: cssVar("--label") }, x: 0, xanchor: "left" }
          : undefined,
      };
      Promise.resolve(
        api.react(el, recolor(figure.data) as PlotlyTypes.Data[], layout as Partial<PlotlyTypes.Layout>, {
          responsive: true,
          displaylogo: false,
          modeBarButtonsToRemove: ["lasso2d", "select2d"],
        }),
      ).catch(fail);
    };
    void loadPlotly().then(
      (loaded) => {
        if (cancelled) return;
        api = loaded;
        setReady(true);
        draw();
      },
      (error) => {
        fail(error);
        if (!cancelled) setReady(true);
      },
    );
    const observer = new MutationObserver(draw); // re-theme on a light/dark switch
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    // Under the "system" theme there is no data-theme change, only the OS flipping its color scheme.
    const scheme = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onScheme = () => {
      if (!document.documentElement.dataset.theme) draw();
    };
    scheme?.addEventListener?.("change", onScheme);
    return () => {
      cancelled = true;
      observer.disconnect();
      scheme?.removeEventListener?.("change", onScheme);
      api?.purge(el);
    };
  }, [figure, height, attempt]);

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
      {!ready && <Shimmer className="w-full rounded-none" style={{ height }} />}
      <div ref={ref} className="w-full" style={{ minHeight: ready ? height : 0 }} />
    </>
  );
}

export async function downloadChartPng(el: HTMLElement, name: string) {
  const plot = el.querySelector(".js-plotly-plot") as HTMLElement | null;
  if (plot) await (await loadPlotly()).downloadImage(plot, { format: "png", filename: name, width: 1200, height: 700 });
}

export default PlotlyChart;
