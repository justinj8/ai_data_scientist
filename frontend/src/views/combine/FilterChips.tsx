import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useId, useState } from "react";
import { api } from "../../api/client";
import type { ColType, Condition, Op, Scalar } from "../../api/types";
import { Button } from "../../ui/Button";
import type { ColumnMeta } from "./catalog";
import { describeCondition, opLabel, show } from "./describe";
import { focusRing, linkButton, miniField } from "./controls";

const MAX_IN = 200;

const OPS: Record<ColType, Op[]> = {
  text: ["=", "!=", "contains", "in", "is_empty", "not_empty"],
  number: ["=", "!=", ">", ">=", "<", "<=", "between", "in", "is_empty", "not_empty"],
  date: ["between", ">=", "<=", ">", "<", "=", "is_empty", "not_empty"],
  bool: ["=", "is_empty", "not_empty"],
};
const DEFAULT_OP: Record<ColType, Op> = { text: "=", number: ">=", date: "between", bool: "=" };

type Draft = { column: string; op: Op; a: string; b: string };

function draftOf(c: Condition | null, columns: ColumnMeta[]): Draft {
  if (!c) {
    const first = columns[0];
    return { column: first?.name ?? "", op: first ? DEFAULT_OP[first.type] : "=", a: "", b: "" };
  }
  const v = c.value;
  if (Array.isArray(v)) {
    return c.op === "between" ? { column: c.column, op: c.op, a: show(v[0]), b: show(v[1]) } : { column: c.column, op: c.op, a: v.map(show).join(", "), b: "" };
  }
  return { column: c.column, op: c.op, a: show(v), b: "" };
}

function parse(raw: string, type: ColType): Scalar | undefined {
  const s = raw.trim();
  if (!s) return undefined;
  if (type === "number") {
    const n = Number(s);
    return Number.isFinite(n) ? n : undefined;
  }
  if (type === "bool") return s === "true";
  return s;
}

/** The draft as a condition, or null while it is incomplete. */
function build(d: Draft, type: ColType): Condition | null {
  if (!d.column) return null;
  if (d.op === "is_empty" || d.op === "not_empty") return { column: d.column, op: d.op };
  if (d.op === "between") {
    const a = parse(d.a, type);
    const b = parse(d.b, type);
    return a === undefined || b === undefined ? null : { column: d.column, op: d.op, value: [a, b] };
  }
  if (d.op === "in") {
    const parts = d.a.split(",").map((p) => parse(p, type));
    if (parts.some((p) => p === undefined) || parts.length === 0 || parts.length > MAX_IN) return null;
    return { column: d.column, op: d.op, value: parts as Scalar[] };
  }
  const a = parse(d.a, type);
  return a === undefined ? null : { column: d.column, op: d.op, value: a };
}

export interface FilterChipsProps {
  /** The table's name, used in labels ("Add condition on orders"). */
  table: string;
  columns: ColumnMeta[];
  conditions: Condition[];
  onChange: (conditions: Condition[]) => void;
  /**
   * Where to read sample values for text suggestions (the overview's first rows). Only for file and combined
   * tables (R15): a database table's overview would pull up to 200,000 rows just to fill a list.
   */
  sample?: { wid: string; source: string; table: string };
}

/** "Only rows where…" for one table: condition chips joined with AND, each editable in place. */
export function FilterChips({ table, columns, conditions, onChange, sample }: FilterChipsProps) {
  // null: closed; -1: adding; n: editing chip n
  const [editing, setEditing] = useState<number | null>(null);
  const typeOf = (c: string): ColType => columns.find((m) => m.name === c)?.type ?? "text";

  return (
    <div className="min-w-0">
      <ul className="flex flex-wrap items-center gap-1.5" aria-label={`Conditions on ${table}`}>
        {conditions.map((c, i) => {
          const text = describeCondition(c, typeOf(c.column));
          return (
            <li
              key={`${i}-${text}`}
              className={`inline-flex h-6 max-w-full items-center rounded-full bg-fill pr-0.5 pl-2.5 text-[12px] leading-4 ${editing === i ? "shadow-[inset_0_0_0_1px_var(--accent)]" : ""}`}
            >
              <button type="button" onClick={() => setEditing(i)} className={`truncate rounded-full text-label ${focusRing}`}>
                {text}
              </button>
              <button
                type="button"
                aria-label={`Remove ${text}`}
                onClick={() => {
                  setEditing(null);
                  onChange(conditions.filter((_, n) => n !== i));
                }}
                className={`ml-0.5 inline-flex size-5 items-center justify-center rounded-full text-tertiary hover:bg-fill hover:text-label ${focusRing}`}
              >
                <X size={11} strokeWidth={2} />
              </button>
            </li>
          );
        })}
        <li>
          <button
            type="button"
            aria-label={`Add condition on ${table}`}
            disabled={columns.length === 0 || editing === -1}
            onClick={() => setEditing(-1)}
            className={`inline-flex h-6 items-center gap-1 ${linkButton}`}
          >
            <Plus size={12} strokeWidth={2} /> Add condition
          </button>
        </li>
      </ul>
      {editing !== null && (
        <ConditionEditor
          key={editing}
          table={table}
          columns={columns}
          initial={editing >= 0 ? (conditions[editing] ?? null) : null}
          sample={sample}
          onCancel={() => setEditing(null)}
          onDone={(c) => {
            onChange(editing >= 0 ? conditions.map((old, n) => (n === editing ? c : old)) : [...conditions, c]);
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}

function ConditionEditor({
  table,
  columns,
  initial,
  sample,
  onCancel,
  onDone,
}: {
  table: string;
  columns: ColumnMeta[];
  initial: Condition | null;
  sample?: FilterChipsProps["sample"];
  onCancel: () => void;
  onDone: (c: Condition) => void;
}) {
  const uid = useId();
  const [d, setD] = useState<Draft>(() => draftOf(initial, columns));
  const type = columns.find((c) => c.name === d.column)?.type ?? "text";
  const ops = OPS[type];
  const cond = build(d, type);
  const valueless = d.op === "is_empty" || d.op === "not_empty";

  // Text values: suggest the distinct values among the table's first rows. Quietly: while they load, or if they
  // can't be read, the field is a plain text field. Its own key, so it never stands in for the inspector's overview.
  const wantsValues = !!sample && type === "text" && !valueless;
  const overview = useQuery({
    queryKey: ["combine-values", sample?.wid, sample?.source, sample?.table],
    queryFn: () => api.getOverview(sample!.wid, sample!.source, sample!.table),
    enabled: wantsValues,
    staleTime: 60_000,
    retry: false,
  });
  const values = (() => {
    const p = overview.data?.preview;
    const i = p ? p.columns.indexOf(d.column) : -1;
    if (!p || i < 0) return [];
    const seen = new Set(p.rows.map((r) => r[i]).filter((v) => v !== null && v !== undefined && v !== "").map(String));
    return [...seen].sort((a, b) => a.localeCompare(b)).slice(0, 50);
  })();

  const inputType = type === "number" ? "number" : type === "date" ? "date" : "text";
  const valueField = (which: "a" | "b", label: string) =>
    type === "bool" ? (
      <select aria-label={label} className={miniField} value={d[which]} onChange={(e) => setD({ ...d, [which]: e.target.value })}>
        <option value="">Choose…</option>
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    ) : (
      <input
        aria-label={label}
        type={d.op === "in" ? "text" : inputType}
        list={wantsValues && d.op !== "in" ? `${uid}-values` : undefined}
        placeholder={d.op === "in" ? "West, East" : undefined}
        className={`${miniField} ${d.op === "in" ? "w-44" : inputType === "date" ? "w-36" : "w-32"}`}
        value={d[which]}
        onChange={(e) => setD({ ...d, [which]: e.target.value })}
        onKeyDown={(e) => {
          if (e.key === "Enter" && cond) {
            e.preventDefault();
            onDone(cond);
          }
        }}
      />
    );

  return (
    <div
      role="group"
      aria-label={initial ? `Edit condition on ${table}` : `New condition on ${table}`}
      // Escape closes this editor, not the sheet around it (see ESCAPE_LOCAL)
      data-escape-local=""
      onKeyDown={(e) => {
        if (e.key === "Escape") onCancel();
      }}
      className="mt-2 flex flex-wrap items-center gap-1.5 rounded-control bg-fill p-2"
    >
      <select
        aria-label="Column"
        className={`${miniField} max-w-40`}
        value={d.column}
        onChange={(e) => {
          const t = columns.find((c) => c.name === e.target.value)?.type ?? "text";
          setD({ column: e.target.value, op: OPS[t].includes(d.op) ? d.op : DEFAULT_OP[t], a: "", b: "" });
        }}
      >
        {columns.map((c) => (
          <option key={c.name} value={c.name}>
            {c.name}
          </option>
        ))}
      </select>
      <select aria-label="Condition" className={miniField} value={d.op} onChange={(e) => setD({ ...d, op: e.target.value as Op })}>
        {ops.map((op) => (
          <option key={op} value={op}>
            {opLabel(op, type)}
          </option>
        ))}
      </select>
      {!valueless &&
        (d.op === "between" ? (
          <>
            {valueField("a", "From")}
            <span className="text-[12px] text-secondary">and</span>
            {valueField("b", "To")}
          </>
        ) : (
          valueField("a", "Value")
        ))}
      {wantsValues && (
        <datalist id={`${uid}-values`}>
          {values.map((v) => (
            <option key={v} value={v} />
          ))}
        </datalist>
      )}
      <span className="ml-auto flex items-center gap-1">
        <Button size="sm" variant="plain" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" disabled={!cond} onClick={() => cond && onDone(cond)}>
          {initial ? "Update" : "Add"}
        </Button>
      </span>
    </div>
  );
}
