import { useId, useRef, useState, type RefObject } from "react";
import { focusRing } from "./controls";

/**
 * The inline field that renames a combined dataset, in the sidebar and on a map card. Enter or leaving it saves
 * (a blank name keeps the old one), Escape cancels. Its keys stay its own: Escape never reaches the inspector,
 * the map or an open popover behind it (`data-escape-local`).
 */
export function RenameField({
  ref,
  name,
  onDone,
  className = "",
  hint,
}: {
  ref: RefObject<HTMLInputElement | null>;
  name: string;
  /** The new name, or null when cancelled or left blank. */
  onDone: (name: string | null) => void;
  className?: string;
  /** One line under the field while it is open, e.g. the name queries will use. */
  hint?: (value: string) => string;
}) {
  const [value, setValue] = useState(name);
  const hintId = useId();
  const done = useRef(false);
  const finish = (v: string | null) => {
    if (done.current) return; // Enter or Escape, then the blur as the field goes
    done.current = true;
    onDone(v);
  };
  const field = (
    <input
      ref={ref}
      aria-label="Dataset name"
      aria-describedby={hint ? hintId : undefined}
      data-escape-local
      value={value}
      maxLength={80}
      onChange={(e) => setValue(e.target.value)}
      onPointerDown={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Enter") finish(value.trim() || null);
        if (e.key === "Escape") {
          e.preventDefault();
          finish(null);
        }
      }}
      onBlur={() => finish(value.trim() || null)}
      className={`min-w-0 flex-1 rounded-[6px] bg-surface px-1.5 text-label shadow-[0_0_0_0.5px_var(--separator)] ${focusRing} ${className}`}
    />
  );
  if (!hint) return field;
  return (
    <span className="relative flex min-w-0 flex-1">
      {field}
      <span
        id={hintId}
        className="pointer-events-none absolute top-full left-0 z-10 mt-1 max-w-[260px] truncate rounded-[6px] bg-surface px-1.5 py-0.5 text-[11px] leading-4 font-normal text-secondary shadow-[0_0_0_0.5px_var(--separator),0_2px_6px_rgb(0_0_0/0.08)]"
      >
        {hint(value)}
      </span>
    </span>
  );
}
