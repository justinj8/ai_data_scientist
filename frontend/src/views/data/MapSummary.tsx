import type { ColType, MapCard, MapLink } from "../../api/types";
import { mapSummary } from "./mapStats";

const TYPES: { type: ColType; label: string; color: string }[] = [
  { type: "number", label: "Numbers", color: "var(--accent)" },
  { type: "text", label: "Text", color: "var(--chart-2)" },
  { type: "date", label: "Dates", color: "var(--chart-3)" },
  { type: "bool", label: "Yes/no", color: "var(--chart-4)" },
];

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

/** A small pane over the map's corner that sums up everything loaded. */
export function MapSummary({ cards, links }: { cards: MapCard[]; links: MapLink[] }) {
  if (cards.length === 0) return null;
  const s = mapSummary(cards, links);
  return (
    <aside
      aria-label="Data summary"
      className="glass pointer-events-auto absolute top-4 right-4 z-30 w-[248px] rounded-card px-4 py-3 text-[12px] leading-4 max-[700px]:hidden"
    >
      <p className="t-figure m-0 text-[20px] leading-6 text-label">{plural(s.rows, "row")}</p>
      <p className="m-0 mt-0.5 text-secondary">
        {plural(s.tables, "table")}, {plural(s.columns, "column")}
        {s.unknownRows > 0 && `, ${s.unknownRows} not counted`}
      </p>
      {s.columns > 0 && (
        <>
          <div className="mt-3 flex h-1.5 overflow-hidden rounded-full bg-fill" role="img" aria-label={TYPES.map((t) => `${s.types[t.type]} ${t.label.toLowerCase()}`).join(", ")}>
            {TYPES.map((t) =>
              s.types[t.type] ? <span key={t.type} style={{ width: `${(s.types[t.type] / s.columns) * 100}%`, background: t.color }} /> : null,
            )}
          </div>
          <ul className="m-0 mt-2 grid list-none grid-cols-2 gap-x-3 gap-y-1 p-0">
            {TYPES.filter((t) => s.types[t.type]).map((t) => (
              <li key={t.type} className="flex items-center gap-1.5 text-secondary">
                <span aria-hidden="true" className="size-2 shrink-0 rounded-full" style={{ background: t.color }} />
                <span className="flex-1 truncate">{t.label}</span>
                <span className="text-label tabular-nums">{s.types[t.type]}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <dl className="m-0 mt-3 space-y-1 border-t-[0.5px] border-separator pt-2.5">
        {s.largest && (
          <div className="flex justify-between gap-3">
            <dt className="text-tertiary">Largest</dt>
            <dd className="m-0 min-w-0 truncate text-label" title={s.largest.name}>
              {s.largest.name} <span className="text-secondary tabular-nums">{Math.round(s.largest.share * 100)}%</span>
            </dd>
          </div>
        )}
        <div className="flex justify-between gap-3">
          <dt className="text-tertiary">ID columns</dt>
          <dd className="m-0 text-label tabular-nums">{s.keys}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-tertiary">Combined datasets</dt>
          <dd className="m-0 text-label tabular-nums">{s.links}</dd>
        </div>
      </dl>
    </aside>
  );
}
