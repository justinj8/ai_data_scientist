import { Plus, X } from "lucide-react";
import { useState } from "react";
import type { KeyPair } from "../../api/types";
import type { ColumnMeta } from "./catalog";
import { focusRing, linkButton, miniField } from "./controls";

type Side = { label: string; columns: ColumnMeta[] };

export interface MatchRowProps {
  pairs: KeyPair[];
  left: Side;
  right: Side;
  onChange: (pairs: KeyPair[]) => void;
  /** A suggestion is on its way. */
  suggesting?: boolean;
  /** Shown under the pairs, e.g. why no match was suggested. */
  note?: string | null;
}

const complete = (p: KeyPair) => !!p.left && !!p.right;

/** "Match on order_date_month = month", with Change to edit the pairs, add one or remove one. */
export function MatchRow({ pairs, left, right, onChange, suggesting = false, note }: MatchRowProps) {
  const [changing, setChanging] = useState(false);
  // An empty or half-filled pair pauses the preview, so its editor stays open until it is filled or removed.
  const editing = changing || pairs.length === 0 || !pairs.every(complete);

  const set = (i: number, side: "left" | "right", column: string) =>
    onChange(pairs.map((p, n) => (n === i ? { ...p, [side]: column } : p)));

  return (
    <div className="min-w-0">
      {!editing ? (
        <div className="flex min-w-0 items-baseline gap-3">
          <p className="min-w-0 flex-1 truncate text-[13px] leading-[18px] text-label">
            {pairs.map((p, i) => (
              <span key={i}>
                {i > 0 && <span className="text-secondary"> and </span>}
                <span className="font-medium">{`${p.left} = ${p.right}`}</span>
              </span>
            ))}
          </p>
          <button type="button" className={linkButton} onClick={() => setChanging(true)}>
            Change
          </button>
        </div>
      ) : suggesting && pairs.length === 0 ? (
        <p className="text-[13px] leading-[18px] text-secondary">Finding a match…</p>
      ) : (
        <div className="space-y-1.5">
          {pairs.map((p, i) => (
            <div key={i} className="flex min-w-0 flex-wrap items-center gap-1.5">
              <ColumnSelect label={`${left.label} column, pair ${i + 1}`} columns={left.columns} value={p.left} onChange={(c) => set(i, "left", c)} />
              <span aria-hidden="true" className="text-[13px] text-secondary">
                =
              </span>
              <ColumnSelect label={`${right.label} column, pair ${i + 1}`} columns={right.columns} value={p.right} onChange={(c) => set(i, "right", c)} />
              <button
                type="button"
                aria-label={`Remove pair ${i + 1}`}
                title="Remove pair"
                onClick={() => onChange(pairs.filter((_, n) => n !== i))}
                className={`inline-flex size-6 items-center justify-center rounded-full bg-fill text-secondary hover:text-label ${focusRing}`}
              >
                <X size={12} strokeWidth={2} />
              </button>
              {!complete(p) && <span className="text-[12px] leading-4 text-orange">Pick both columns or remove this pair</span>}
            </div>
          ))}
          <div className="flex items-center gap-4 pt-0.5">
            <button type="button" className={`inline-flex items-center gap-1 ${linkButton}`} onClick={() => onChange([...pairs, { left: "", right: "" }])}>
              <Plus size={12} strokeWidth={2} /> Add pair
            </button>
            {changing && pairs.length > 0 && pairs.every(complete) && (
              <button type="button" className={linkButton} onClick={() => setChanging(false)}>
                Done
              </button>
            )}
          </div>
        </div>
      )}
      {note && <p className="mt-1 text-[12px] leading-4 text-secondary">{note}</p>}
    </div>
  );
}

function ColumnSelect({ label, columns, value, onChange }: { label: string; columns: ColumnMeta[]; value: string; onChange: (c: string) => void }) {
  const known = columns.some((c) => c.name === value);
  return (
    <select aria-label={label} className={`${miniField} max-w-[45%] sm:max-w-52`} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">Choose a column…</option>
      {value && !known && <option value={value}>{value}</option>}
      {columns.map((c) => (
        <option key={c.name} value={c.name}>
          {c.name}
        </option>
      ))}
    </select>
  );
}
