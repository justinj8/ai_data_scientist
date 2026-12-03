import { AlertTriangle, Check } from "lucide-react";
import type { MatchStats as Stats } from "../../api/types";
import { explosionWarning } from "./describe";

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export interface MatchStatsProps {
  match: Stats | null;
  warnings: string[];
  estimatedRows: number;
  left: string;
  right: string;
  /** Off where the warnings show elsewhere (the map popover keeps them by Save, never scrolled away). */
  showWarnings?: boolean;
}

/** Honest match numbers ("✓ 46 of 48 targets match") with a thin meter, then the warnings in orange. */
export function MatchStats({ match, warnings, estimatedRows, left, right, showWarnings = true }: MatchStatsProps) {
  const ratio = match && match.right_total > 0 ? match.right_matched / match.right_total : 0;
  const good = ratio >= 0.5;

  const matchText = !match
    ? ""
    : match.right_matched === 0
      ? `None of the ${match.right_total.toLocaleString()} ${right} match`
      : `${match.right_matched.toLocaleString()} of ${match.right_total.toLocaleString()} ${right} match`;

  // The status region stays mounted (empty while there are no numbers) so screen readers hear each new result.
  return (
    <div className="min-w-0 space-y-1.5">
      <div role="status" aria-live="polite" aria-atomic="true">
        {match && (
          <div className="flex items-start gap-2 text-[13px] leading-[18px]">
            {good ? (
              <Check aria-hidden="true" size={14} strokeWidth={2.25} className="mt-0.5 shrink-0 text-green" />
            ) : (
              <AlertTriangle aria-hidden="true" size={14} strokeWidth={2} className="mt-0.5 shrink-0 text-orange" />
            )}
            {/* One sentence that wraps as text in a narrow popover, rather than squeezing each phrase into a column. */}
            <p className="min-w-0">
              <span className="font-medium text-label">{matchText}</span>{" "}
              <span className="text-secondary">
                {`${match.left_matched.toLocaleString()} of ${match.left_total.toLocaleString()} ${left} rows have a match`}
              </span>
            </p>
          </div>
        )}
      </div>
      {match && (
        <div
          role="meter"
          aria-label={`${capital(right)} matched`}
          aria-valuemin={0}
          aria-valuemax={match.right_total}
          aria-valuenow={match.right_matched}
          className="h-1 overflow-hidden rounded-full bg-fill"
        >
          <div
            className={`h-full rounded-full transition-[width] duration-200 ease-out ${good ? "bg-green-fill" : "bg-orange"}`}
            style={{ width: `${Math.round(ratio * 100)}%` }}
          />
        </div>
      )}
      {showWarnings && <MatchWarnings warnings={warnings} estimatedRows={estimatedRows} />}
    </div>
  );
}

/** The preview's warnings in orange: the explosion guard first (an alert), then the rest. */
export function MatchWarnings({ warnings, estimatedRows }: { warnings: string[]; estimatedRows: number }) {
  const guard = explosionWarning(estimatedRows, warnings);
  const rest = warnings.filter((w) => w !== guard);
  if (!guard && rest.length === 0) return null;
  return (
    <div className="min-w-0 space-y-1">
      {guard && (
        <p role="alert" className="flex gap-1.5 text-[12px] leading-4 font-medium text-orange">
          <AlertTriangle aria-hidden="true" size={12} strokeWidth={2} className="mt-0.5 shrink-0" />
          <span>{guard}</span>
        </p>
      )}
      {rest.length > 0 && (
        <ul className="space-y-1">
          {rest.map((w) => (
            <li key={w} className="flex gap-1.5 text-[12px] leading-4 text-orange">
              <AlertTriangle aria-hidden="true" size={12} strokeWidth={2} className="mt-0.5 shrink-0" />
              <span>{w}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
