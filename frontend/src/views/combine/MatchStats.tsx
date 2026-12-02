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
}

/** Honest match numbers ("✓ 46 of 48 targets match") with a thin meter, then the warnings in orange. */
export function MatchStats({ match, warnings, estimatedRows, left, right }: MatchStatsProps) {
  const guard = explosionWarning(estimatedRows, warnings);
  const rest = warnings.filter((w) => w !== guard);
  const ratio = match && match.right_total > 0 ? match.right_matched / match.right_total : 0;
  const good = ratio >= 0.5;

  return (
    <div className="min-w-0 space-y-1.5">
      {match && (
        <div>
          <div className="flex items-center gap-2 text-[13px] leading-[18px]">
            {good ? (
              <Check aria-hidden="true" size={14} strokeWidth={2.25} className="shrink-0 text-green" />
            ) : (
              <AlertTriangle aria-hidden="true" size={14} strokeWidth={2} className="shrink-0 text-orange" />
            )}
            <span className="font-medium text-label">
              {match.right_matched === 0 ? `None of the ${match.right_total.toLocaleString()} ${right} match` : `${match.right_matched.toLocaleString()} of ${match.right_total.toLocaleString()} ${right} match`}
            </span>
            <span className="truncate text-secondary">
              {`${match.left_matched.toLocaleString()} of ${match.left_total.toLocaleString()} ${left} rows have a match`}
            </span>
          </div>
          <div
            role="meter"
            aria-label={`${capital(right)} matched`}
            aria-valuemin={0}
            aria-valuemax={match.right_total}
            aria-valuenow={match.right_matched}
            className="mt-1.5 h-1 overflow-hidden rounded-full bg-fill"
          >
            <div
              className={`h-full rounded-full transition-[width] duration-200 ease-out ${good ? "bg-green-fill" : "bg-orange"}`}
              style={{ width: `${Math.round(ratio * 100)}%` }}
            />
          </div>
        </div>
      )}
      {(guard || rest.length > 0) && (
        <ul className="space-y-1">
          {[guard, ...rest].filter(Boolean).map((w) => (
            <li key={w} className="flex gap-1.5 text-[12px] leading-4 text-orange">
              <AlertTriangle aria-hidden="true" size={12} strokeWidth={2} className="mt-0.5 shrink-0" />
              <span className={w === guard ? "font-medium" : ""}>{w}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
