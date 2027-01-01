import type { Step } from "./reducer";

export const SCOPE = "scope";
export const REPORT = "report";

/** step_id -> citation label, numbered within each branch as the server numbers them: S1, H2.1, R1. */
export function stepLabels(steps: Step[]): Map<string, string> {
  const counts = new Map<string, number>();
  const out = new Map<string, string>();
  for (const st of steps) {
    const hid = st.hypothesis_id ?? SCOPE;
    const n = (counts.get(hid) ?? 0) + 1;
    counts.set(hid, n);
    out.set(st.step_id, hid === SCOPE ? `S${n}` : hid === REPORT ? `R${n}` : `${hid}.${n}`);
  }
  return out;
}

/** Which branch a citation label belongs to. */
export function branchOf(label: string): string {
  if (label.startsWith("S")) return SCOPE;
  if (label.startsWith("R")) return REPORT;
  return label.split(".")[0];
}
