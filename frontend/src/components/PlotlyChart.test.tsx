import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

const react = vi.fn();
const purge = vi.fn();
const downloadImage = vi.fn();
const spy = vi.fn();
const spyFull = vi.fn();
const reactFull = vi.fn();
const purgeFull = vi.fn();

beforeEach(() => {
  vi.resetModules();
  vi.clearAllMocks();
  document.documentElement.removeAttribute("data-theme");
  // Charts of the common trace types draw with the cartesian bundle; the full one is a separate instance.
  vi.doMock("plotly.js-cartesian-dist-min", () => {
    spy();
    return { default: { react, purge, downloadImage } };
  });
  vi.doMock("plotly.js-dist-min", () => {
    spyFull();
    return { default: { react: reactFull, purge: purgeFull, downloadImage } };
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.style.removeProperty("--secondary");
  document.documentElement.style.removeProperty("--accent");
});

const figure = { data: [], layout: {} };

test("plotly is imported lazily", async () => {
  const { default: PlotlyChart } = await import("./PlotlyChart");
  expect(spy).not.toHaveBeenCalled();
  render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(spy).toHaveBeenCalled());
});

test("a shimmer of the chart's height stands in until plotly resolves", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  const { container } = render(<PlotlyChart figure={figure} height={280} />);
  const shimmer = container.querySelector<HTMLElement>("[aria-hidden='true']");
  expect(shimmer).not.toBeNull();
  expect(shimmer!.style.height).toBe("280px");
  await waitFor(() => expect(react).toHaveBeenCalled());
  expect(container.querySelector("[aria-hidden='true']")).toBeNull();
});

test("the module is loaded once however many charts mount", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  render(
    <>
      <PlotlyChart figure={figure} />
      <PlotlyChart figure={figure} />
    </>,
  );
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
  expect(spy).toHaveBeenCalledTimes(1);
});

test("the layout is themed from CSS variables and re-themed when data-theme changes", async () => {
  document.documentElement.style.setProperty("--secondary", "#111111");
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  const layout = react.mock.calls[0][2];
  expect(layout.paper_bgcolor).toBe("rgba(0,0,0,0)");
  expect(layout.plot_bgcolor).toBe("rgba(0,0,0,0)");
  expect(layout.font.color).toBe("#111111");

  document.documentElement.style.setProperty("--secondary", "#eeeeee");
  document.documentElement.setAttribute("data-theme", "dark");
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
  expect(react.mock.calls[1][2].font.color).toBe("#eeeeee");
});

test("charts lead with the accent, follow the theme, hide the modebar and fit their axis labels", async () => {
  document.documentElement.style.setProperty("--accent", "#0071e3");
  const { PlotlyChart } = await import("./PlotlyChart");
  const fig = {
    data: [{ type: "bar", marker: { color: "#636efa" } }, { type: "bar", marker: { color: "#EF553B" } }],
    layout: { margin: { r: 10, t: 30, b: 30 }, yaxis: { title: { text: "y" } } },
  };
  render(<PlotlyChart figure={fig} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  const [, data, layout, config] = react.mock.calls[0];
  expect(layout.colorway[0]).toBe("#0071e3");
  expect(layout.colorway).not.toContain("#0F7C86");
  expect(data[0].marker.color).toBe("#0071e3");
  expect(data[1].marker.color).toBe(layout.colorway[1]);
  expect(layout.xaxis.automargin).toBe(true);
  expect(layout.yaxis.automargin).toBe(true);
  expect(layout.yaxis.title).toMatchObject({ text: "Y" }); // worded, and the figure's title, in the muted axis font
  expect(layout.margin.l).toBeGreaterThanOrEqual(40);
  expect(config.displayModeBar).toBe(false);

  document.documentElement.style.setProperty("--accent", "#0a84ff");
  document.documentElement.setAttribute("data-theme", "dark");
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
  expect(react.mock.calls[1][2].colorway[0]).toBe("#0a84ff");
  expect(react.mock.calls[1][1][0].marker.color).toBe("#0a84ff");
});

test("without tokens the colorway falls back to the light accent", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  expect(react.mock.calls[0][2].colorway[0]).toBe("#0071e3");
});

test("under the system theme, a color-scheme change re-themes the chart", async () => {
  let fire: () => void = () => {};
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false,
    media: q,
    addEventListener: (_: string, cb: () => void) => (fire = cb),
    removeEventListener: () => {},
  }));
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  act(() => fire());
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
});

test("an animated chart glides to new values, except one with a gradient fill, which Plotly can't transition", async () => {
  // Plotly keeps the drawn traces on the element; the next draw animates only from a chart already on screen.
  react.mockImplementation((el: HTMLElement & { data?: unknown[] }, data: unknown[]) => void (el.data = data));
  const { PlotlyChart } = await import("./PlotlyChart");
  const bars = (y: number) => ({ data: [{ type: "bar", x: ["a"], y: [y] }], layout: {} });
  const { rerender } = render(<PlotlyChart figure={bars(1)} animate />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  expect(react.mock.calls[0][2].transition).toBeUndefined(); // the first draw appears at once
  rerender(<PlotlyChart figure={bars(2)} animate />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
  expect(react.mock.calls[1][2].transition).toEqual(expect.objectContaining({ duration: expect.any(Number) }));

  const area = (y: number) => ({
    data: [{ type: "scatter", mode: "lines", x: [1, 2], y: [y, y + 1], fill: "tozeroy", fillgradient: { type: "vertical" } }],
    layout: {},
  });
  rerender(<PlotlyChart figure={area(1)} animate />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(3));
  expect(react.mock.calls[2][2].transition).toBeUndefined();
  react.mockReset();
});

test("unmounting purges the plot", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  const { unmount } = render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(react).toHaveBeenCalled());
  unmount();
  expect(purge).toHaveBeenCalled();
});

test("downloadChartPng goes through the same cached loader", async () => {
  const { downloadChartPng } = await import("./PlotlyChart");
  const el = document.createElement("div");
  el.innerHTML = '<div class="js-plotly-plot"></div>';
  await downloadChartPng(el, "Sales");
  expect(downloadImage).toHaveBeenCalledWith(el.firstElementChild, expect.objectContaining({ format: "png", filename: "Sales" }));
  expect(spy).toHaveBeenCalledTimes(1);
});

test("a failed load shows a message and Retry loads the chart", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  let fail = true;
  vi.doMock("plotly.js-cartesian-dist-min", () => {
    if (fail) throw new Error("chunk gone");
    return { default: { react, purge, downloadImage } };
  });
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  expect(await screen.findByText("Couldn't load the chart.")).toBeInTheDocument();
  expect(log).toHaveBeenCalled();
  expect(react).not.toHaveBeenCalled();
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("Couldn't load the chart.")).toBeNull();
  log.mockRestore();
});

test("a rejected Plotly.react shows the same message", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  react.mockRejectedValueOnce(new Error("bad figure"));
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  expect(await screen.findByText("Couldn't load the chart.")).toBeInTheDocument();
  log.mockRestore();
});

test("theme tokens resolve at draw time, with an alpha", async () => {
  document.documentElement.style.setProperty("--accent", "#0071e3");
  const { PlotlyChart } = await import("./PlotlyChart");
  const fig = { data: [{ type: "bar", marker: { color: "var(--accent)", line: { color: "var(--accent)@0.25" } } }], layout: {} };
  render(<PlotlyChart figure={fig} />);
  await waitFor(() => expect(react).toHaveBeenCalled());
  const marker = (react.mock.calls[0][1] as { marker: { color: string; line: { color: string } } }[])[0].marker;
  expect(marker.color).toBe("#0071e3");
  expect(marker.line.color).toBe("rgba(0,113,227,0.25)");
});

test("clicks and horizontal selections reach the handlers", async () => {
  const handlers: Record<string, (e: unknown) => void> = {};
  react.mockImplementation((el: HTMLElement & Record<string, unknown>) => {
    el.on = (ev: string, fn: (e: unknown) => void) => (handlers[ev] = fn);
    el.removeAllListeners = () => {};
    return Promise.resolve();
  });
  const onPointClick = vi.fn();
  const onSelectX = vi.fn();
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} onPointClick={onPointClick} onSelectX={onSelectX} />);
  await waitFor(() => expect(handlers.plotly_click).toBeDefined());
  handlers.plotly_click({ points: [{ x: 1, y: "West", customdata: ["West"], curveNumber: 0 }] });
  expect(onPointClick).toHaveBeenCalledWith(expect.objectContaining({ y: "West" }));
  handlers.plotly_selected({ range: { x: ["2024-01-01", "2024-02-01"] } });
  expect(onSelectX).toHaveBeenCalledWith(["2024-01-01", "2024-02-01"]);
  handlers.plotly_deselect(undefined);
  expect(onSelectX).toHaveBeenLastCalledWith(null);
  react.mockReset();
});

/** An IntersectionObserver that only fires when the test says so. */
function stubObserver() {
  const live: { cb: IntersectionObserverCallback; options?: IntersectionObserverInit; on: boolean }[] = [];
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      rec;
      constructor(cb: IntersectionObserverCallback, options?: IntersectionObserverInit) {
        this.rec = { cb, options, on: true };
        live.push(this.rec);
      }
      observe() {}
      unobserve() {}
      disconnect() {
        this.rec.on = false;
      }
      takeRecords() {
        return [];
      }
    },
  );
  const scrollIn = () =>
    act(() => {
      for (const o of live.filter((x) => x.on)) o.cb([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
    });
  return { live, scrollIn };
}

/** requestAnimationFrame that only advances when the test says so. */
function stubFrames() {
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
  return () => act(() => frames.splice(0).forEach((f) => f(0)));
}

const tick = () => new Promise((r) => setTimeout(r, 30));

test("an off-screen chart holds its height and draws only once it nears the scroll area", async () => {
  const { live, scrollIn } = stubObserver();
  const { PlotlyChart } = await import("./PlotlyChart");
  const { container } = render(
    <div style={{ overflowY: "auto" }}>
      <PlotlyChart figure={figure} height={260} />
    </div>,
  );
  await waitFor(() => expect(spy).toHaveBeenCalled());
  await tick();
  expect(react).not.toHaveBeenCalled();
  // A plain placeholder of the chart's height, not an animated shimmer.
  expect(container.querySelector("[aria-hidden='true']")).toBeNull();
  expect(container.querySelector<HTMLElement>(".w-full")!.style.minHeight).toBe("260px");
  // The look-ahead is measured from the scrolling pane, not the window.
  expect(live[0].options).toMatchObject({ root: container.firstElementChild, rootMargin: "300px" });

  scrollIn();
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  expect(live.every((o) => !o.on)).toBe(true); // watched once, then let go
});

test("charts draw one at a time, with a frame between draws", async () => {
  const flush = stubFrames();
  const { PlotlyChart } = await import("./PlotlyChart");
  render(
    <>
      <PlotlyChart figure={figure} />
      <PlotlyChart figure={figure} />
    </>,
  );
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  await tick();
  expect(react).toHaveBeenCalledTimes(1);
  flush();
  await waitFor(() => expect(react).toHaveBeenCalledTimes(2));
  expect(react.mock.calls[0][0]).not.toBe(react.mock.calls[1][0]);
});

test("unmounting a chart takes its queued draw back", async () => {
  const flush = stubFrames();
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={figure} />);
  const second = render(<PlotlyChart figure={figure} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  second.unmount();
  flush();
  await tick();
  flush();
  await tick();
  expect(react).toHaveBeenCalledTimes(1);
});


test("common trace types draw with the cartesian bundle, without loading the full one", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={{ data: [{ type: "bar" }, { type: "histogram" }, { y: [1, 2] }, { type: "heatmap" }] }} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  expect(spyFull).not.toHaveBeenCalled();
});

test("a trace type the cartesian bundle lacks loads the full bundle", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={{ data: [{ type: "funnel", x: [3, 2], y: ["a", "b"] }] }} />);
  await waitFor(() => expect(reactFull).toHaveBeenCalledTimes(1));
  expect(react).not.toHaveBeenCalled();
});

test("a chart whose new figure needs the full bundle is cleared and redrawn with it", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  const view = render(<PlotlyChart figure={{ data: [{ type: "bar" }] }} />);
  await waitFor(() => expect(react).toHaveBeenCalledTimes(1));
  view.rerender(<PlotlyChart figure={{ data: [{ type: "waterfall" }] }} />);
  await waitFor(() => expect(reactFull).toHaveBeenCalledTimes(1));
  expect(purge).toHaveBeenCalledTimes(1); // the cartesian instance let go of the plot first
  expect(react).toHaveBeenCalledTimes(1);
});

test("once the full bundle is in, every chart uses it", async () => {
  const { PlotlyChart } = await import("./PlotlyChart");
  render(<PlotlyChart figure={{ data: [{ type: "scattergl" }] }} />);
  await waitFor(() => expect(reactFull).toHaveBeenCalledTimes(1));
  render(<PlotlyChart figure={{ data: [{ type: "bar" }] }} />);
  await waitFor(() => expect(reactFull).toHaveBeenCalledTimes(2));
  expect(spy).not.toHaveBeenCalled();
});
