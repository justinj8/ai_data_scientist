import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import type { SourceOut } from "../../api/types";

const api = vi.hoisted(() => ({ getSchema: vi.fn(), listDatasets: vi.fn(), columnTypes: vi.fn() }));
vi.mock("../../api/client", async (orig) => ({ ...(await orig<typeof import("../../api/client")>()), api }));

import { useCatalog } from "./catalog";

// SQLite keeps dates as TEXT: /schema says text, the recipe catalog reads ISO dates as dates.
const SOURCES: SourceOut[] = [
  {
    name: "shop",
    kind: "database",
    dialect: "sqlite",
    status: "ok",
    tables: [
      {
        name: "orders",
        row_count: 10,
        columns: [
          { name: "order_date", dtype: "TEXT", nullable: false },
          { name: "revenue", dtype: "REAL", nullable: false },
        ],
      },
    ],
  },
];

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  api.getSchema.mockResolvedValue({ sources: SOURCES });
  api.listDatasets.mockResolvedValue({ datasets: [] });
  api.columnTypes.mockResolvedValue({
    columns: [
      { name: "order_date", type: "date" },
      { name: "revenue", type: "number" },
    ],
  });
});

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

test("chosen tables are typed by the recipe catalog, not by their schema dtype", async () => {
  const ref = { source: "shop", table: "orders" };
  const { result } = renderHook(() => useCatalog("w1", undefined, [ref]), { wrapper });
  await waitFor(() => expect(result.current.find(ref)?.columns.find((c) => c.name === "order_date")?.type).toBe("date"));
  expect(api.columnTypes).toHaveBeenCalledWith("w1", ref);
});

test("until the catalog answers, the schema dtype stands in", async () => {
  api.columnTypes.mockReturnValue(new Promise(() => {}));
  const ref = { source: "shop", table: "orders" };
  const { result } = renderHook(() => useCatalog("w1", undefined, [ref]), { wrapper });
  await waitFor(() => expect(result.current.find(ref)).toBeDefined());
  expect(result.current.find(ref)?.columns.map((c) => c.type)).toEqual(["text", "number"]);
});
