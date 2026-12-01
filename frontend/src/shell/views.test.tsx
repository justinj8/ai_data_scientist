import { render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { expect, test, vi } from "vitest";

test("a view whose chunk fails to load shows the retry message instead of crashing", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  vi.doMock("../views/briefing/BriefingView", () => {
    throw new Error("stale chunk");
  });
  const { DEFAULT_VIEWS } = await import("./views");
  const Briefing = DEFAULT_VIEWS.briefing;
  render(
    <Suspense fallback={null}>
      <Briefing wid="W1" openSettings={() => {}} />
    </Suspense>,
  );
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load this view.");
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  log.mockRestore();
});
