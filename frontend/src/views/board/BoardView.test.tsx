import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import type { Insight } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";
import BoardView from "./BoardView";

vi.mock("../../api/client", () => ({
  api: {
    getInsights: vi.fn(),
    createInsight: vi.fn(),
    patchInsight: vi.fn(),
    deleteInsight: vi.fn(),
    reorderInsights: vi.fn(),
    exportUrl: (wid: string, kind: string) => `/api/workspaces/${wid}/export/${kind}`,
  },
}));
vi.mock("../../components/PlotlyChart", () => ({
  PlotlyChart: () => <div data-testid="chart" />,
  downloadChartPng: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

import { toast } from "sonner";
import { api } from "../../api/client";
import { downloadChartPng } from "../../components/PlotlyChart";
const mocked = vi.mocked(api);

// dnd-kit and Radix menus chain several async steps; give them headroom on a loaded machine.
const SLOW = { timeout: 15_000 };
const WID = "W1";

const insight = (id: string, title: string, extra: Partial<Insight> = {}): Insight => ({
  id,
  title,
  block: { type: "text", text: `Body of ${title}`, format: "markdown" },
  note: null,
  order: 0,
  created_at: "2026-11-30T10:00:00Z",
  ...extra,
});

/** A tiny in-memory board server, so reorders, removals and undo behave like the backend. */
let server: Insight[];
let nextId: number;

let user: ReturnType<typeof userEvent.setup>;
let store: WorkspaceStore;
const originalRect = HTMLElement.prototype.getBoundingClientRect;

beforeAll(() => {
  Element.prototype.scrollIntoView ??= () => {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
  // jsdom has no layout: place each sortable card in a row, 320 px wide, so dnd-kit can measure them.
  HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
    const index = this.getAttribute("data-board-index");
    if (index === null) return originalRect.call(this);
    const left = Number(index) * 340;
    return { x: left, y: 0, left, top: 0, right: left + 320, bottom: 200, width: 320, height: 200, toJSON: () => ({}) } as DOMRect;
  };
});

afterAll(() => {
  HTMLElement.prototype.getBoundingClientRect = originalRect;
});

beforeEach(() => {
  user = userEvent.setup();
  nextId = 1;
  server = [
    insight("a", "Alpha", { order: 0, note: "First note", question_id: "q1" }),
    insight("b", "Beta", { order: 1 }),
    insight("c", "Gamma", { order: 2, block: { type: "chart", figure: { data: [] } } }),
  ];
  const sorted = () => [...server].sort((x, y) => x.order - y.order);
  mocked.getInsights.mockImplementation(async () => ({ insights: sorted().map((i) => ({ ...i })) }));
  mocked.reorderInsights.mockImplementation(async (_w, ids) => {
    ids.forEach((id, n) => {
      const ins = server.find((i) => i.id === id);
      if (ins) ins.order = n;
    });
  });
  mocked.deleteInsight.mockImplementation(async (_w, id) => {
    server = sorted().filter((i) => i.id !== id);
    server.forEach((i, n) => (i.order = n));
  });
  mocked.createInsight.mockImplementation(async (_w, body) => {
    const created = insight(`new${nextId++}`, body.title, { ...body, order: server.length });
    server.push(created);
    return { ...created };
  });
  mocked.patchInsight.mockImplementation(async (_w, id, patch) => {
    const ins = server.find((i) => i.id === id)!;
    Object.assign(ins, patch);
    return { ...ins };
  });
});

afterEach(() => {
  vi.clearAllMocks();
});

function renderBoard() {
  store = createWorkspaceStore();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <BoardView wid={WID} openSettings={() => {}} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

const titles = () => screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"));

test("empty board invites pinning", async () => {
  server = [];
  renderBoard();
  expect(await screen.findByRole("heading", { name: "Nothing pinned yet" })).toBeInTheDocument();
  for (const name of ["Open Briefing", "Open Dashboard", "Ask a question"]) {
    expect(screen.getByRole("button", { name })).toBeInTheDocument();
  }
});

test("cards render in board order with their blocks and notes", async () => {
  renderBoard();
  await screen.findByRole("article", { name: "Alpha" });
  expect(titles()).toEqual(["Alpha", "Beta", "Gamma"]);
  const alpha = screen.getByRole("article", { name: "Alpha" });
  expect(within(alpha).getByText("Body of Alpha")).toBeInTheDocument();
  expect(within(alpha).getByRole("textbox", { name: "Note" })).toHaveValue("First note");
  expect(await screen.findByTestId("chart")).toBeInTheDocument();
});

test("keyboard reorder: space, ArrowRight, space saves the new order", SLOW, async () => {
  renderBoard();
  const handle = await screen.findByRole("button", { name: "Reorder Alpha" });
  handle.focus();
  await user.keyboard(" ");
  await user.keyboard("{ArrowRight}");
  await user.keyboard(" ");
  await waitFor(() => expect(mocked.reorderInsights).toHaveBeenCalledWith(WID, ["b", "a", "c"]));
  expect(titles()).toEqual(["Beta", "Alpha", "Gamma"]);
});

test("a failed reorder rolls back and says so", SLOW, async () => {
  mocked.reorderInsights.mockRejectedValueOnce(new Error("offline"));
  renderBoard();
  const handle = await screen.findByRole("button", { name: "Reorder Alpha" });
  handle.focus();
  await user.keyboard(" ");
  await user.keyboard("{ArrowRight}");
  await user.keyboard(" ");
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't save the new order."));
  await waitFor(() => expect(titles()).toEqual(["Alpha", "Beta", "Gamma"]));
});

test("rename: Enter saves, Escape cancels", async () => {
  renderBoard();
  const alpha = await screen.findByRole("article", { name: "Alpha" });
  const title = within(alpha).getByRole("textbox", { name: "Title" });
  await user.click(title);
  await user.clear(title);
  await user.type(title, "Revenue{Enter}");
  await waitFor(() => expect(mocked.patchInsight).toHaveBeenCalledWith(WID, "a", { title: "Revenue" }));
  expect(await screen.findByRole("article", { name: "Revenue" })).toBeInTheDocument();

  mocked.patchInsight.mockClear();
  const beta = within(screen.getByRole("article", { name: "Beta" })).getByRole("textbox", { name: "Title" });
  await user.click(beta);
  await user.type(beta, " draft{Escape}");
  expect(beta).toHaveValue("Beta");
  expect(beta).not.toHaveFocus();
  expect(mocked.patchInsight).not.toHaveBeenCalled();
});

test("notes save on blur", async () => {
  renderBoard();
  const beta = await screen.findByRole("article", { name: "Beta" });
  const note = within(beta).getByRole("textbox", { name: "Note" });
  await user.click(note);
  await user.type(note, "Check Q3");
  await user.tab();
  await waitFor(() => expect(mocked.patchInsight).toHaveBeenCalledWith(WID, "b", { note: "Check Q3" }));
});

test("Escape in a note cancels the edit", async () => {
  renderBoard();
  const alpha = await screen.findByRole("article", { name: "Alpha" });
  const note = within(alpha).getByRole("textbox", { name: "Note" });
  await user.click(note);
  await user.type(note, " edited{Escape}");
  expect(note).not.toHaveFocus();
  expect(note).toHaveValue("First note");
  expect(mocked.patchInsight).not.toHaveBeenCalled();
});

test("remove shows Undo, which recreates the card at the same position", SLOW, async () => {
  renderBoard();
  await screen.findByRole("article", { name: "Alpha" });
  await user.click(screen.getByRole("button", { name: "More actions for Alpha" }));
  expect(screen.queryByRole("menuitem", { name: "Download PNG" })).not.toBeInTheDocument();
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));

  await waitFor(() => expect(mocked.deleteInsight).toHaveBeenCalledWith(WID, "a"));
  await waitFor(() => expect(screen.queryByRole("article", { name: "Alpha" })).not.toBeInTheDocument());
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Removed from Board", expect.anything()));

  const opts = vi.mocked(toast).mock.calls[0][1] as { action: { label: string; onClick: () => void } };
  expect(opts.action.label).toBe("Undo");
  await act(async () => opts.action.onClick());

  await waitFor(() =>
    expect(mocked.createInsight).toHaveBeenCalledWith(WID, {
      title: "Alpha",
      block: { type: "text", text: "Body of Alpha", format: "markdown" },
      note: "First note",
      question_id: "q1",
    }),
  );
  await waitFor(() => expect(mocked.reorderInsights).toHaveBeenCalledWith(WID, ["new1", "b", "c"]));
  await waitFor(() => expect(titles()).toEqual(["Alpha", "Beta", "Gamma"]));
});

test("charts offer Download PNG", SLOW, async () => {
  renderBoard();
  await screen.findByRole("article", { name: "Gamma" });
  await user.click(screen.getByRole("button", { name: "More actions for Gamma" }));
  await user.click(await screen.findByRole("menuitem", { name: "Download PNG" }));
  await waitFor(() => expect(downloadChartPng).toHaveBeenCalledWith(expect.any(HTMLElement), "Gamma"));
});

test("Export offers the notebook and the report as downloads", SLOW, async () => {
  renderBoard();
  await screen.findByRole("article", { name: "Alpha" });
  await user.click(screen.getByRole("button", { name: "Export" }));
  const notebook = await screen.findByRole("menuitem", { name: "Notebook (.ipynb)" });
  const report = screen.getByRole("menuitem", { name: "Report (.md)" });
  expect(notebook).toHaveAttribute("href", `/api/workspaces/${WID}/export/notebook`);
  expect(report).toHaveAttribute("href", `/api/workspaces/${WID}/export/report`);
  expect(notebook).toHaveAttribute("download");
  expect(screen.getByRole("menuitem", { name: "Report with charts (.html)" })).toHaveAttribute(
    "href",
    `/api/workspaces/${WID}/export/report-html`,
  );
  expect(screen.getByRole("menuitem", { name: "Portable notebook (.ipynb)" })).toHaveAttribute(
    "href",
    `/api/workspaces/${WID}/export/notebook-portable`,
  );
});

test("a focused insight flashes for a second, then focus clears", async () => {
  const scroll = vi.spyOn(Element.prototype, "scrollIntoView");
  renderBoard();
  await screen.findByRole("article", { name: "Beta" });
  act(() => store.dispatch(WID, { type: "focus", insightId: "b" }));
  await waitFor(() => expect(screen.getByRole("article", { name: "Beta" })).toHaveAttribute("data-flash", "true"));
  expect(scroll).toHaveBeenCalled();
  expect(store.getWorkspace(WID).focusInsight).toBe("b");
  await waitFor(() => expect(store.getWorkspace(WID).focusInsight).toBeNull(), { timeout: 2_000 });
  expect(screen.getByRole("article", { name: "Beta" })).not.toHaveAttribute("data-flash", "true");
  scroll.mockRestore();
});
