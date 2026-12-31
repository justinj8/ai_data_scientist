import type { Overview } from "../api/types";
import { columnFlag, completeness } from "./columnFlags";

type Column = Overview["columns"][number];

const KIND: Record<string, string> = {
  numeric: "Number",
  categorical: "Category",
  datetime: "Date",
  boolean: "Yes/no",
  text: "Text",
  id: "ID",
};



/** Every column at a glance: its kind, how complete it is (a bar), how many distinct values it holds, and
 *  a flag for columns that need care. */
export function ColumnProfiles({ columns }: { columns: Column[] }) {
  const flagged = columns.filter((c) => columnFlag(c)?.tone === "warn").length;
  return (
    <div>
      <p className="t-caption m-0 mb-2 text-secondary">
        {Math.round((completeness(columns) ?? 1) * 1000) / 10}% of cells filled
        {flagged > 0 && `, ${flagged} ${flagged === 1 ? "column needs" : "columns need"} a look`}
      </p>
      <ul className="m-0 max-h-[320px] list-none overflow-auto rounded-card bg-surface p-0 hairline">
        {columns.map((c) => {
          const filled = Math.max(0, 100 - c.missing_pct);
          const flag = columnFlag(c);
          return (
            <li
              key={c.name}
              className="grid grid-cols-[minmax(0,1fr)_64px_58px] items-center gap-3 border-b-[0.5px] border-separator px-3 py-2 last:border-b-0"
            >
              <div className="min-w-0">
                <p className="m-0 flex min-w-0 items-center gap-1.5 text-[13px] leading-[18px] text-label">
                  <span className="truncate" title={c.name}>
                    {c.name}
                  </span>
                  {flag && (
                    <span
                      className={`shrink-0 rounded-[5px] px-1.5 text-[10.5px] leading-4 font-semibold ${
                        flag.tone === "warn" ? "bg-orange/12 text-orange" : "bg-fill text-secondary"
                      }`}
                    >
                      {flag.label}
                    </span>
                  )}
                </p>
                <p className="m-0 text-[11.5px] leading-4 text-tertiary">{KIND[c.semantic] ?? c.semantic}</p>
              </div>
              <div title={`${filled.toFixed(1)}% filled`}>
                <div className="h-1.5 overflow-hidden rounded-full bg-fill" aria-hidden="true">
                  <div className={`h-full rounded-full ${filled < 50 ? "bg-orange" : "bg-accent"}`} style={{ width: `${filled}%` }} />
                </div>
                <p className="m-0 mt-0.5 text-right text-[11px] leading-[14px] text-secondary tabular-nums">
                  {filled >= 99.95 ? "Full" : `${filled.toFixed(filled >= 99 ? 1 : 0)}%`}
                  <span className="sr-only"> filled</span>
                </p>
              </div>
              <p className="m-0 text-right text-[12px] leading-4 text-label tabular-nums" title={`${c.n_unique.toLocaleString()} distinct values`}>
                {c.n_unique >= 10_000 ? `${Math.round(c.n_unique / 1000)}k` : c.n_unique.toLocaleString()}
                <span className="block text-[11px] text-tertiary">distinct</span>
              </p>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
