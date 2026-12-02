import type { PreviewOut } from "../../api/types";
import { snapshotLabel } from "../combine/describe";
import { PREVIEW_ROWS } from "../combine/PreviewTable";
import { Spinner } from "../../ui/Spinner";

export interface PreviewStripProps {
  name: string;
  preview?: PreviewOut;
  loading: boolean;
  /** Why there is nothing to preview yet ("Add a match to see the combined rows"); hides older rows. */
  paused?: string | null;
  errors?: string[];
  /** When the database rows were taken (the oldest snapshot an input reads). */
  snapshot?: string | null;
}

function cell(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** The combined rows, live, along the bottom of the map while a link is being made or edited. */
export function PreviewStrip({ name, preview, loading, paused, errors, snapshot }: PreviewStripProps) {
  const rows = preview?.row_count ?? 0;
  const title = name.trim() || "Combined";
  const showRows = !paused && !errors?.length && preview && preview.columns.length > 0;
  const heading = preview && !paused ? `${title} · ${rows.toLocaleString("en-US")} ${rows === 1 ? "row" : "rows"} · preview` : `${title} · preview`;

  return (
    <section
      aria-label="Preview of the combined rows"
      className="absolute right-5 bottom-4 left-5 z-30 overflow-hidden rounded-card bg-surface shadow-[0_0_0_.5px_var(--separator),0_10px_32px_-12px_rgba(0,0,0,.22)]"
      style={{ animation: "ui-fade-in 160ms ease-out" }}
    >
      <header className="flex h-9 items-center gap-2 px-3.5 text-[12.5px] leading-4">
        <span role="status" aria-live="polite" className="min-w-0 truncate font-semibold text-label">
          {heading}
        </span>
        {loading && !paused && (
          <span className="flex shrink-0 items-center gap-1.5 text-tertiary">
            <Spinner size={11} label="Updating the preview" /> Updating…
          </span>
        )}
        {snapshot && <span className="ml-auto shrink-0 text-[11.5px] text-tertiary">{`Snapshot ${snapshotLabel(snapshot)}`}</span>}
      </header>
      <div className="h-[132px] overflow-auto border-t border-separator">
        {errors && errors.length > 0 && !paused ? (
          <ul role="alert" className="space-y-1 px-3.5 py-2.5 text-[12.5px] leading-[17px] text-red">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        ) : showRows ? (
          <table aria-label="Combined rows" className="w-max min-w-full border-collapse text-left text-[12px] leading-4 tabular-nums">
            <thead className="sticky top-0 bg-surface">
              <tr>
                {preview.columns.map((c) => (
                  <th key={c} scope="col" className="px-3.5 py-1.5 font-medium whitespace-nowrap text-secondary shadow-[inset_0_-.5px_0_var(--separator)]">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className={loading ? "opacity-70" : undefined}>
              {preview.rows.slice(0, PREVIEW_ROWS).map((r, i) => (
                <tr key={i}>
                  {r.map((v, j) => (
                    <td key={j} className={`px-3.5 py-1 whitespace-nowrap text-label ${typeof v === "number" ? "text-right" : ""}`}>
                      {cell(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="flex h-full items-center justify-center px-6 text-center text-[12.5px] text-secondary">
            {paused ?? (loading ? "Loading the combined rows…" : preview ? "No rows to show." : "The combined rows show here.")}
          </p>
        )}
      </div>
    </section>
  );
}
