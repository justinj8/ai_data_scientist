import { render } from "@testing-library/react";
import { expect, test } from "vitest";
import { Glyph } from "./Glyph";

test("an empty state's symbol is a line drawing hidden from assistive tech", () => {
  const { container } = render(<Glyph name="board" />);
  const tile = container.firstElementChild!;
  expect(tile.getAttribute("aria-hidden")).toBe("true");
  const svg = tile.querySelector("svg")!;
  expect(svg.getAttribute("fill")).toBe("none");
  expect(svg.getAttribute("stroke")).toBe("currentColor");
  expect(svg.querySelectorAll("rect")).toHaveLength(4);
});
