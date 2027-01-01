import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Plus, Sparkles, Trash2 } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { ContextEdit, MetricDef, SourceOut, VerifiedAnswer, WorkspaceContext } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import type { ViewProps } from "../../shell/views";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { fieldClass, fieldLabelClass } from "../../ui/field";
import { IconButton } from "../../ui/IconButton";
import { Shimmer } from "../../ui/Shimmer";
import { applyDraft, describedCount, duplicateName, editOf, isComplete, noteFor, sameEdit, setNote, toSave } from "./contextEdit";

/** Edits are saved this long after the last keystroke, and at once when the view closes. */
const SAVE_DELAY_MS = 700;
const PANE = "glass rounded-[var(--r-pane)] px-6 py-5 max-[560px]:px-4";
const ICON = { size: 14, strokeWidth: 1.75 } as const;

type SaveState = "idle" | "saving" | "saved" | "error";

function Section({ title, hint, children, action }: { title: string; hint: string; children: React.ReactNode; action?: React.ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={PANE}>
      <header className="mb-3 flex items-start gap-3">
        <div className="min-w-0">
          <h2 id={id} className="t-heading m-0 text-[17px] leading-[22px] text-label">
            {title}
          </h2>
          <p className="t-callout m-0 mt-0.5 text-secondary">{hint}</p>
        </div>
        {action && <div className="ml-auto shrink-0">{action}</div>}
      </header>
      {children}
    </section>
  );
}

/** Keeps the edit in step with the server: saves a valid edit after a pause, and flushes on unmount. */
function useAutosave(wid: string, edit: ContextEdit | null, saved: ContextEdit | null) {
  const qc = useQueryClient();
  const [state, setState] = useState<SaveState>("idle");
  const [error, setError] = useState<string | null>(null);
  const pending = useRef<ContextEdit | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flush = useCallback(async () => {
    const next = pending.current;
    pending.current = null;
    if (!next) return;
    setState("saving");
    try {
      const ctx = await api.saveContext(wid, toSave(next));
      qc.setQueryData<WorkspaceContext>(["context", wid], ctx);
      setState("saved");
      setError(null);
    } catch (e) {
      setState("error");
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [wid, qc]);
  const flushRef = useRef(flush);
  useEffect(() => {
    flushRef.current = flush;
  }, [flush]);

  const invalid = edit ? duplicateName(edit.metrics) : null;
  useEffect(() => {
    if (!edit || !saved || invalid || sameEdit(edit, saved)) return;
    pending.current = edit;
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void flushRef.current(), SAVE_DELAY_MS);
  }, [edit, saved, invalid]);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      void flushRef.current(); // leaving the view: save what's waiting
    },
    [],
  );
  return { state, error, invalid };
}

function SaveStatus({ state, error, invalid }: { state: SaveState; error: string | null; invalid: string | null }) {
  const text = invalid
    ? `Two metrics are named "${invalid}". Rename one to save.`
    : state === "saving"
      ? "Saving…"
      : state === "saved"
        ? "All changes saved"
        : state === "error"
          ? `Couldn't save. ${error ?? ""}`
          : "Changes save as you type";
  const tone = invalid || state === "error" ? "text-red" : "text-tertiary";
  return (
    <span role="status" aria-live="polite" className={`t-caption ${tone}`}>
      {text}
    </span>
  );
}

function RulesEditor({ rules, onChange }: { rules: string[]; onChange: (rules: string[]) => void }) {
  return (
    <div className="space-y-2">
      {rules.map((r, i) => (
        <div key={i} className="flex items-center gap-2">
          <input
            aria-label={`Rule ${i + 1}`}
            className={fieldClass}
            value={r}
            maxLength={500}
            placeholder="For example: Exclude test accounts (email ends in @example.com) from every figure."
            onChange={(e) => onChange(rules.map((x, j) => (j === i ? e.target.value : x)))}
          />
          <IconButton label={`Remove rule ${i + 1}`} onClick={() => onChange(rules.filter((_, j) => j !== i))}>
            <Trash2 {...ICON} aria-hidden="true" />
          </IconButton>
        </div>
      ))}
      <Button size="sm" onClick={() => onChange([...rules, ""])}>
        <Plus {...ICON} aria-hidden="true" />
        Add rule
      </Button>
    </div>
  );
}

function MetricCard({
  m,
  n,
  sources,
  onChange,
  onRemove,
}: {
  m: MetricDef;
  n: number;
  sources: SourceOut[];
  onChange: (m: MetricDef) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const unfinished = !isComplete(m) && (m.name.trim() !== "" || m.definition.trim() !== "");
  return (
    <div className="hairline rounded-card bg-surface p-4">
      <div className="grid gap-3 sm:grid-cols-[1fr_140px_auto]">
        <div>
          <label htmlFor={`${id}-name`} className={fieldLabelClass}>
            Name
          </label>
          <input id={`${id}-name`} className={fieldClass} value={m.name} maxLength={80} placeholder="Net revenue" onChange={(e) => onChange({ ...m, name: e.target.value })} />
        </div>
        <div>
          <label htmlFor={`${id}-unit`} className={fieldLabelClass}>
            Unit
          </label>
          <input id={`${id}-unit`} className={fieldClass} value={m.unit ?? ""} maxLength={40} placeholder="USD" onChange={(e) => onChange({ ...m, unit: e.target.value })} />
        </div>
        <div className="flex items-end">
          <IconButton label={`Remove metric ${m.name || n + 1}`} onClick={onRemove}>
            <Trash2 {...ICON} aria-hidden="true" />
          </IconButton>
        </div>
      </div>
      <label htmlFor={`${id}-def`} className={`${fieldLabelClass} mt-3`}>
        Definition
      </label>
      <textarea
        id={`${id}-def`}
        className={`${fieldClass} min-h-[60px] resize-y`}
        value={m.definition}
        maxLength={1000}
        placeholder="Order revenue minus refunds, excluding cancelled orders."
        onChange={(e) => onChange({ ...m, definition: e.target.value })}
      />
      <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_180px]">
        <div>
          <label htmlFor={`${id}-sql`} className={fieldLabelClass}>
            SQL (optional)
          </label>
          <textarea
            id={`${id}-sql`}
            spellCheck={false}
            className={`${fieldClass} min-h-[44px] resize-y font-mono text-[13px]`}
            value={m.sql ?? ""}
            maxLength={4000}
            placeholder="sum(revenue) - sum(refund_amount)"
            onChange={(e) => onChange({ ...m, sql: e.target.value })}
          />
        </div>
        <div>
          <label htmlFor={`${id}-src`} className={fieldLabelClass}>
            Runs on
          </label>
          <select id={`${id}-src`} className={fieldClass} value={m.source ?? ""} onChange={(e) => onChange({ ...m, source: e.target.value || null })}>
            <option value="">Any source</option>
            {sources.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      {unfinished && <p className="t-caption m-0 mt-2 text-orange">A metric is saved once it has a name and a definition.</p>}
    </div>
  );
}

type TableKey = { source: string; table: string };
const keyOf = (k: TableKey) => `${k.source}\u0000${k.table}`;

function ColumnNotes({
  wid,
  sources,
  edit,
  onColumns,
}: {
  wid: string;
  sources: SourceOut[];
  edit: ContextEdit;
  onColumns: (columns: ContextEdit["columns"]) => void;
}) {
  const tables = useMemo(
    () => sources.filter((s) => s.status === "ok").flatMap((s) => s.tables.map((t) => ({ source: s.name, table: t.name, info: t }))),
    [sources],
  );
  const [picked, setPicked] = useState<string | null>(null);
  const current = tables.find((t) => keyOf(t) === picked) ?? tables[0];
  const draft = useMutation({
    mutationFn: (k: TableKey) => api.draftColumns(wid, k.source, k.table),
    onSuccess: (d) => {
      const { columns, filled } = applyDraft(edit.columns, d.source, d.table, d.columns);
      onColumns(columns);
      toast(filled ? `Drafted ${filled} description${filled === 1 ? "" : "s"} from the data` : "Every column already has a description");
    },
    onError: (e) => toast.error(`Couldn't draft descriptions. ${e.message}`),
  });

  if (!tables.length) {
    return <p className="t-callout m-0 text-secondary">Load a file or connect a database, and its columns show here.</p>;
  }
  const cols = current.info.columns;
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <label htmlFor={`${wid}-table`} className="sr-only">
          Table
        </label>
        <select id={`${wid}-table`} className={`${fieldClass.replace("w-full ", "")} max-w-full`} value={keyOf(current)} onChange={(e) => setPicked(e.target.value)}>
          {tables.map((t) => (
            <option key={keyOf(t)} value={keyOf(t)}>
              {t.source} · {t.table} ({describedCount(edit.columns, t.source, t.table)}/{t.info.columns.length} described)
            </option>
          ))}
        </select>
        <Button size="sm" disabled={draft.isPending} onClick={() => draft.mutate(current)}>
          <Sparkles {...ICON} aria-hidden="true" />
          {draft.isPending ? "Drafting…" : "Draft from data"}
        </Button>
      </div>
      <div className="hairline overflow-hidden rounded-card bg-surface">
        {cols.map((c, i) => (
          <div key={c.name} className={`grid items-center gap-x-3 gap-y-1 px-3 py-2 sm:grid-cols-[minmax(120px,220px)_1fr] ${i ? "border-t border-[var(--separator)]" : ""}`}>
            <label htmlFor={`${wid}-col-${i}`} className="min-w-0">
              <span className="block truncate font-mono text-[13px] text-label">{c.name}</span>
              <span className="t-caption block text-tertiary">{c.dtype}</span>
            </label>
            <input
              id={`${wid}-col-${i}`}
              className={fieldClass}
              value={noteFor(edit.columns, current.source, current.table, c.name)}
              maxLength={500}
              placeholder="What this column means"
              onChange={(e) => onColumns(setNote(edit.columns, current.source, current.table, c.name, e.target.value))}
            />
          </div>
        ))}
      </div>
    </div>
  );
}

function VerifiedList({ wid, items, onAsk }: { wid: string; items: VerifiedAnswer[]; onAsk: (q: string) => void }) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: (id: string) => api.removeVerified(wid, id),
    onSuccess: (ctx) => qc.setQueryData(["context", wid], ctx),
    onError: (e) => toast.error(`Couldn't remove it. ${e.message}`),
  });
  if (!items.length) {
    return (
      <p className="t-callout m-0 text-secondary">
        In Ask, choose <span className="font-medium text-label">Mark verified</span> on an answer you've checked. Apollo reuses its method when a
        similar question comes up, and runs its queries again on the current data.
      </p>
    );
  }
  return (
    <ul className="m-0 list-none space-y-2 p-0">
      {[...items].reverse().map((v) => (
        <li key={v.id} className="hairline rounded-card bg-surface px-4 py-3">
          <div className="flex items-start gap-3">
            <BadgeCheck {...ICON} className="mt-0.5 shrink-0 text-green" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="t-callout m-0 font-medium text-label">{v.question}</p>
              <p className="t-caption m-0 mt-0.5 text-tertiary">
                Verified {new Date(v.created_at).toLocaleDateString()} · {v.queries.length} {v.queries.length === 1 ? "query" : "queries"} kept
              </p>
              <details className="mt-1.5">
                <summary className="t-caption cursor-pointer text-accent">Show answer</summary>
                <div className="mt-2 text-[14px] leading-[20px] text-label">
                  <Markdown text={v.answer} />
                </div>
              </details>
            </div>
            <div className="flex shrink-0 gap-1">
              <Button size="sm" variant="plain" onClick={() => onAsk(v.question)}>
                Ask again
              </Button>
              <IconButton label={`Remove verified answer: ${v.question}`} onClick={() => remove.mutate(v.id)} disabled={remove.isPending}>
                <Trash2 {...ICON} aria-hidden="true" />
              </IconButton>
            </div>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** The Context page: what the data means, in the user's words. The agent follows it in every answer. */
export default function ContextView({ wid }: ViewProps) {
  const store = useWorkspaceStoreApi();
  const query = useQuery({ queryKey: ["context", wid], queryFn: () => api.getContext(wid) });
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const [edit, setEdit] = useState<ContextEdit | null>(null);
  // The first load seeds the edit; later saves don't replace it (the user may be typing).
  if (edit === null && query.data) setEdit(editOf(query.data));
  const saved = query.data ? editOf(query.data) : null;
  const save = useAutosave(wid, edit, saved);
  const sources = (schema.data?.sources ?? []).filter((s) => s.kind !== "combined" || s.tables.length > 0);

  const ask = (q: string) => {
    store.dispatch(wid, { type: "prefill", text: q });
    store.dispatch(wid, { type: "view", view: "ask" });
  };

  const header = (
    <header className="mb-5 flex flex-wrap items-end gap-x-3 gap-y-1">
      <div className="min-w-0">
        <h1 className="t-title m-0 text-label">Context</h1>
        <p className="t-callout m-0 mt-1 max-w-[620px] text-pretty text-secondary">
          What your data means. Apollo follows this in every answer, and its reviewer checks answers against your metric definitions.
        </p>
      </div>
      <div className="ml-auto">{edit && <SaveStatus {...save} />}</div>
    </header>
  );

  if (query.isPending || !edit) {
    return (
      <div className="pt-7">
        {header}
        {query.isError ? (
          <div className="flex flex-col items-start gap-3 py-6">
            <p role="alert" className="t-callout m-0 text-red">
              Couldn't load the context. {query.error.message}
            </p>
            <Button size="sm" onClick={() => void query.refetch()}>
              Try again
            </Button>
          </div>
        ) : (
          <div className="space-y-4" aria-hidden="true">
            {[120, 160, 220].map((h) => (
              <Shimmer key={h} className="rounded-[var(--r-pane)]" style={{ height: h }} />
            ))}
          </div>
        )}
      </div>
    );
  }

  const set = (patch: Partial<ContextEdit>) => setEdit((e) => ({ ...(e as ContextEdit), ...patch }));
  const verified = query.data?.verified ?? [];

  return (
    <div className="space-y-4 pt-7">
      {header}
      <Section title="About the business" hint="A few sentences on what the business does and what the data covers.">
        <label htmlFor={`${wid}-about`} className="sr-only">
          About the business
        </label>
        <textarea
          id={`${wid}-about`}
          className={`${fieldClass} min-h-[88px] resize-y`}
          value={edit.about}
          maxLength={4000}
          placeholder="An online outdoor-gear retailer in four regions. Orders are one row per order; revenue is in USD, before refunds."
          onChange={(e) => set({ about: e.target.value })}
        />
      </Section>

      <Section title="Rules" hint="Things every answer must respect, such as filters or fiscal calendars.">
        <RulesEditor rules={edit.rules} onChange={(rules) => set({ rules })} />
      </Section>

      <Section
        title="Metrics"
        hint="Name a metric once and define it. When a question uses it, Apollo computes it exactly this way and says so."
        action={
          <Button size="sm" onClick={() => set({ metrics: [...edit.metrics, { name: "", definition: "" }] })}>
            <Plus {...ICON} aria-hidden="true" />
            Add metric
          </Button>
        }
      >
        {edit.metrics.length ? (
          <div className="space-y-3">
            {edit.metrics.map((m, i) => (
              <MetricCard
                key={m.id ?? `new-${i}`}
                m={m}
                n={i}
                sources={sources}
                onChange={(next) => set({ metrics: edit.metrics.map((x, j) => (j === i ? next : x)) })}
                onRemove={() => set({ metrics: edit.metrics.filter((_, j) => j !== i) })}
              />
            ))}
          </div>
        ) : (
          <p className="t-callout m-0 text-secondary">No metrics yet. Add the ones people ask about most, like revenue, active customers or churn.</p>
        )}
      </Section>

      <Section title="Columns" hint="Say what each column means. Draft from data fills empty ones with types, ranges and common values for you to correct.">
        {schema.isPending ? <Shimmer className="h-40 rounded-card" /> : <ColumnNotes wid={wid} sources={sources} edit={edit} onColumns={(columns) => set({ columns })} />}
      </Section>

      <Section title="Verified answers" hint="Answers you've checked are right. Apollo reuses their method for similar questions.">
        <VerifiedList wid={wid} items={verified} onAsk={ask} />
      </Section>
    </div>
  );
}
