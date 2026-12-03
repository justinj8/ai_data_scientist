import { useMutation, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useReducer, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { api, ApiError } from "../../api/client";
import type { KeyPair, Ref, Summarize, SummarizeHint } from "../../api/types";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Menu } from "../../ui/Menu";
import { COMBINED_SOURCE, outputColumns, useCatalog } from "../combine/catalog";
import type { CombinePrefill } from "../combine/CombineSheet";
import { ESCAPE_LOCAL, focusRing, linkButton, miniField } from "../combine/controls";
import { columnChange, explosionWarning } from "../combine/describe";
import { FilterChips } from "../combine/FilterChips";
import { KeepControl } from "../combine/KeepControl";
import { MatchRow } from "../combine/MatchRow";
import { ColumnChange } from "../combine/ColumnChange";
import { MatchStats, MatchWarnings } from "../combine/MatchStats";
import { defaultName, emptyDraft, isPreviewable, recipeReducer, type RecipeDraft } from "../combine/recipe";
import { SummarizeRow } from "../combine/SummarizeRow";
import { usePreview } from "../combine/usePreview";
import type { Point } from "./layout";
import { PreviewStrip } from "./PreviewStrip";

/** What the popover starts from: a column dropped on a column, a card dropped on a card, or a saved dataset. */
export type LinkDraft =
  | { mode: "join"; left: Ref; right: Ref; pair: KeyPair }
  | { mode: "stack"; refs: Ref[] }
  | { mode: "edit"; datasetId: string };

export interface LinkPopoverProps {
  wid: string;
  draft: LinkDraft;
  /** Where it opens, in the map viewport's coordinates. */
  anchor: Point;
  viewport: { width: number; height: number };
  onClose: () => void;
  /** Continue in the guided sheet. */
  onOpenSheet: (prefill: CombinePrefill) => void;
  /** The oldest database snapshot these inputs read, for the preview strip. */
  snapshotFor: (refs: Ref[]) => string | null;
}

// Wide enough for the Keep segments ("Only matches", "All orders", "Everything") to read in full.
export const POPOVER_W = 360;
const STRIP_SPACE = 200; // the preview strip and its margins
const MARGIN = 12;
const complete = (k: KeyPair) => !!k.left && !!k.right;
const blank = (ref: Ref) => ({ ref, filter: [], summarize: null });

function initDraft(d: LinkDraft): RecipeDraft {
  const base = emptyDraft();
  if (d.mode === "join") return { recipe: { ...base.recipe, inputs: [blank(d.left), blank(d.right)], keys: [{ ...d.pair }] }, dirty: false };
  if (d.mode === "stack") return { recipe: { ...base.recipe, kind: "stack", inputs: d.refs.map(blank), keys: [] }, dirty: false };
  return base;
}

/**
 * The map's one popover: match keys, Keep, summarize first, "Only rows where…", match stats and Save combined,
 * with the combined rows live in a strip along the bottom of the map. Not modal: the map stays usable around it.
 */
export function LinkPopover({ wid, draft: start, anchor, viewport, onClose, onOpenSheet, snapshotFor }: LinkPopoverProps) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const editingId = start.mode === "edit" ? start.datasetId : undefined;
  const [draft, dispatch] = useReducer(recipeReducer, start, initDraft);
  const recipe = draft.recipe;
  const catalog = useCatalog(wid, editingId, recipe.inputs.map((i) => i.ref));
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const nameId = useId();

  // Editing: load the saved recipe once the dataset list arrives.
  const editing = editingId ? catalog.datasets?.find((d) => d.id === editingId) : undefined;
  const [loaded, setLoaded] = useState(!editingId);
  useEffect(() => {
    if (editing && !loaded) {
      dispatch({ type: "load", dataset: editing });
      setLoaded(true);
    }
  }, [editing, loaded]);
  const missing = !!editingId && !!catalog.datasets && !editing;

  const options = recipe.inputs.map((inp) => catalog.find(inp.ref));
  const labels = recipe.inputs.map((inp, i) => options[i]?.label ?? ("dataset" in inp.ref ? "" : inp.ref.table));
  const join = recipe.kind === "join";

  // The name follows the tables until the person types one.
  const [nameTouched, setNameTouched] = useState(!!editingId);
  const taken = (catalog.datasets ?? []).filter((d) => d.id !== editingId).map((d) => d.name);
  const autoName = defaultName(recipe, labels, taken);
  useEffect(() => {
    if (loaded && !nameTouched && autoName && autoName !== recipe.name) dispatch({ type: "setName", name: autoName });
  }, [loaded, nameTouched, autoName, recipe.name]);

  // Ask the server how the dropped pair lines up (a date bucket, a summary first, more keys), even on same-named
  // columns: the dropped pair stays the first key.
  const [suggesting, setSuggesting] = useState(start.mode === "join");
  const [hint, setHint] = useState<SummarizeHint | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const seq = useRef(0);
  useEffect(() => {
    if (start.mode !== "join") return;
    let live = true;
    const n = ++seq.current;
    const current = () => live && n === seq.current;
    api
      .suggestKeys(wid, start.left, start.right)
      .then((out) => {
        if (!current()) return;
        const fit = out.suggestions.find((s) => s.left === start.pair.left && s.right === start.pair.right);
        if (fit) dispatch({ type: "applySuggestion", suggestion: fit, hint: out.summarize, suggestions: out.suggestions });
        setHint(out.summarize);
      })
      .catch((e: Error) => {
        if (current()) setNote(`Couldn't suggest a match: ${e.message}`);
      })
      .finally(() => {
        if (current()) setSuggesting(false);
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, for the drop that opened the popover
  }, []);
  const stopSuggesting = () => {
    seq.current++;
    setSuggesting(false);
  };

  // A summary changes the side's columns: key pairs on columns that are gone are cleared, so the match asks again.
  const summarize = (i: number, s: Summarize | null) => {
    dispatch({ type: "setSummarize", i, summarize: s });
    const cols = new Set(outputColumns({ ...recipe.inputs[i], summarize: s }, options[i]?.columns ?? []).map((c) => c.name));
    const side = i === 0 ? "left" : "right";
    const keys = recipe.keys.map((k) => (k[side] && !cols.has(k[side]) ? { ...k, [side]: "" } : k));
    if (JSON.stringify(keys) !== JSON.stringify(recipe.keys)) dispatch({ type: "setKeys", pairs: keys });
  };
  const [summarizing, setSummarizing] = useState<number | null>(null);

  const preview = usePreview(wid, recipe, { enabled: loaded && !suggesting, id: editingId });
  const data = preview.data;
  const guard = data ? explosionWarning(data.estimated_rows, data.warnings) : null;
  const halfPair = join && recipe.keys.some((k) => !complete(k));
  const keysOk = !join || (recipe.keys.length > 0 && !halfPair);
  const paused = !loaded
    ? "Loading…"
    : suggesting
      ? "Finding a match…"
      : !keysOk
        ? halfPair
          ? "Finish the match to see the combined rows"
          : "Add a match to see the combined rows"
        : !recipe.name.trim()
          ? "Name it to see the combined rows"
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
      toast(`Combined ${ds.name}`, {
        action: { label: "Open", onClick: () => store.dispatch(wid, { type: "inspect", target: { source: COMBINED_SOURCE, table: ds.slug } }) },
      });
      onClose();
    },
  });
  const change = editingId ? columnChange(showStats ? data : undefined, save.error) : columnChange(undefined, null);
  const breaking = change.breaks.length > 0;
  const refused = !!save.error && save.error instanceof ApiError && !!save.error.breaks?.length;
  const saveErrors =
    save.error && !refused ? (save.error instanceof ApiError && save.error.errors?.length ? save.error.errors : [save.error.message]) : [];
  const canSave = loaded && isPreviewable(recipe) && !paused && !preview.loading && !preview.errors?.length && !guard && !save.isPending;

  // Focus moves into the popover when it opens and back to where it was when it closes.
  useLayoutEffect(() => {
    const before = document.activeElement;
    ref.current?.focus();
    return () => {
      if (before instanceof HTMLElement && before !== document.body && before.isConnected) before.focus();
    };
  }, []);
  // Escape closes it, unless an inline editor (a chip, a summary) is taking that Escape for itself.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || save.isPending) return;
      const t = e.target;
      if (!(t instanceof Node) || !ref.current?.contains(t)) return;
      if (t instanceof Element && t.closest(ESCAPE_LOCAL)) return;
      onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose, save.isPending]);

  const title =
    start.mode === "edit"
      ? `Edit ${editing?.name ?? "combined data"}`
      : start.mode === "stack"
        ? "Stack these tables"
        : `Combine ${labels[0]} and ${labels[1]}`;

  const left = Math.min(Math.max(MARGIN, anchor.x + 16), Math.max(MARGIN, viewport.width - POPOVER_W - MARGIN));
  const top = Math.min(Math.max(MARGIN, anchor.y - 40), Math.max(MARGIN, viewport.height - STRIP_SPACE - 320));
  const maxHeight = Math.max(240, viewport.height - top - STRIP_SPACE);

  const hintSide = hint ? (hint.side === "left" ? 0 : 1) : -1;
  const summaries = join ? [0, 1].filter((i) => recipe.inputs[i].summarize || hintSide === i || summarizing === i) : [];

  return (
    <>
      <div
        ref={ref}
        role="dialog"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="absolute z-40 flex flex-col overflow-hidden rounded-card text-[12.5px] leading-[17px] text-label outline-none"
        style={{
          left,
          top,
          width: POPOVER_W,
          maxHeight,
          background: "color-mix(in srgb, var(--raised) 95%, transparent)",
          WebkitBackdropFilter: "blur(20px)",
          backdropFilter: "blur(20px)",
          boxShadow: "0 0 0 .5px rgba(0,0,0,.1), 0 14px 40px -10px rgba(0,0,0,.25)",
          animation: "ui-pop-in 140ms ease-out",
        }}
      >
        <div className="flex items-start gap-2 px-3.5 pt-3 pb-1">
          <h2 id={titleId} className="min-w-0 flex-1 truncate text-[13px] leading-[18px] font-semibold">
            {title}
          </h2>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className={`-mt-0.5 -mr-1.5 inline-flex size-6 shrink-0 items-center justify-center rounded-full text-tertiary hover:bg-fill hover:text-label ${focusRing}`}
          >
            <X size={13} strokeWidth={2} />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3.5 pt-1 pb-3">
          {missing ? (
            <p role="alert" className="text-secondary">
              This combined dataset no longer exists.
            </p>
          ) : (
            <>
              {catalog.error && (
                <p role="alert" className="text-red">
                  Couldn't load the tables: {catalog.error.message}
                </p>
              )}
              {join && (
                <Field label="Match on" group>
                  <MatchRow
                    pairs={recipe.keys}
                    left={{ label: labels[0], columns: outputColumns(recipe.inputs[0], options[0]?.columns ?? []) }}
                    right={{ label: labels[1], columns: outputColumns(recipe.inputs[1], options[1]?.columns ?? []) }}
                    onChange={(pairs) => {
                      stopSuggesting();
                      dispatch({ type: "setKeys", pairs });
                    }}
                    suggesting={suggesting}
                    note={note}
                  />
                </Field>
              )}
              {join && (
                <Field label="Keep">
                  <KeepControl value={recipe.keep} onChange={(keep) => dispatch({ type: "setKeep", keep })} left={labels[0]} />
                </Field>
              )}
              {join && (
                <Field label="Summarize first">
                  {summaries.length === 0 ? (
                    <div className="flex items-baseline gap-3">
                      <p className="min-w-0 flex-1 text-secondary">Row by row.</p>
                      <Menu align="end" items={[0, 1].map((i) => ({ label: `Summarize ${labels[i]} first`, onSelect: () => setSummarizing(i) }))}>
                        <button type="button" className={linkButton}>
                          Summarize…
                        </button>
                      </Menu>
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      {summaries.map((i) => (
                        <SummarizeRow
                          key={i}
                          table={labels[i]}
                          columns={options[i]?.columns ?? []}
                          summarize={recipe.inputs[i].summarize}
                          hint={hintSide === i ? hint : null}
                          startEditing={summarizing === i && !recipe.inputs[i].summarize}
                          onEditingChange={(open) => !open && summarizing === i && setSummarizing(null)}
                          onChange={(s) => summarize(i, s)}
                        />
                      ))}
                    </div>
                  )}
                </Field>
              )}
              <Field label="Only rows where…">
                <div className="space-y-2">
                  {recipe.inputs.map((inp, i) => (
                    <div key={i} className="min-w-0">
                      <p className="mb-1 truncate text-[11.5px] leading-4 text-tertiary">{labels[i]}</p>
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
              </Field>
              <MatchStats
                match={showStats && join ? (data?.match ?? null) : null}
                warnings={showStats ? (data?.warnings ?? []) : []}
                estimatedRows={showStats ? (data?.estimated_rows ?? 0) : 0}
                left={labels[0]}
                right={labels[1]}
                showWarnings={false}
              />
              <div>
                <label htmlFor={nameId} className="mb-1 block text-[11.5px] leading-4 text-secondary">
                  Name
                </label>
                <input
                  id={nameId}
                  className={`${miniField} w-full`}
                  value={recipe.name}
                  maxLength={80}
                  placeholder="orders + targets"
                  onChange={(e) => {
                    setNameTouched(true);
                    if (save.error) save.reset(); // a "name taken" error is about the old name
                    dispatch({ type: "setName", name: e.target.value });
                  }}
                />
              </div>
              {saveErrors.length > 0 && (
                <ul role="alert" className="space-y-1 text-red">
                  {saveErrors.map((e) => (
                    <li key={e}>{e}</li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>

        {/* The footer never scrolls away: a fan-out or explosion warning stays in view next to Save. */}
        <div data-footer className="space-y-2 px-3.5 pt-2 pb-3 shadow-[inset_0_.5px_0_var(--separator)]">
          {showStats && (data?.warnings.length || guard) ? (
            <div className="max-h-[104px] overflow-y-auto">
              <MatchWarnings warnings={data?.warnings ?? []} estimatedRows={data?.estimated_rows ?? 0} />
            </div>
          ) : null}
          <ColumnChange change={change} />
          <div className="flex items-center gap-2">
            <button
              type="button"
              className={`mr-auto ${linkButton}`}
              onClick={() => {
                onOpenSheet(editingId ? { datasetId: editingId, ...(loaded ? { recipe } : {}) } : recipe);
                onClose();
              }}
            >
              Open in sheet
            </button>
            <button
              type="button"
              disabled={!canSave}
              onClick={() => save.mutate(breaking)}
              className={`inline-flex h-7 items-center rounded-full bg-accent px-3.5 text-[12.5px] font-medium text-white transition-[filter] duration-150 hover:brightness-110 disabled:pointer-events-none disabled:opacity-40 ${focusRing}`}
            >
              {save.isPending ? "Saving…" : breaking ? "Save anyway" : "Save combined"}
            </button>
          </div>
        </div>
      </div>

      <PreviewStrip
        name={recipe.name}
        preview={data}
        loading={preview.loading}
        paused={paused}
        errors={preview.errors}
        snapshot={snapshotFor(recipe.inputs.map((i) => i.ref))}
      />
    </>
  );
}

function Field({ label, group = false, children }: { label: string; group?: boolean; children: ReactNode }) {
  const id = useId();
  return (
    <div role={group ? "group" : undefined} aria-labelledby={group ? id : undefined} className="min-w-0">
      <p id={id} className="mb-1 text-[11.5px] leading-4 text-secondary">
        {label}
      </p>
      {children}
    </div>
  );
}
