import { ArrowUp, Microscope, Square } from "lucide-react";
import type { AskMode } from "../../api/types";
import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";

const MAX_HEIGHT = 160;

const ROUND_BUTTON =
  "flex size-8 shrink-0 rounded-full items-center justify-center bg-accent text-white transition-[filter,opacity] duration-150 hover:brightness-110 active:brightness-95 disabled:opacity-30 disabled:hover:brightness-100";

/**
 * The floating composer. Enter sends, Shift+Enter adds a line, and Stop replaces send while a question
 * runs (Escape stops it too). ArrowUp in an empty composer brings back the last question asked. It focuses
 * when the view opens, takes a draft handed over in the store's `prefill`, and keeps its unsent text in the
 * store's `draft`, so the text is still there after switching views. Mount it with `key={wid}`.
 *
 * The Investigate switch sends the next question as an investigation (hypotheses tested one by one, then a
 * ranked, cited report). It turns itself off after sending: an investigation takes minutes and many model turns.
 */
export function Composer({
  wid,
  running,
  ready = true,
  placeholder,
  onSend,
  onStop,
  needsKey = false,
  onAddModel,
}: {
  wid: string;
  running: boolean;
  /** False while the model for sending is still loading; a queued question waits for it. */
  ready?: boolean;
  placeholder: string;
  onSend: (question: string, mode?: AskMode) => void;
  onStop: () => void;
  /** The public demo, before the visitor has added their own key: Ask can't run yet. */
  needsKey?: boolean;
  onAddModel?: () => void;
}) {
  const store = useWorkspaceStoreApi();
  const prefill = useWorkspaceStore((s) => s.workspaces[wid]?.prefill ?? null);
  const [draft, setDraft] = useState(() => store.getWorkspace(wid).draft);
  const input = useRef<HTMLTextAreaElement>(null);
  const id = useId();
  const [investigate, setInvestigate] = useState(false);

  useEffect(() => {
    input.current?.focus();
  }, []);

  // A follow-up from the Briefing (or the palette) arrives as a prefill: take it into the draft (adjusted
  // during render), then focus with the caret at the end and clear it from the store.
  const [seenPrefill, setSeenPrefill] = useState<string | null>(null);
  if (prefill !== seenPrefill) {
    setSeenPrefill(prefill);
    if (prefill !== null) setDraft(prefill);
  }
  useEffect(() => {
    if (prefill === null) return;
    const el = input.current;
    if (el) {
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    }
    store.dispatch(wid, { type: "prefill", text: null });
  }, [prefill, store, wid]);

  // A question queued by the palette: send it through the same path as typing, then leave the caret here.
  // While another question runs it waits in the draft instead of being dropped.
  const queued = useWorkspaceStore((s) => s.workspaces[wid]?.queuedAsk ?? null);
  useEffect(() => {
    if (queued === null || !ready) return;
    store.dispatch(wid, { type: "queue-ask", text: null });
    const text = queued.trim();
    if (text && !running) onSend(text);
    else if (text) setDraft(text);
    input.current?.focus();
    // `running` and `onSend` are read at the moment the question arrives, not subscribed to.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queued, ready]);

  // Keep the unsent text in the store: the composer unmounts when the view changes.
  useEffect(() => {
    store.dispatch(wid, { type: "draft", text: draft });
  }, [draft, store, wid]);

  // Grow with the text up to a few lines, then scroll.
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, [draft]);

  const send = () => {
    const text = draft.trim();
    if (!text || running) return;
    if (investigate) onSend(text, "investigate");
    else onSend(text);
    setDraft("");
    setInvestigate(false);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    } else if (e.key === "Escape" && running) {
      e.preventDefault();
      onStop();
    } else if (e.key === "ArrowUp" && draft === "" && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
      // Read at the moment of the key press: the composer doesn't re-render on every streamed turn.
      const last = store.getWorkspace(wid).thread.turns.at(-1)?.question;
      if (last) {
        e.preventDefault();
        setDraft(last);
      }
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    send();
  };

  return (
    <form
      onSubmit={onSubmit}
      className="glass sticky bottom-[22px] z-10 mx-auto mt-6 mb-[22px] flex w-[min(640px,90%)] items-end gap-3 rounded-[20px] py-3 pr-3 pl-[18px] has-[textarea:focus-visible]:ring-[3px] has-[textarea:focus-visible]:ring-[color-mix(in_srgb,var(--accent)_30%,transparent)]"
    >
      {needsKey ? (
        <div className="flex min-h-8 flex-1 flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <p className="py-[5px] text-[15px] leading-[22px] text-secondary">Ask runs on your own API key. Add one to start.</p>
          <Button variant="primary" size="sm" onClick={onAddModel}>
            Add a model
          </Button>
        </div>
      ) : (
        <>
          <label htmlFor={id} className="sr-only">
            Question
          </label>
          <textarea
            ref={input}
            id={id}
            rows={1}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={investigate ? "Ask why something changed, e.g. why did revenue fall in March?" : placeholder}
            className="min-h-8 flex-1 resize-none bg-transparent py-[5px] text-[15px] leading-[22px] text-label placeholder:text-tertiary focus:outline-none focus-visible:outline-none"
          />
        </>
      )}
      {!needsKey && (
        <button
          type="button"
          onClick={() => {
            setInvestigate((v) => !v);
            input.current?.focus();
          }}
          aria-pressed={investigate}
          disabled={running}
          title="Investigate: test several explanations in parallel and get a ranked report that cites its evidence"
          className={`flex h-8 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-[13px] leading-[18px] font-medium transition-colors duration-150 disabled:opacity-30 ${
            investigate
              ? "bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] text-accent"
              : "text-secondary hover:bg-fill hover:text-label"
          }`}
        >
          <Microscope size={15} strokeWidth={1.75} aria-hidden="true" />
          <span className="max-[420px]:sr-only">Investigate</span>
        </button>
      )}
      {needsKey ? null : running ? (
        <button type="button" onClick={onStop} aria-label="Stop" className={ROUND_BUTTON}>
          <Square size={11} strokeWidth={1.75} fill="currentColor" aria-hidden="true" />
        </button>
      ) : (
        <button type="submit" aria-label="Send" disabled={!draft.trim()} className={ROUND_BUTTON}>
          <ArrowUp size={18} strokeWidth={1.75} aria-hidden="true" />
        </button>
      )}
    </form>
  );
}
