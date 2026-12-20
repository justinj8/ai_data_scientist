import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { useTheme } from "../hooks/useTheme";
import { ApolloSignature } from "./BrandMark";
import { Button } from "./Button";
import { Menu } from "./Menu";
import { Sheet } from "./Sheet";
import { spring } from "./motion";

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

test("theme override sets data-theme and persists", () => {
  const { result } = renderHook(() => useTheme());
  act(() => result.current.setTheme("dark"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("adsci.theme")).toBe("dark");
});

test("theme defaults to system and leaves data-theme unset", () => {
  const { result } = renderHook(() => useTheme());
  expect(result.current.theme).toBe("system");
  expect(document.documentElement.dataset.theme).toBeUndefined();
});

test("theme survives unavailable storage", () => {
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("denied");
  });
  const { result } = renderHook(() => useTheme());
  expect(() => act(() => result.current.setTheme("light"))).not.toThrow();
  expect(document.documentElement.dataset.theme).toBe("light");
  spy.mockRestore();
});

test("Sheet renders an accessible dialog title", () => {
  render(<Sheet open title="Revenue" onOpenChange={() => {}}>x</Sheet>);
  expect(screen.getByRole("dialog", { name: "Revenue" })).toBeInTheDocument();
});

test("Sheet content is centred statically, not via animation transform", () => {
  render(<Sheet open title="Revenue" onOpenChange={() => {}}>x</Sheet>);
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveClass("inset-x-0", "mx-auto");
  expect(dialog).not.toHaveClass("left-1/2");
});

function Opener({ dropOpener = false }: { dropOpener?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Other</button>
      {!(dropOpener && open) && (
        <button type="button" onClick={() => setOpen(true)}>
          Open sheet
        </button>
      )}
      <Sheet open={open} title="Revenue" onOpenChange={setOpen}>
        x
      </Sheet>
    </>
  );
}

test("Sheet hands focus back to the button that opened it", { timeout: 15_000 }, async () => {
  const user = userEvent.setup();
  render(<Opener />);
  await user.click(screen.getByRole("button", { name: "Open sheet" }));
  await screen.findByRole("dialog", { name: "Revenue" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Open sheet" })).toHaveFocus();
});

test("Sheet leaves focus to the page when its opener is gone", { timeout: 15_000 }, async () => {
  const user = userEvent.setup();
  render(<Opener dropOpener />);
  await user.click(screen.getByRole("button", { name: "Open sheet" }));
  await screen.findByRole("dialog", { name: "Revenue" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Other" })).not.toHaveFocus();
  expect(document.activeElement === document.body || document.activeElement === null).toBe(true);
});

test("Button variants and click", async () => {
  const onClick = vi.fn();
  render(<Button variant="primary" onClick={onClick}>Run</Button>);
  await userEvent.click(screen.getByRole("button", { name: "Run" }));
  expect(onClick).toHaveBeenCalledOnce();
});

test("Menu opens and fires the selected item", async () => {
  const onSelect = vi.fn();
  render(
    <Menu items={[{ label: "Rename", onSelect }]}>
      <button>More</button>
    </Menu>,
  );
  await userEvent.click(screen.getByRole("button", { name: "More" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
  expect(onSelect).toHaveBeenCalledOnce();
});

test("spring constants", () => {
  expect(spring).toEqual({ type: "spring", stiffness: 400, damping: 35 });
});

test("the Apollo signature steers the sun with the pointer, settles on leave and pulses on click", () => {
  render(<ApolloSignature />);
  const sig = screen.getByTestId("apollo-signature");
  sig.getBoundingClientRect = () => ({ left: 0, width: 200, top: 0, height: 30, right: 200, bottom: 30, x: 0, y: 0, toJSON: () => ({}) });
  fireEvent.pointerMove(sig, { clientX: 100 });
  expect(sig.style.getPropertyValue("--sun-dx")).toBe("-4.00px");
  expect(sig.style.getPropertyValue("--sun-dy")).toBe("-2.20px");
  fireEvent.pointerLeave(sig);
  expect(sig.style.getPropertyValue("--sun-dx")).toBe("");
  fireEvent.click(sig);
  expect(sig.hasAttribute("data-pulse")).toBe(true);
  expect(sig.getAttribute("aria-hidden")).toBe("true");
});
