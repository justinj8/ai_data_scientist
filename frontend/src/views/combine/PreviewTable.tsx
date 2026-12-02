import type { PreviewOut } from "../../api/types";
import { DataTable } from "../../components/DataTable";
import { Shimmer } from "../../ui/Shimmer";
import { Spinner } from "../../ui/Spinner";
import { previewCell } from "./describe";

export const PREVIEW_ROWS = 50;

const HEIGHT = 220;

export interface PreviewTableProps {
  preview?: PreviewOut;
  loading: boolean;
  /** Set while the recipe is incomplete: the last table (if any) is dimmed under this message. */
  paused?: string | null;
  errors?: string[];
}

/** The live preview: the first 50 combined rows, dimmed with a reason while the recipe can't be previewed. */
export function PreviewTable({ preview, loading, paused, errors }: PreviewTableProps) {
  const total = preview?.row_count ?? 0;
  const caption = !preview
    ? null
    : total > PREVIEW_ROWS
      ? `Showing the first ${PREVIEW_ROWS} of ${total.toLocaleString()} rows`
      : `${total.toLocaleString()} ${total === 1 ? "row" : "rows"}`;

  return (
    <div className="min-w-0">
      <div className="mb-1.5 flex h-4 items-center gap-2 text-[12px] leading-4 text-secondary">
        <span role="status" aria-live="polite">
          {paused && preview ? "Preview paused" : caption}
        </span>
        {loading && !paused && (
          <span className="flex items-center gap-1.5 text-tertiary">
            <Spinner size={11} label="Updating the preview" /> Updating…
          </span>
        )}
      </div>
      {errors && errors.length > 0 && (
        <ul role="alert" className="mb-2 space-y-1 text-[13px] leading-[18px] text-red">
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
      {preview && preview.columns.length > 0 ? (
        <div className="relative">
          <div
            className={`transition-opacity duration-150 ${paused || (errors && errors.length) ? "pointer-events-none opacity-35" : loading ? "opacity-70" : ""}`}
            inert={!!paused}
          >
            <DataTable columns={preview.columns} rows={preview.rows.slice(0, PREVIEW_ROWS)} height={HEIGHT} label="Combined rows" format={previewCell} />
          </div>
          {paused && (
            <p className="absolute inset-0 flex items-center justify-center px-6 text-center text-[13px] leading-[18px] font-medium text-label">
              {paused}
            </p>
          )}
        </div>
      ) : loading && !paused ? (
        <Shimmer className="w-full" style={{ height: 120 }} />
      ) : (
        <div className="flex h-[120px] items-center justify-center rounded-control bg-fill px-6 text-center text-[13px] leading-[18px] text-secondary">
          {paused ?? (preview ? "No rows to show." : "The combined rows show here.")}
        </div>
      )}
    </div>
  );
}
