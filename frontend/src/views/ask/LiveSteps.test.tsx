import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { LiveSteps } from "./LiveSteps";
import type { Turn } from "./reducer";

const turn = (steps: Turn["steps"]): Turn => ({
  key: "k",
  id: "q",
  question: "Which region leads?",
  status: "running",
  provisional: "",
  final: false,
  answer: null,
  revised: false,
  plan: null,
  notes: [],
  steps,
  verification: null,
  error: null,
  startedAt: Date.now(),
  durationS: null,
  model: null,
  mode: "ask",
  investigation: null,
});

test("finished steps show their time; the running one spins; nothing else is pending", () => {
  render(
    <LiveSteps
      turn={turn([
        { step_id: "a", tool: "run_sql", purpose: "Revenue by region", notesBefore: 0, output: { blocks: [], is_error: false, duration_s: 1.24 } },
        { step_id: "b", tool: "statistical_test", purpose: "Test the gap", notesBefore: 0 },
      ])}
    />,
  );
  const [done, running] = within(screen.getByRole("list", { name: "Progress" })).getAllByRole("listitem");
  expect(within(done).getByText("Revenue by region")).toBeInTheDocument();
  expect(within(done).getByLabelText("Done")).toBeInTheDocument();
  expect(within(done).getByText("1.2s")).toBeInTheDocument();
  expect(within(running).getByText("Test the gap")).toBeInTheDocument();
  expect(within(running).getByText("Statistical test")).toBeInTheDocument();
  expect(screen.queryByText("Deciding the next step…")).not.toBeInTheDocument();
});

test("between steps it says what the model is doing", () => {
  render(<LiveSteps turn={turn([])} />);
  expect(screen.getByText("Reading the question…")).toBeInTheDocument();
});
