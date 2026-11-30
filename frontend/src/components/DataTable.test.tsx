import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { DataTable } from "./DataTable";

test("DataTable renders only visible rows", () => {
  render(<DataTable columns={["a"]} rows={Array.from({ length: 1000 }, (_, i) => [i])} height={320} />);
  const rows = screen.getAllByRole("row");
  expect(rows.length).toBeLessThan(40);
  // The header row plus a window starting at the first data row.
  expect(within(rows[0]).getByRole("columnheader", { name: "a" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "0" })).toBeInTheDocument();
  expect(screen.queryByRole("cell", { name: "999" })).not.toBeInTheDocument();
});

test("the table reports its full size to assistive technology", () => {
  render(<DataTable columns={["a", "b"]} rows={Array.from({ length: 500 }, (_, i) => [i, `x${i}`])} height={320} />);
  const table = screen.getByRole("table");
  expect(table).toHaveAttribute("aria-rowcount", "501");
});

test("block callers keep working, with the total-rows note", () => {
  render(<DataTable block={{ type: "table", columns: ["region", "n"], rows: [["North", 1200], ["South", 3.14159265]], total_rows: 40 }} maxHeight={260} />);
  expect(screen.getByRole("columnheader", { name: "region" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "1,200" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "3.14159" })).toBeInTheDocument();
  expect(screen.getByText("Showing 2 of 40 rows")).toBeInTheDocument();
});

test("missing values render empty, not as text", () => {
  render(<DataTable columns={["a"]} rows={[[null]]} height={200} />);
  expect(screen.getAllByRole("cell")[0]).toHaveTextContent("");
});
