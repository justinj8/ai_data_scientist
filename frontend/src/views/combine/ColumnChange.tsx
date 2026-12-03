// What an edit does to a saved dataset's columns, shown by Save in the sheet and the map's popover.
import { AlertTriangle } from "lucide-react";
import { quotedList, type ColumnChangeInfo } from "./describe";

/** "Columns changed: …" (spec §6.7), and the datasets Save will leave Broken. Nothing when no column changed. */
export function ColumnChange({ change }: { change: ColumnChangeInfo }) {
  const { removed, added, breaks } = change;
  if (removed.length === 0 && added.length === 0 && breaks.length === 0) return null;
  const parts = [
    removed.length ? `${removed.join(", ")} removed` : "",
    added.length ? `${added.join(", ")} added` : "",
  ].filter(Boolean);
  return (
    <div className="min-w-0 space-y-1 text-[12px] leading-4">
      {parts.length > 0 && (
        <p className="text-secondary">Columns changed: {parts.join("; ")}. Board pins keep their old values.</p>
      )}
      {breaks.length > 0 && (
        <p className="flex gap-1.5 font-medium text-orange">
          <AlertTriangle aria-hidden="true" size={12} strokeWidth={2} className="mt-0.5 shrink-0" />
          <span>
            {quotedList(breaks)} {breaks.length === 1 ? "reads" : "read"} a removed column and will be Broken. Save anyway to keep
            this edit.
          </span>
        </p>
      )}
    </div>
  );
}
