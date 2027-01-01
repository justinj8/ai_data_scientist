import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { Hypothesis, QuestionRecord } from "../../api/types";
import { linkCitations, Markdown } from "../../components/Markdown";
import { stepLabels } from "./citations";
import { InvestigationEvidence, InvestigationLive } from "./Investigation";
import { emptyThread, threadReducer, type Step, type Turn } from "./reducer";

const hyp = (id: string, over: Partial<Hypothesis> = {}): Hypothesis => ({
  id, title: `Title ${id}`, why: "", test: "", status: "pending", impact: "", summary: "", detail: "", ...over,
});
const step = (step_id: string, hypothesis_id: string, purpose: string, done = true): Step => ({
  step_id, tool: "run_sql", purpose, notesBefore: 0, hypothesis_id,
  ...(done && { output: { blocks: [], is_error: false, duration_s: 0.5 } }),
});

function live(over: Partial<Turn>): Turn {
  const s = threadReducer(emptyThread, { type: "ask", question: "Why?", key: "t", mode: "investigate" });
  return { ...s.turns[0], ...over };
}

test("citations become links, one per label, and other brackets are left alone", () => {
  expect(linkCitations("Fewer buyers [H2.3], checked [H1.1, S1]. See [the docs](x) and [note].")).toBe(
    "Fewer buyers [H2.3](#cite-H2.3), checked [H1.1](#cite-H1.1) [S1](#cite-S1). See [the docs](x) and [note].",
  );
});

test("citation chips call onCite with their label", async () => {
  const cited: string[] = [];
  render(<Markdown text={linkCitations("Shown in [H1.2].")} onCite={(l) => cited.push(l)} />);
  await userEvent.click(screen.getByRole("link", { name: "Show step H1.2" }));
  expect(cited).toEqual(["H1.2"]);
});

test("steps are labelled per branch, as the server cites them", () => {
  const labels = stepLabels([step("a", "scope", ""), step("b", "H1", ""), step("c", "H1", ""), step("d", "H2", ""), step("e", "report", "")]);
  expect([...labels.values()]).toEqual(["S1", "H1.1", "H1.2", "H2.1", "R1"]);
});

test("the reducer tracks hypotheses as they start and finish, and saved investigations hydrate", () => {
  let s = threadReducer(emptyThread, { type: "ask", question: "Why?", key: "t", mode: "investigate" });
  expect(s.turns[0].mode).toBe("investigate");
  s = threadReducer(s, { type: "event", turn: "t", event: { type: "investigation", finding: "Fell 8%.", hypotheses: [hyp("H1"), hyp("H2")] } });
  s = threadReducer(s, { type: "event", turn: "t", event: { type: "hypothesis", hypothesis: hyp("H2", { status: "done", verdict: "rejected" }) } });
  s = threadReducer(s, {
    type: "event", turn: "t",
    event: { type: "step_start", step_id: "t-H1-1", tool: "run_sql", purpose: "p", args: {}, hypothesis_id: "H1" },
  });
  const t = s.turns[0];
  expect(t.investigation?.finding).toBe("Fell 8%.");
  expect(t.investigation?.hypotheses.map((h) => h.status)).toEqual(["pending", "done"]);
  expect(t.steps[0].hypothesis_id).toBe("H1");

  const rec: QuestionRecord = {
    id: "q1", question: "Why?", model_id: "m", answer: "**A.**\n\nB", mode: "investigate",
    investigation: { finding: "f", hypotheses: [hyp("H1", { status: "done", verdict: "supported" })] },
    steps: [{ step_id: "s", tool: "run_sql", blocks: [], is_error: false, hypothesis_id: "H1" }],
  };
  const h = threadReducer(emptyThread, { type: "hydrate", questions: [rec] }).turns[0];
  expect(h.mode).toBe("investigate");
  expect(h.investigation?.hypotheses[0].verdict).toBe("supported");
  expect(h.steps[0].hypothesis_id).toBe("H1");
});

test("live view: scoping first, then each hypothesis with what it is doing", () => {
  const { rerender } = render(<InvestigationLive turn={live({ steps: [step("s1", "scope", "Revenue by month", false)] })} />);
  expect(screen.getByText("Revenue by month")).toBeInTheDocument();
  rerender(
    <InvestigationLive
      turn={live({
        investigation: {
          finding: "Revenue fell 8% in March.",
          hypotheses: [hyp("H1", { status: "running" }), hyp("H2", { status: "done", verdict: "supported", impact: "most of it" }), hyp("H3")],
        },
        steps: [step("s1", "scope", "Revenue by month"), step("h1", "H1", "Orders by region", false)],
      })}
    />,
  );
  const list = screen.getByRole("list", { name: "Hypotheses" });
  expect(within(list).getByText("Orders by region…")).toBeInTheDocument();
  expect(within(list).getByText("most of it")).toBeInTheDocument();
  expect(within(list).getByText("Supported")).toBeInTheDocument();
  expect(within(list).getByText("Waiting for a free slot")).toBeInTheDocument();
});

test("evidence: a citation opens its hypothesis and the cited step", () => {
  const turn: Turn = {
    ...live({}),
    status: "done",
    investigation: {
      finding: "f",
      hypotheses: [hyp("H1", { status: "done", verdict: "supported", detail: "Write-up one." }), hyp("H2", { status: "done", verdict: "rejected" })],
    },
    steps: [step("a", "scope", "Scope query"), step("b", "H1", "First check"), { ...step("c", "H1", "Second check"), code: "select 1", language: "sql" }],
  };
  const { rerender } = render(<InvestigationEvidence turn={turn} focus={null} />);
  expect(screen.getByText("Ruled out")).toBeInTheDocument();
  expect(screen.queryByText("Second check")).not.toBeInTheDocument();
  rerender(<InvestigationEvidence turn={turn} focus={{ label: "H1.2", n: 1 }} />);
  expect(screen.getByText("Write-up one.")).toBeInTheDocument();
  const cited = document.getElementById("t-step-H1.2")!;
  expect(within(cited).getByText("Second check")).toBeInTheDocument();
  expect(within(cited).getAllByRole("button")[0]).toHaveAttribute("aria-expanded", "true");
});
