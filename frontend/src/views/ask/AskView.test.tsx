import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { AgentEvent, QuestionRecord } from "../../api/types";
import { createWorkspaceStore, WorkspaceStoreProvider, type WorkspaceStore } from "../../state/workspaces";
import AskView from "./AskView";

vi.mock("../../api/client", () => ({
  api: {
    streamAsk: vi.fn(),
    getQuestions: vi.fn(),
    getSchema: vi.fn(),
    listWorkspaces: vi.fn(),
    models: vi.fn(),
    createInsight: vi.fn(),
    updateWorkspace: vi.fn(),
    getConfig: vi.fn(),
  },
}));
vi.mock("../../components/PlotlyChart", () => ({
  PlotlyChart: () => <div data-testid="chart" />,
}));
vi.mock("sonner", () => ({ toast: vi.fn() }));

import { toast } from "sonner";
import { api } from "../../api/client";
import { clearModelKey, setModelKey } from "../../api/publicMode";
const mocked = vi.mocked(api);

const SLOW = { timeout: 15_000 };
const WID = "W1";
const model = { id: "m", provider: "anthropic" as const, family: "opus", display_name: "M", supports_tools: true };

type Stream = { emit: (e: AgentEvent) => void; end: () => void; signal?: AbortSignal };

function controllableStream(): Stream {
  const s: Stream = { emit: () => {}, end: () => {} };
  mocked.streamAsk.mockImplementationOnce(
    (_w, _q, _m, signal, onEvent) =>
      new Promise<void>((resolve, reject) => {
        s.emit = (e) => act(() => onEvent(e));
        s.end = resolve;
        s.signal = signal;
        signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      }),
  );
  return s;
}

const ANSWER = [
  "**The West, by about 11%.**",
  "West orders average $112 against $101 elsewhere.",
  "",
  "**Suggested follow-ups:**",
  "- Is the gap seasonal?",
  "- Which products drive it?",
].join("\n");

const chartStep: AgentEvent[] = [
  { type: "step_start", step_id: "s1", tool: "run_sql", purpose: "Average order value by region", code: "select region", language: "sql", args: {} },
  {
    type: "step_output",
    step_id: "s1",
    blocks: [{ type: "chart", figure: { data: [] }, title: "AOV by region" }],
    is_error: false,
    duration_s: 0.4,
  },
];

let store: WorkspaceStore;
let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  vi.clearAllMocks();
  user = userEvent.setup();
  store = createWorkspaceStore();
  store.dispatch(WID, { type: "view", view: "ask" });
  mocked.getQuestions.mockResolvedValue({ questions: [] });
  mocked.getSchema.mockResolvedValue({
    sources: [{ name: "files", kind: "file", status: "ok", tables: [{ name: "orders", columns: [] }, { name: "customers", columns: [] }] }],
  });
  mocked.listWorkspaces.mockResolvedValue({
    workspaces: [{ id: WID, name: "Retail", created_at: "", updated_at: "", model_key: "sonnet" }],
  });
  mocked.models.mockResolvedValue({ default: "opus", choices: [] });
});

function renderView(openSettings = () => {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceStoreProvider store={store}>
        <AskView wid={WID} openSettings={openSettings} />
      </WorkspaceStoreProvider>
    </QueryClientProvider>,
  );
}

const composer = () => screen.getByRole("textbox", { name: "Question" });

test("streams deltas live, then shows the headline answer", SLOW, async () => {
  const s = controllableStream();
  renderView();
  await waitFor(() => expect(store.getWorkspace(WID).hydrated).toBe(true));
  await waitFor(() => expect(mocked.listWorkspaces).toHaveBeenCalled());
  await user.type(composer(), "Which region has the highest AOV?{Enter}");

  expect(screen.getByText("Which region has the highest AOV?")).toBeInTheDocument();
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalled());
  expect(mocked.streamAsk.mock.calls[0].slice(0, 3)).toEqual([WID, "Which region has the highest AOV?", "sonnet"]);
  expect(composer()).toHaveValue("");

  s.emit({ type: "model", question_id: "q1", model, billed_to: "api_key" });
  chartStep.forEach(s.emit);
  s.emit({ type: "text_delta", text: "**The West" });
  // Live text shows before the stream finishes.
  expect(screen.getByText(/\*\*The West/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

  s.emit({ type: "text_delta", text: ANSWER.slice("**The West".length) });
  s.emit({ type: "answer_start" });
  expect(screen.getByRole("heading", { name: "The West, by about 11%." })).toBeInTheDocument();
  s.emit({ type: "answer", text: ANSWER, revised: false });
  s.emit({ type: "verification", status: "verified", ungrounded: [], issues: [], notes: [] });
  s.emit({ type: "done", question_id: "q1", answer: ANSWER, steps: 1 });
  s.end();

  expect(await screen.findByText("✓ Verified")).toBeInTheDocument();
  expect(screen.getByText(/West orders average/)).toBeInTheDocument();
  expect(await screen.findByTestId("chart")).toBeInTheDocument();
  const pill = screen.getByRole("button", { name: /How I got this · 1 step · \d+(\.\d)?s/ });
  expect(pill).toHaveAttribute("aria-expanded", "false");
  await user.click(pill);
  expect(pill).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: /Average order value by region/ })).toBeInTheDocument();

  // Follow-ups are pulled out of the answer into pills.
  expect(screen.queryByText("Suggested follow-ups:")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Is the gap seasonal?" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument());
});

test("Stop aborts the controller", SLOW, async () => {
  const s = controllableStream();
  renderView();
  await waitFor(() => expect(store.getWorkspace(WID).hydrated).toBe(true));
  await user.type(composer(), "q{Enter}");
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalled());
  const controller = store.getWorkspace(WID).streaming;
  expect(controller).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Stop" }));
  expect(controller?.signal.aborted).toBe(true);
  expect(s.signal?.aborted).toBe(true);
  expect(await screen.findByText("Stopped.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("Shift+Enter adds a newline instead of sending", async () => {
  renderView();
  await user.type(composer(), "line one{Shift>}{Enter}{/Shift}line two");
  expect(composer()).toHaveValue("line one\nline two");
  expect(mocked.streamAsk).not.toHaveBeenCalled();
});

test("a prefill lands in the focused composer and is cleared", async () => {
  store.dispatch(WID, { type: "prefill", text: "Tell me more about: Revenue grew" });
  renderView();
  await waitFor(() => expect(composer()).toHaveValue("Tell me more about: Revenue grew"));
  expect(composer()).toHaveFocus();
  expect(store.getWorkspace(WID).prefill).toBeNull();
});

test("history loads on first open and shows saved answers", async () => {
  const rec: QuestionRecord = {
    id: "q0",
    question: "Old question?",
    model_id: "m",
    steps: [],
    answer: "**Old headline.**\nOld body.",
    verification: { status: "warnings", ungrounded: ["31%"], issues: [], notes: [] },
  };
  mocked.getQuestions.mockResolvedValue({ questions: [rec] });
  renderView();
  expect(await screen.findByRole("heading", { name: "Old headline." })).toBeInTheDocument();
  expect(mocked.getQuestions).toHaveBeenCalledWith(WID);
  await user.click(screen.getByRole("button", { name: "Checked with notes" }));
  expect(within(screen.getByRole("dialog", { name: "Verification notes" })).getByText(/31%/)).toBeInTheDocument();
});

test("a follow-up pill asks it, and Pin to Board saves the chart", SLOW, async () => {
  const s = controllableStream();
  renderView();
  await waitFor(() => expect(store.getWorkspace(WID).hydrated).toBe(true));
  await user.type(composer(), "q{Enter}");
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalled());
  s.emit({ type: "model", question_id: "q1", model, billed_to: "api_key" });
  chartStep.forEach(s.emit);
  s.emit({ type: "answer", text: ANSWER, revised: false });
  s.emit({ type: "done", question_id: "q1", answer: ANSWER, steps: 1 });
  s.end();

  mocked.createInsight.mockResolvedValue({ id: "i1", title: "t", block: { type: "text", text: "", format: "plain" }, order: 0, created_at: "" });
  await user.click(await screen.findByRole("button", { name: "Pin to Board" }));
  await waitFor(() =>
    expect(mocked.createInsight).toHaveBeenCalledWith(WID, {
      title: "The West, by about 11%.",
      block: { type: "chart", figure: { data: [] }, title: "AOV by region" },
      note: "The West, by about 11%.",
      question_id: "q1",
    }),
  );
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Pinned to Board", expect.anything()));

  controllableStream();
  await user.click(screen.getByRole("button", { name: "Is the gap seasonal?" }));
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalledTimes(2));
  expect(mocked.streamAsk.mock.calls[1][1]).toBe("Is the gap seasonal?");
});

test("a settled answer can be copied, asked again, or edited back into the composer", SLOW, async () => {
  const s = controllableStream();
  renderView();
  await waitFor(() => expect(store.getWorkspace(WID).hydrated).toBe(true));
  await user.type(composer(), "Which region?{Enter}");
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalled());
  s.emit({ type: "model", question_id: "q1", model, billed_to: "api_key" });
  s.emit({ type: "answer", text: ANSWER, revised: false });
  s.emit({ type: "done", question_id: "q1", answer: ANSWER, steps: 0 });
  s.end();

  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  await user.click(await screen.findByRole("button", { name: "Copy" }));
  expect(writeText).toHaveBeenCalledWith(ANSWER);
  expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(await screen.findByText("Answer ready.")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Edit question" }));
  await waitFor(() => expect(composer()).toHaveValue("Which region?"));

  controllableStream();
  await user.click(screen.getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalledTimes(2));
  expect(mocked.streamAsk.mock.calls[1][1]).toBe("Which region?");
});

test("an empty workspace suggests first questions", async () => {
  renderView();
  expect(await screen.findByRole("heading", { name: "Ask a question about your data" })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: /highest average order value/ })).toBeInTheDocument();
});

test("a queued question sends on arrival and leaves focus in the composer", SLOW, async () => {
  const stream = controllableStream();
  store.dispatch(WID, { type: "queue-ask", text: "Which region sells most?" });
  renderView();
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalledWith(WID, "Which region sells most?", "sonnet", expect.anything(), expect.any(Function)));
  expect(store.getWorkspace(WID).queuedAsk).toBeNull();
  expect(composer()).toHaveFocus();
  stream.end();
});

test("a question queued while the Ask view is already open sends and refocuses", SLOW, async () => {
  renderView();
  await screen.findByText("Ask a question about your data");
  (document.activeElement as HTMLElement | null)?.blur();
  const stream = controllableStream();
  act(() => store.dispatch(WID, { type: "queue-ask", text: "Top customers?" }));
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalledWith(WID, "Top customers?", "sonnet", expect.anything(), expect.any(Function)));
  expect(composer()).toHaveFocus();
  expect(await screen.findByRole("region", { name: "Top customers?" })).toBeInTheDocument();
  stream.end();
});

test("a question queued while another is running waits in the composer instead of being lost", SLOW, async () => {
  const stream = controllableStream();
  await act(async () => {
    store.dispatch(WID, { type: "queue-ask", text: "First" });
  });
  renderView();
  await waitFor(() => expect(mocked.streamAsk).toHaveBeenCalledTimes(1));
  act(() => store.dispatch(WID, { type: "queue-ask", text: "Second" }));
  await waitFor(() => expect(composer()).toHaveValue("Second"));
  expect(mocked.streamAsk).toHaveBeenCalledTimes(1);
  stream.end();
});

test("composer explains the key requirement when public and no key", SLOW, async () => {
  mocked.getConfig.mockResolvedValue({ public: true });
  const openSettings = vi.fn();
  renderView(openSettings);
  expect(await screen.findByText("Ask runs on your own API key. Add one to start.")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "Question" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Add a model" }));
  expect(openSettings).toHaveBeenCalled();
});

test("composer is the normal one when public with a key", SLOW, async () => {
  mocked.getConfig.mockResolvedValue({ public: true });
  setModelKey("anthropic", "sk-test-123");
  try {
    renderView();
    expect(await screen.findByRole("textbox", { name: "Question" })).toBeInTheDocument();
    expect(screen.queryByText("Ask runs on your own API key. Add one to start.")).not.toBeInTheDocument();
  } finally {
    clearModelKey();
  }
});

