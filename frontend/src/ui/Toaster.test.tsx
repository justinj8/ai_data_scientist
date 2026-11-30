import { act, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { toast } from "sonner";
import { Toaster } from "./Toaster";

test("toasts use the app material and an accent action", async () => {
  render(<Toaster />);
  const onClick = vi.fn();
  act(() => void toast("Removed from Board", { action: { label: "Undo", onClick } }));
  const undo = await screen.findByRole("button", { name: "Undo" });
  expect(undo).toHaveClass("text-accent");
  const card = screen.getByText("Removed from Board").closest("li");
  expect(card).toHaveClass("material", "rounded-card");
  undo.click();
  expect(onClick).toHaveBeenCalledOnce();
});
