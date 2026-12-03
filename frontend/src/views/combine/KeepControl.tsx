import { useId } from "react";
import type { Recipe } from "../../api/types";

export interface SegmentedProps<T extends string> {
  /** Names the radio group for assistive technology. */
  label: string;
  value: T;
  /** `shrink` lets a segment with a long label (a table's name) truncate so the others read in full. */
  options: { value: T; label: string; shrink?: boolean }[];
  onChange: (value: T) => void;
}

/** A Mac-style segmented control built on native radios, so arrow keys move between segments. */
export function Segmented<T extends string>({ label, value, options, onChange }: SegmentedProps<T>) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex max-w-full rounded-[9px] bg-fill p-0.5">
      {options.map((o) => (
        <label key={o.value} title={o.shrink ? o.label : undefined} className={`relative ${o.shrink ? "min-w-0" : "shrink-0"}`}>
          <input
            type="radio"
            name={name}
            value={o.value}
            checked={value === o.value}
            onChange={() => onChange(o.value)}
            className="peer absolute inset-0 cursor-pointer opacity-0"
          />
          <span className="block truncate rounded-[7px] px-3 py-1 text-[13px] leading-4 font-medium text-secondary transition-[background-color,color,box-shadow] duration-150 peer-checked:bg-raised peer-checked:text-label peer-checked:shadow-[0_1px_2px_rgba(0,0,0,0.12),0_0_0_0.5px_var(--separator)] peer-focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]">
            {o.label}
          </span>
        </label>
      ))}
    </div>
  );
}

/** Which rows a join keeps: "Only matches", "All <left>", "Everything". */
export function KeepControl({ value, onChange, left }: { value: Recipe["keep"]; onChange: (keep: Recipe["keep"]) => void; left: string }) {
  return (
    <Segmented
      label="Keep"
      value={value}
      onChange={onChange}
      options={[
        { value: "matches", label: "Only matches" },
        { value: "left", label: `All ${left || "rows of the first table"}`, shrink: true },
        { value: "all", label: "Everything" },
      ]}
    />
  );
}
