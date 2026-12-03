import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { expect, test, vi } from "vitest";
import { lazyRetry } from "./lazyRetry";

test("a rejected chunk shows a message, and Try again loads it", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  let fail = true;
  const Lazy = lazyRetry<object>(
    () => (fail ? Promise.reject(new Error("404")) : Promise.resolve({ default: () => <p>loaded</p> })),
    { message: "Couldn't load this view.", reload: true },
  );
  render(
    <Suspense fallback={null}>
      <Lazy />
    </Suspense>,
  );
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load this view.");
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("loaded")).toBeInTheDocument();
  log.mockRestore();
});
