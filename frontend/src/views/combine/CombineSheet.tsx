import * as Switch from "@radix-ui/react-switch";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronsUpDown, Plus, X } from "lucide-react";
import { useEffect, useId, useReducer, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { api, ApiError } from "../../api/client";
import type { KeyPair, Recipe, Ref, Summarize, SummarizeHint } from "../../api/types";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { fieldClass, fieldLabelClass } from "../../ui/field";
import { Menu } from "../../ui/Menu";
import { Sheet } from "../../ui/Sheet";
import { Shimmer } from "../../ui/Shimmer";
import { COMBINED_SOURCE, outputColumns, refChosen, refKey, useCatalog, type TableOption } from "./catalog";
import { focusRing, keepEscapeLocal, linkButton } from "./controls";
import { FilterChips } from "./FilterChips";
import { KeepControl, Segmented } from "./KeepControl";
import { MatchRow } from "./MatchRow";
import { columnChange, explosionWarning } from "./describe";
import { MatchStats } from "./MatchStats";
import { PreviewTable } from "./PreviewTable";
import { SourceChip } from "./SourceChip";
import { defaultName, emptyDraft, isPreviewable, MAX_INPUTS, recipeReducer, type RecipeDraft } from "./recipe";
import { SummarizeRow } from "./SummarizeRow";
import { usePreview } from "./usePreview";
import { ColumnChange } from "./ColumnChange";

/**
 * Start from part of a recipe ("Combine with…" picks the first table), or edit a saved dataset: from its saved
 * recipe, or from an unsaved draft of it (the map's popover opening the sheet mid-edit).
 */
export type CombinePrefill = Partial<Recipe> | { datasetId: string; recipe?: Recipe };

export interface CombineSheetProps {
  wid: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  prefill?: CombinePrefill;
}

const WIDTH = 620;
const MAX_NAME = 80;
const complete = (k: KeyPair) => !!k.left && !!k.right;
const blankRef: Ref = { source: "", table: "" };

function initDraft(prefill: CombinePrefill | undefined): RecipeDraft {
  const draft = emptyDraft();
  if (prefill && "datasetId" in prefill) return prefill.recipe ? { id: prefill.datasetId, recipe: prefill.recipe, dirty: true } : draft;
  if (!prefill) return draft;
  const recipe: Recipe = { ...draft.recipe, ...prefill };
  const inputs = [...recipe.inputs];
  while (inputs.length < 2) inputs.push({ ref: blankRef, filter: [], summarize: null });
  recipe.inputs = recipe.kind === "join" ? inputs.slice(0, 2) : inputs.slice(0, MAX_INPUTS);
  if (recipe.kind === "stack") recipe.keys = [];
  return { recipe, dirty: false };
}

/** The guided way to combine tables: pick, filter, match, check the numbers and the rows, name, save. */
export function CombineSheet(props: CombineSheetProps) {
  // Mounted only while open, so every opening starts from its prefill and nothing lingers.
  return props.open ? <CombineDialog {...props} /> : null;
}

export default CombineSheet;

function CombineDialog({ wid, onOpenChange, prefill }: CombineSheetProps) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const editingId = prefill && "datasetId" in prefill ? prefill.datasetId : undefined;
  const [draft, dispatch] = useReducer(recipeReducer, prefill, initDraft);
  const recipe = draft.recipe;
  const catalog = useCatalog(wid, editingId, recipe.inputs.map((i) => i.ref));

  // Editing: load the saved recipe once the dataset list arrives.
  const editing = editingId ? catalog.datasets?.find((d) => d.id === editingId) : undefined;
  // An unsaved draft from the popover is already the recipe to edit.
  const [loaded, setLoaded] = useState(!editingId || !!(prefill && "recipe" in prefill && prefill.recipe));
  useEffect(() => {
    if (editing && !loaded) {
      dispatch({ type: "load", dataset: editing });
      setLoaded(true);
    }
  }, [editing, loaded]);
  const missing = !!editingId && !!catalog.datasets && !editing;

  const options = recipe.inputs.map((inp) => catalog.find(inp.ref));
  const labels = recipe.inputs.map((inp, i) => options[i]?.label ?? ("dataset" in inp.ref ? "" : inp.ref.table));

  // The name follows the tables until the person types one.
  const [nameTouched, setNameTouched] = useState(!!editingId || !!(prefill && "name" in prefill && prefill.name));
  const taken = (catalog.datasets ?? []).filter((d) => d.id !== editingId).map((d) => d.name);
  const autoName = defaultName(recipe, labels, taken);
  useEffect(() => {
    if (loaded && !nameTouched && autoName !== recipe.name) dispatch({ type: "setName", name: autoName });
  }, [loaded, nameTouched, autoName, recipe.name]);

  // Suggested match: asked for whenever the two tables of a join change.
  const [suggesting, setSuggesting] = useState(false);
  const [hint, setHint] = useState<SummarizeHint | null>(null);
  const [matchNote, setMatchNote] = useState<string | null>(null);
  const seq = useRef(0);
  const suggest = async (left: Ref, right: Ref) => {
    const n = ++seq.current;
    setSuggesting(true);
    setHint(null);
    setMatchNote(null);
    try {
      const out = await api.suggestKeys(wid, left, right);
      if (n !== seq.current) return;
      const top = out.suggestions[0];
      if (top) dispatch({ type: "applySuggestion", suggestion: top, hint: out.summarize, suggestions: out.suggestions });
      else setMatchNote("No shared columns found. Pick the columns that hold the same values.");
      setHint(out.summarize);
    } catch (e) {
      if (n === seq.current) setMatchNote(`Couldn't suggest a match: ${(e as Error).message}`);
    } finally {
      if (n === seq.current) setSuggesting(false);
    }
  };
  const suggestIfReady = (r: Recipe) => {
    if (r.kind === "join" && r.keys.length === 0 && r.inputs.length === 2 && r.inputs.every((i) => refChosen(i.ref))) {
      void suggest(r.inputs[0].ref, r.inputs[1].ref);
    }
  };
  // A prefill with both tables but no match gets its suggestion at once.
  const prefilled = useRef(false);
  useEffect(() => {
    if (prefilled.current || editingId) return;
    prefilled.current = true;
    suggestIfReady(recipe);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, for the prefill
  }, []);

  // A suggestion still on its way is dropped: it is for other tables, or the person is choosing the pairs.
  const cancelSuggest = () => {
    seq.current++;
    setSuggesting(false);
  };

  const pick = (i: number, ref: Ref) => {
    if (refKey(ref) === refKey(recipe.inputs[i].ref)) return;
    cancelSuggest();
    setHint(null);
    setMatchNote(null);
    dispatch({ type: "setInput", i, ref });
    if (recipe.kind === "join" && i < 2) {
      const other = recipe.inputs[1 - i].ref;
      if (refChosen(other)) void suggest(i === 0 ? ref : other, i === 0 ? other : ref);
    }
  };

  const setKind = (kind: Recipe["kind"]) => {
    if (kind === recipe.kind) return;
    cancelSuggest();
    dispatch({ type: "setKind", kind });
    if (kind === "join") suggestIfReady({ ...recipe, kind, inputs: recipe.inputs.slice(0, 2), keys: recipe.keys });
  };

  // A summary changes the side's columns: key pairs on columns that are gone are cleared, so the editor asks again.
  const [summarizing, setSummarizing] = useState<number | null>(null);
  const summarize = (i: number, s: Summarize | null) => {
    dispatch({ type: "setSummarize", i, summarize: s });
    const cols = new Set(outputColumns({ ...recipe.inputs[i], summarize: s }, options[i]?.columns ?? []).map((c) => c.name));
    const side = i === 0 ? "left" : "right";
    const keys = recipe.keys.map((k) => (k[side] && !cols.has(k[side]) ? { ...k, [side]: "" } : k));
    if (JSON.stringify(keys) !== JSON.stringify(recipe.keys)) dispatch({ type: "setKeys", pairs: keys });
  };

  const preview = usePreview(wid, recipe, { enabled: loaded, id: editingId });
  const data = preview.data;
  const guard = data ? explosionWarning(data.estimated_rows, data.warnings) : null;
  const ready = isPreviewable(recipe);

  // Why the preview is paused and Save is off, in the order the person fills the sheet.
  const join = recipe.kind === "join";
  const tablesChosen = recipe.inputs.length >= 2 && recipe.inputs.every((i) => refChosen(i.ref));
  const halfPair = join && recipe.keys.some((k) => !complete(k));
  const keysOk = !join || (recipe.keys.length > 0 && !halfPair);
  const named = !!recipe.name.trim();
  const footerHint = !tablesChosen
    ? join
      ? "Pick two tables"
      : "Pick the tables to stack"
    : !keysOk
      ? halfPair
        ? "Finish or remove the empty pair"
        : suggesting
          ? "Finding a match…"
          : "Add a match"
      : !named
        ? "Name it"
        : (preview.errors?.length ?? 0) > 0
          ? "Fix the problem above to save"
          : guard
            ? "Summarize or filter first to save"
            : null;
  const paused = !tablesChosen
    ? join
      ? "Pick two tables to see the combined rows"
      : "Pick the tables to see the stacked rows"
    : !keysOk
      ? data
        ? "Finish the match to update the preview"
        : "Add a match to see the combined rows"
      : !named
        ? "Name it to update the preview"
        : null;

  const showStats = !!data && !paused && !preview.errors?.length;

  // Names are saved trimmed; "Save anyway" confirms an edit that leaves datasets reading this one Broken.
  const save = useMutation({
    mutationFn: (confirmBreaking: boolean) => {
      const r = { ...recipe, name: recipe.name.trim() };
      return editingId ? api.updateDataset(wid, editingId, r, confirmBreaking) : api.createDataset(wid, r);
    },
    onSuccess: (ds) => {
      for (const key of [["schema", wid], ["datasets", wid], ["datamap", wid], ["briefing", wid]]) {
        void qc.invalidateQueries({ queryKey: key });
      }
      const slug = ds.slug;
      toast(`Combined ${ds.name}`, {
        action: { label: "Open", onClick: () => store.dispatch(wid, { type: "inspect", target: { source: COMBINED_SOURCE, table: slug } }) },
      });
      onOpenChange(false);
    },
  });
  const change = editingId ? columnChange(showStats ? data : undefined, save.error) : columnChange(undefined, null);
  const breaking = change.breaks.length > 0;
  // A refused breaking save is shown by the column note, not again as an error.
  const refused = !!save.error && save.error instanceof ApiError && !!save.error.breaks?.length;
  const saveErrors =
    save.error && !refused ? (save.error instanceof ApiError && save.error.errors?.length ? save.error.errors : [save.error.message]) : [];
  // Wait for the preview of what is on screen: its warnings (the explosion guard) decide whether Save is allowed.
  const canSave = loaded && ready && !preview.loading && !preview.errors?.length && !guard && !save.isPending;

  const nameId = useId();
  const trimmed = recipe.name.trim();
  const footer = (
    <>
      <p className="mr-auto min-w-0 truncate text-[12px] leading-4 text-secondary">{footerHint}</p>
      <Button onClick={() => onOpenChange(false)}>Cancel</Button>
      <Button variant="primary" disabled={!canSave} onClick={() => save.mutate(breaking)} className="max-w-[60%]">
        <span className="truncate">
          {save.isPending ? "Saving…" : breaking ? "Save anyway" : trimmed ? `Save as "${trimmed}"` : "Save"}
        </span>
      </Button>
    </>
  );

  return (
    <Sheet
      open
      onOpenChange={(o) => !o && !save.isPending && onOpenChange(false)}
      title={join ? "Combine two tables" : "Stack tables"}
      description={
        join
          ? "We'll match rows on the columns they share. The database side is saved as a snapshot you can refresh."
          : "We'll line up columns with the same name and note which table each row came from."
      }
      width={WIDTH}
      footer={footer}
      onEscapeKeyDown={keepEscapeLocal}
    >
      {missing ? (
        <p role="alert" className="t-callout py-6 text-center text-secondary">
          This combined dataset no longer exists.
        </p>
      ) : !loaded || catalog.loading ? (
        <div className="space-y-3 pt-2" aria-label="Loading tables">
          <Shimmer className="h-7 w-40" />
          <div className="grid gap-3 sm:grid-cols-2">
            <Shimmer className="h-[76px]" />
            <Shimmer className="h-[76px]" />
          </div>
          <Shimmer className="h-32" />
        </div>
      ) : (
        <div className="space-y-4 pt-2">
          {catalog.error && (
            <p role="alert" className="t-callout text-red">
              Couldn't load the tables: {catalog.error.message}
            </p>
          )}
          <Segmented
            label="Combine by"
            value={recipe.kind}
            onChange={setKind}
            options={[
              { value: "join", label: "Join" },
              { value: "stack", label: "Stack" },
            ]}
          />

          <TablePickers
            kind={recipe.kind}
            refs={recipe.inputs.map((i) => i.ref)}
            options={catalog.options}
            chosen={options}
            onPick={pick}
            onAdd={() => dispatch({ type: "addInput" })}
            onRemove={(i) => dispatch({ type: "removeInput", i })}
          />

          {tablesChosen && (
            <Row label="Only rows where…">
              <div className="space-y-2.5">
                {recipe.inputs.map((inp, i) => (
                  <div key={i} className="min-w-0">
                    {recipe.inputs.length > 1 && <p className="mb-1 truncate text-[12px] leading-4 text-secondary">{labels[i]}</p>}
                    <FilterChips
                      table={labels[i]}
                      columns={options[i]?.columns ?? []}
                      conditions={inp.filter}
                      onChange={(conditions) => dispatch({ type: "setFilter", i, conditions })}
                      // R15: value suggestions for file and combined tables only, never a database pull
                      sample={options[i] && options[i].tone !== "database" ? { wid, ...options[i].inspect } : undefined}
                    />
                  </div>
                ))}
              </div>
            </Row>
          )}

          {join && tablesChosen && (
            <>
              <Row label="Match on" group>
                <MatchRow
                  pairs={recipe.keys}
                  left={{ label: labels[0], columns: outputColumns(recipe.inputs[0], options[0]?.columns ?? []) }}
                  right={{ label: labels[1], columns: outputColumns(recipe.inputs[1], options[1]?.columns ?? []) }}
                  onChange={(pairs) => {
                    cancelSuggest();
                    dispatch({ type: "setKeys", pairs });
                  }}
                  suggesting={suggesting}
                  note={matchNote}
                />
              </Row>
              <Row label="Keep">
                <div className="space-y-2">
                  <KeepControl value={recipe.keep} onChange={(keep) => dispatch({ type: "setKeep", keep })} left={labels[0]} />
                  <NormalizeSwitch checked={recipe.normalize} onChange={(normalize) => dispatch({ type: "setNormalize", normalize })} />
                </div>
              </Row>
              <Row label="Summarize">
                <SummarizeSection
                  labels={labels}
                  options={options}
                  inputs={recipe.inputs}
                  hint={hint}
                  summarizing={summarizing}
                  onSummarizing={setSummarizing}
                  onChange={summarize}
                />
              </Row>
            </>
          )}

          <div className="space-y-3">
            {tablesChosen && (
              <MatchStats
                match={showStats && join ? (data?.match ?? null) : null}
                warnings={showStats ? (data?.warnings ?? []) : []}
                estimatedRows={showStats ? (data?.estimated_rows ?? 0) : 0}
                left={labels[0]}
                right={labels[1]}
              />
            )}
            <PreviewTable preview={data} loading={preview.loading} paused={paused} errors={paused ? undefined : preview.errors} />
          </div>

          <div>
            <label htmlFor={nameId} className={fieldLabelClass}>
              Name
            </label>
            <input
              id={nameId}
              className={fieldClass}
              value={recipe.name}
              maxLength={MAX_NAME}
              placeholder="orders + targets"
              onChange={(e) => {
                setNameTouched(true);
                if (save.error) save.reset(); // a "name taken" error is about the old name
                dispatch({ type: "setName", name: e.target.value });
              }}
            />
          </div>
          <ColumnChange change={change} />
          {saveErrors.length > 0 && (
            <ul role="alert" className="space-y-1 text-[13px] leading-[18px] text-red">
              {saveErrors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Sheet>
  );
}

/** A labelled row: the label in a narrow column on wide sheets, above the content on narrow ones. */
function Row({ label, group = false, children }: { label: string; group?: boolean; children: ReactNode }) {
  const id = useId();
  return (
    <div
      role={group ? "group" : undefined}
      aria-labelledby={group ? id : undefined}
      className="grid min-w-0 gap-1 sm:grid-cols-[104px_minmax(0,1fr)] sm:gap-3"
    >
      <span id={id} className="pt-1 text-[13px] leading-[18px] text-secondary">
        {label}
      </span>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

const ORDINAL = ["First table", "Second table"];

function TablePickers({
  kind,
  refs,
  options,
  chosen,
  onPick,
  onAdd,
  onRemove,
}: {
  kind: Recipe["kind"];
  refs: Ref[];
  options: TableOption[];
  chosen: (TableOption | undefined)[];
  onPick: (i: number, ref: Ref) => void;
  onAdd: () => void;
  onRemove: (i: number) => void;
}) {
  const groups = [...new Set(options.map((o) => o.group))];
  const cards = refs.map((ref, i) => (
    <TableCard
      key={i}
      label={ORDINAL[i] ?? `Table ${i + 1}`}
      ref_={ref}
      option={chosen[i]}
      groups={groups}
      options={options}
      onPick={(r) => onPick(i, r)}
      onRemove={kind === "stack" && refs.length > 2 ? () => onRemove(i) : undefined}
    />
  ));
  if (kind === "join") {
    return (
      <div className="grid items-center gap-2 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
        {cards[0]}
        <span aria-hidden="true" className="justify-self-center text-[17px] text-tertiary sm:px-1">
          ⇄
        </span>
        {cards[1]}
      </div>
    );
  }
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {cards}
      {refs.length < MAX_INPUTS && (
        <button
          type="button"
          onClick={onAdd}
          className={`flex min-h-[76px] items-center justify-center gap-1.5 rounded-card border border-dashed border-separator text-[13px] font-medium text-accent hover:bg-fill ${focusRing}`}
        >
          <Plus size={14} strokeWidth={2} /> Add table
        </button>
      )}
    </div>
  );
}

function TableCard({
  label,
  ref_,
  option,
  groups,
  options,
  onPick,
  onRemove,
}: {
  label: string;
  ref_: Ref;
  option: TableOption | undefined;
  groups: string[];
  options: TableOption[];
  onPick: (ref: Ref) => void;
  onRemove?: () => void;
}) {
  const chosen = refChosen(ref_);
  const key = chosen ? refKey(ref_) : "";
  return (
    <div className="relative min-w-0 rounded-card bg-surface px-3.5 py-3 shadow-card transition-shadow duration-150 has-[select:focus-visible]:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]">
      <div className="flex h-[18px] items-center gap-2">
        {option ? <SourceChip label={option.chip} tone={option.tone} /> : <span className="text-[12px] leading-4 text-tertiary">{label}</span>}
        {option?.rows != null && <span className="text-[12px] leading-4 text-secondary tabular-nums">{option.rows.toLocaleString()} rows</span>}
      </div>
      <div className="mt-1.5 flex min-w-0 items-center gap-1">
        <span className={`min-w-0 flex-1 truncate text-[15px] leading-5 font-semibold ${chosen ? "text-label" : "text-tertiary"}`}>
          {option?.label ?? (chosen ? ("dataset" in ref_ ? "Missing dataset" : ref_.table) : "Choose a table")}
        </span>
        <ChevronsUpDown aria-hidden="true" size={14} strokeWidth={1.75} className="shrink-0 text-tertiary" />
      </div>
      {/* The native picker covers the card: a real Mac pop-up menu, keyboard and screen-reader friendly. */}
      <select
        aria-label={label}
        value={key}
        onChange={(e) => {
          const o = options.find((x) => x.key === e.target.value);
          if (o) onPick(o.ref);
        }}
        className="absolute inset-0 w-full cursor-pointer appearance-none rounded-card opacity-0"
      >
        <option value="" disabled>
          Choose a table…
        </option>
        {chosen && !option && <option value={key}>{"dataset" in ref_ ? "Missing dataset" : ref_.table}</option>}
        {groups.map((g) => (
          <optgroup key={g} label={g}>
            {options
              .filter((o) => o.group === g)
              .map((o) => (
                <option key={o.key} value={o.key}>
                  {o.rows != null ? `${o.label} (${o.rows.toLocaleString()} rows)` : o.label}
                </option>
              ))}
          </optgroup>
        ))}
      </select>
      {onRemove && (
        <button
          type="button"
          aria-label={`Remove ${option?.label ?? label}`}
          onClick={onRemove}
          className={`absolute top-2 right-2 z-10 inline-flex size-6 items-center justify-center rounded-full bg-fill text-secondary hover:text-label ${focusRing}`}
        >
          <X size={12} strokeWidth={2} />
        </button>
      )}
    </div>
  );
}

function NormalizeSwitch({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  const id = useId();
  return (
    <div className="flex items-center gap-2.5">
      <Switch.Root
        id={id}
        checked={checked}
        onCheckedChange={onChange}
        className="relative inline-flex h-[18px] w-[30px] shrink-0 items-center rounded-full bg-[color-mix(in_srgb,var(--label)_16%,transparent)] transition-colors duration-150 outline-none focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)] data-[state=checked]:bg-green-fill"
      >
        <Switch.Thumb className="block size-[14px] translate-x-[2px] rounded-full bg-white shadow-[0_1px_2px_rgba(0,0,0,0.25)] transition-transform duration-150 data-[state=checked]:translate-x-[14px]" />
      </Switch.Root>
      <label htmlFor={id} className="text-[13px] leading-[18px] text-label">
        Ignore case and spaces
      </label>
    </div>
  );
}

function SummarizeSection({
  labels,
  options,
  inputs,
  hint,
  summarizing,
  onSummarizing,
  onChange,
}: {
  labels: string[];
  options: (TableOption | undefined)[];
  inputs: Recipe["inputs"];
  hint: SummarizeHint | null;
  summarizing: number | null;
  onSummarizing: (i: number | null) => void;
  onChange: (i: number, s: Summarize | null) => void;
}) {
  const hintSide = hint ? (hint.side === "left" ? 0 : 1) : -1;
  const shown = [0, 1].filter((i) => inputs[i].summarize || hintSide === i || summarizing === i);
  if (shown.length === 0) {
    return (
      <div className="flex min-w-0 items-baseline gap-3 pt-0.5">
        <p className="min-w-0 flex-1 text-[13px] leading-[18px] text-secondary">Each table is used row by row.</p>
        <Menu align="end" items={[0, 1].map((i) => ({ label: `Summarize ${labels[i]} first`, onSelect: () => onSummarizing(i) }))}>
          <button type="button" className={linkButton}>
            Summarize first…
          </button>
        </Menu>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {shown.map((i) => (
        <SummarizeRow
          key={i}
          table={labels[i]}
          columns={options[i]?.columns ?? []}
          summarize={inputs[i].summarize}
          hint={hintSide === i ? hint : null}
          startEditing={summarizing === i && !inputs[i].summarize}
          onEditingChange={(open) => !open && summarizing === i && onSummarizing(null)}
          onChange={(s) => onChange(i, s)}
        />
      ))}
    </div>
  );
}
