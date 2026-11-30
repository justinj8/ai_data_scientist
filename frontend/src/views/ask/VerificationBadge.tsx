import { useEffect, useId, useRef, useState } from "react";
import type { Verification } from "./reducer";

const MARK = "ml-[10px] text-[13px] leading-[18px]";

/**
 * The quiet stamp beside "How I got this": "✓ Verified" when every number was found in the analysis
 * results, or "Checked with notes", which opens the points the check flagged.
 */
export function VerificationBadge({ v, checking }: { v: Verification | null; checking: boolean }) {
  if (!v) return checking ? <span className={`${MARK} text-tertiary`}>Checking the numbers…</span> : null;
  if (v.status === "verified") {
    return (
      <span
        className={`${MARK} font-medium text-green`}
        title="Every number in this answer was found in the analysis results."
      >
        ✓ Verified
      </span>
    );
  }
  return <NotesPopover v={v} />;
}

function NotesPopover({ v }: { v: Verification }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const problems = [...v.ungrounded.map((n) => `${n} doesn't appear in any result.`), ...v.issues];

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <span ref={root} className={`${MARK} relative inline-flex`}>
      <button
        ref={button}
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={id}
        aria-haspopup="dialog"
        className="font-medium text-orange hover:underline"
      >
        Checked with notes
      </button>
      {open && (
        <div
          id={id}
          role="dialog"
          aria-label="Verification notes"
          className="material hairline shadow-float absolute bottom-full left-0 z-20 mb-2 w-[min(320px,80vw)] rounded-card p-3.5 text-left text-[13px] leading-[18px] text-secondary"
          style={{ animation: "ui-pop-in 120ms ease-out" }}
        >
          <p className="font-medium text-label">
            {problems.length > 0 ? "A check flagged these points. Treat them with care." : "Notes from the check"}
          </p>
          {problems.length > 0 && (
            <ul className="mt-1.5 list-disc space-y-1 pl-4">
              {problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
          {v.notes.map((n) => (
            <p key={n} className="mt-1.5 text-tertiary">
              {n}
            </p>
          ))}
        </div>
      )}
    </span>
  );
}
