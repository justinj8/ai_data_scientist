import { Plus, X } from "lucide-react";
import { useState } from "react";
import type { Agg, Bucket, GroupKey, Measure, Summarize, SummarizeHint } from "../../api/types";
import { Button } from "../../ui/Button";
import type { ColumnMeta } from "./catalog";
import { describeSummary } from "./describe";
import { focusRing, linkButton, miniField } from "./controls";

const BUCKETS: Bucket[] = ["day", "week", "month", "quarter", "year"];
const AGGS: { value: Agg; label: string }[] = [
  { value: "sum", label: "sum" },
  { value: "mean", label: "average" },
  { value: "count", label: "count" },
  { value: "min", label: "minimum" },
  { value: "max", label: "maximum" },
];
export interface SummarizeRowProps {
  /** The table's name ("orders"). */
  table: string;
  /** The table's own columns (a summary groups and measures these). */
  columns: ColumnMeta[];
  summarize: Summarize | null;
  /** The suggested summary for this table, offered again after it was removed. */
  hint?: SummarizeHint | null;
  onChange: (summarize: Summarize | null) => void;
  /** Start with the editor open (when the person asked to summarize this table). */
  startEditing?: boolean;
  onEditingChange?: (editing: boolean) => void;
}

/** Summarize first: "orders summed per month and region" with Change, or the suggestion when it was removed. */
export function SummarizeRow({ table, columns, summarize, hint, onChange, startEditing = false, onEditingChange }: SummarizeRowProps) {
  const [editing, setEditingState] = useState(startEditing);
  const setEditing = (v: boolean) => {
    setEditingState(v);
    onEditingChange?.(v);
  };

  if (editing) {
    return (
      <SummaryEditor
        table={table}
        columns={columns}
        initial={summarize ?? (hint ? { by: hint.by, measures: hint.measures } : { by: [], measures: [] })}
        canRemove={!!summarize}
        onCancel={() => setEditing(false)}
        onDone={(s) => {
          onChange(s);
          setEditing(false);
        }}
      />
    );
  }
  if (!summarize) {
    if (!hint) return null;
    return (
      <div className="flex min-w-0 items-baseline gap-3">
        <p className="min-w-0 flex-1 text-[13px] leading-[18px] text-secondary">
          Suggested: {describeSummary(table, hint)}. {hint.reason}
        </p>
        <button type="button" className={linkButton} onClick={() => onChange({ by: hint.by, measures: hint.measures })}>
          Summarize first
        </button>
      </div>
    );
  }
  return (
    <div className="flex min-w-0 items-baseline gap-3">
      <p className="min-w-0 flex-1 truncate text-[13px] leading-[18px] text-label">{describeSummary(table, summarize)}</p>
      <button type="button" className={linkButton} aria-label={`Change how ${table} is summarized`} onClick={() => setEditing(true)}>
        Change
      </button>
    </div>
  );
}

function SummaryEditor({
  table,
  columns,
  initial,
  canRemove,
  onCancel,
  onDone,
}: {
  table: string;
  columns: ColumnMeta[];
  initial: Summarize;
  canRemove: boolean;
  onCancel: () => void;
  onDone: (s: Summarize | null) => void;
}) {
  const [by, setBy] = useState<GroupKey[]>(initial.by.map((k) => ({ ...k })));
  const [measures, setMeasures] = useState<Measure[]>(initial.measures.map((m) => ({ ...m })));
  const typeOf = (c: string) => columns.find((m) => m.name === c)?.type;
  const numbers = columns.filter((c) => c.type === "number");
  const valid = by.length + measures.length > 0 && by.every((k) => k.column) && measures.every((m) => m.column);

  return (
    <div
      role="group"
      aria-label={`Summarize ${table}`}
      data-escape-local=""
      onKeyDown={(e) => {
        if (e.key === "Escape") onCancel();
      }}
      className="space-y-2 rounded-control bg-fill p-2.5"
    >
      <div className="space-y-1.5">
        <p className="text-[12px] leading-4 text-secondary">One row per</p>
        {by.map((k, i) => (
          <div key={i} className="flex flex-wrap items-center gap-1.5">
            <select
              aria-label={`Group ${i + 1}`}
              className={`${miniField} max-w-48`}
              value={k.column}
              onChange={(e) => setBy(by.map((o, n) => (n === i ? { column: e.target.value, bucket: typeOf(e.target.value) === "date" ? "month" : null } : o)))}
            >
              <option value="">Choose a column…</option>
              {columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
            {typeOf(k.column) === "date" && (
              <select
                aria-label={`Group ${i + 1} by`}
                className={miniField}
                value={k.bucket ?? ""}
                onChange={(e) => setBy(by.map((o, n) => (n === i ? { ...o, bucket: (e.target.value || null) as Bucket | null } : o)))}
              >
                <option value="">exact date</option>
                {BUCKETS.map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>
            )}
            <RemoveButton label={`Remove group ${i + 1}`} onClick={() => setBy(by.filter((_, n) => n !== i))} />
          </div>
        ))}
        <button type="button" className={`inline-flex items-center gap-1 ${linkButton}`} onClick={() => setBy([...by, { column: "" }])}>
          <Plus size={12} strokeWidth={2} /> Add group
        </button>
      </div>
      <div className="space-y-1.5">
        <p className="text-[12px] leading-4 text-secondary">Values</p>
        {measures.map((m, i) => (
          <div key={i} className="flex flex-wrap items-center gap-1.5">
            <select
              aria-label={`Value ${i + 1} total`}
              className={miniField}
              value={m.agg}
              onChange={(e) => setMeasures(measures.map((o, n) => (n === i ? { ...o, agg: e.target.value as Agg } : o)))}
            >
              {AGGS.map((a) => (
                <option key={a.value} value={a.value}>
                  {a.label}
                </option>
              ))}
            </select>
            <span className="text-[12px] text-secondary">of</span>
            <select
              aria-label={`Value ${i + 1}`}
              className={`${miniField} max-w-48`}
              value={m.column}
              onChange={(e) => setMeasures(measures.map((o, n) => (n === i ? { ...o, column: e.target.value } : o)))}
            >
              <option value="">Choose a column…</option>
              {(m.agg === "count" ? columns : numbers.length ? numbers : columns).map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
            <RemoveButton label={`Remove value ${i + 1}`} onClick={() => setMeasures(measures.filter((_, n) => n !== i))} />
          </div>
        ))}
        <button
          type="button"
          className={`inline-flex items-center gap-1 ${linkButton}`}
          onClick={() => setMeasures([...measures, { column: numbers[0]?.name ?? "", agg: "sum" }])}
        >
          <Plus size={12} strokeWidth={2} /> Add value
        </button>
      </div>
      <div className="flex items-center gap-1 pt-1">
        {canRemove && (
          <Button size="sm" variant="plain" className="text-red" onClick={() => onDone(null)}>
            Don't summarize
          </Button>
        )}
        <span className="ml-auto flex items-center gap-1">
          <Button size="sm" variant="plain" onClick={onCancel}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" disabled={!valid} onClick={() => onDone({ by, measures })}>
            Apply
          </Button>
        </span>
      </div>
    </div>
  );
}

function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className={`inline-flex size-6 items-center justify-center rounded-full bg-surface text-secondary hover:text-label ${focusRing}`}
    >
      <X size={12} strokeWidth={2} />
    </button>
  );
}
