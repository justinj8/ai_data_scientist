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

test("a preloaded component renders at once, with no fallback", async () => {
  const factory = vi.fn(() => Promise.resolve({ default: () => <p>ready</p> }));
  const Lazy = lazyRetry<object>(factory, { message: "Couldn't load this view." });
  Lazy.preload();
  Lazy.preload(); // asking twice fetches once
  await Promise.resolve();
  await Promise.resolve();
  render(
    <Suspense fallback={<p>loading</p>}>
      <Lazy />
    </Suspense>,
  );
  // Synchronously there: no fallback, so React has nothing to hold back for its 300 ms reveal throttle.
  expect(screen.getByText("ready")).toBeInTheDocument();
  expect(screen.queryByText("loading")).toBeNull();
  expect(factory).toHaveBeenCalledTimes(1);
});

test("a failed preload is tried again when the component renders", async () => {
  let fail = true;
  const Lazy = lazyRetry<object>(
    () => (fail ? Promise.reject(new Error("offline")) : Promise.resolve({ default: () => <p>back</p> })),
    { message: "Couldn't load this view." },
  );
  Lazy.preload();
  await new Promise((r) => setTimeout(r, 0));
  fail = false;
  render(
    <Suspense fallback={null}>
      <Lazy />
    </Suspense>,
  );
  expect(await screen.findByText("back")).toBeInTheDocument();
});
