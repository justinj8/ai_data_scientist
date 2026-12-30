import type { Finding } from "../../api/types";

export type Strength = { level: "strong" | "moderate" | "weak" | "caution"; label: string; reason: string };

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const pct = (v: number) => `${Math.round(v * 100)}%`;
const pFmt = (p: number) => (p < 0.001 ? "below 0.001" : p.toFixed(3));

/** How far to trust a finding, in plain words, from the statistics the briefing already computed. Null for
 *  findings that rest on a plain count or comparison rather than a test. */
export function evidenceStrength(f: Finding): Strength | null {
  const m = f.metrics;
  switch (f.kind) {
    case "group_difference": {
      const p = num(m.p_value);
      const share = num(m.variance_explained);
      if (p === null) return null;
      const explains = share !== null ? ` The groups account for ${pct(share)} of the spread.` : "";
      if (p < 0.001 && (share ?? 0) >= 0.05)
        return { level: "strong", label: "Strong evidence", reason: `A gap this size would almost never appear by chance (p ${pFmt(p)}).${explains}` };
      if (p < 0.01) return { level: "moderate", label: "Fair evidence", reason: `Unlikely to be chance (p ${pFmt(p)}), but the effect is small.${explains}` };
      return { level: "weak", label: "Weak evidence", reason: `Could still be chance (p ${pFmt(p)}). Check with more data.${explains}` };
    }
    case "drivers": {
      const auc = num(m.auc);
      const base = num(m.baseline_auc);
      if (auc === null || base === null) return null;
      const lift = auc - base;
      const reason = `The model ranks cases correctly ${pct(auc)} of the time, against ${pct(base)} for a simple guess.`;
      if (lift >= 0.1) return { level: "strong", label: "Strong evidence", reason };
      if (lift >= 0.05) return { level: "moderate", label: "Fair evidence", reason };
      return { level: "weak", label: "Weak evidence", reason: `${reason} The factors explain only a little.` };
    }
    case "ab_test": {
      if (m.srm_detected === true)
        return {
          level: "caution",
          label: "Check the split",
          reason: "The groups' sizes don't match the planned split, so something in the assignment may bias the result.",
        };
      const lo = num(m.ci_low_pts);
      const hi = num(m.ci_high_pts);
      const p = num(m.p_value);
      if (lo === null || hi === null) return null;
      const range = `The true lift is likely between ${lo.toFixed(1)} and ${hi.toFixed(1)} points.`;
      if (lo > 0 === hi > 0 && lo !== 0 && hi !== 0)
        return p !== null && p < 0.01
          ? { level: "strong", label: "Strong evidence", reason: range }
          : { level: "moderate", label: "Fair evidence", reason: range };
      return { level: "weak", label: "Not conclusive", reason: `${range} That range includes no change at all.` };
    }
    case "trend":
      return { level: "weak", label: "One comparison", reason: "Compares the latest full period with the one before. One period can be noise." };
    default:
      return null;
  }
}

/** Card styling per level: four tones that read in both light and dark. */
export const STRENGTH_TONE: Record<Strength["level"], string> = {
  strong: "bg-green/12 text-green",
  moderate: "bg-accent/12 text-accent",
  weak: "bg-fill text-secondary",
  caution: "bg-orange/12 text-orange",
};
