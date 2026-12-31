export type PlotlyApi = (typeof import("plotly.js-dist-min"))["default"];

/** The trace types in Plotly's cartesian bundle (1.5 MB, against 4.7 MB for every type). The app's own charts
 * (dashboard, briefing, inspector) only use these; an answer's chart may use any type, and loads the full one. */
const CARTESIAN = new Set([
  "bar", "box", "contour", "heatmap", "histogram", "histogram2d", "histogram2dcontour", "image", "pie", "scatter",
  "scatterternary", "violin",
]);

/** Whether drawing ``data`` needs the full Plotly bundle: a trace type the cartesian one lacks (scattergl,
 * waterfall, funnel, maps, 3D...). A trace with no type is a scatter. */
export function needsFullPlotly(data: readonly unknown[] | undefined): boolean {
  return (data ?? []).some((t) => {
    const type = typeof t === "object" && t !== null ? (t as { type?: unknown }).type : undefined;
    return type !== undefined && !CARTESIAN.has(String(type));
  });
}

let cartesian: Promise<PlotlyApi> | undefined;
let full: Promise<PlotlyApi> | undefined;
let fullLoaded = false;

/** Plotly loads on first use and is shared by every chart (and the PNG export) after. Charts that only need the
 * cartesian trace types get the smaller bundle; once the full bundle is in, every chart uses it. It lives in its
 * own tiny module so a view can start the download before its charts mount, without the chart component.
 * The file name leaves out "plotly" on purpose: a view that imports this chunk lists it in the entry's preload
 * map, and the bundle check fails any entry file that mentions Plotly. */
export function loadPlotly(needsFull = false): Promise<PlotlyApi> {
  if (needsFull || fullLoaded) {
    full ??= import("plotly.js-dist-min").then(
      (m) => {
        fullLoaded = true;
        return m.default;
      },
      (e) => {
        full = undefined; // let the next chart retry after a failed load
        throw e;
      },
    );
    return full;
  }
  cartesian ??= import("plotly.js-cartesian-dist-min").then(
    (m) => m.default,
    (e) => {
      cartesian = undefined;
      throw e;
    },
  );
  return cartesian;
}
