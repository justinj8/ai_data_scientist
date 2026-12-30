/** CSV export for table blocks: RFC 4180 quoting, so commas, quotes and newlines in values survive. */

function cell(v: unknown): string {
  if (v === null || v === undefined) return "";
  const s = typeof v === "object" ? JSON.stringify(v) : String(v);
  return /[",\r\n]/.test(s) || /^\s|\s$/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function toCsv(columns: string[], rows: unknown[][]): string {
  return [columns, ...rows].map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
}

/** A file-name-safe version of a title, for downloads. */
export function fileStem(title: string | null | undefined, fallback = "table"): string {
  const stem = (title ?? "").trim().replace(/[^\w\- ]+/g, "").replace(/\s+/g, "-").slice(0, 60);
  return stem || fallback;
}

/** Download rows as a CSV file (with a BOM so Excel reads UTF-8 correctly). */
export function downloadCsv(columns: string[], rows: unknown[][], title?: string | null): void {
  const blob = new Blob(["\uFEFF", toCsv(columns, rows)], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${fileStem(title)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
