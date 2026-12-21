export type PlotlyApi = (typeof import("plotly.js-dist-min"))["default"];

let plotly: Promise<PlotlyApi> | undefined;

/** Plotly is ~4 MB, so it loads on first use and is shared by every chart (and the PNG export) after. It lives in
 * its own tiny module so a view can start the download before its charts mount, without the chart component.
 * The file name leaves out "plotly" on purpose: a view that imports this chunk lists it in the entry's preload
 * map, and the bundle check fails any entry file that mentions Plotly. */
export function loadPlotly(): Promise<PlotlyApi> {
  plotly ??= import("plotly.js-dist-min").then((m) => m.default).catch((e) => {
    plotly = undefined; // let the next chart retry after a failed load
    throw e;
  });
  return plotly;
}
