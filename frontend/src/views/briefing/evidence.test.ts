import { expect, test } from "vitest";
import type { Finding } from "../../api/types";
import { evidenceStrength } from "./evidence";

const f = (kind: Finding["kind"], metrics: Finding["metrics"]) => ({ kind, metrics }) as Finding;

test("group differences are graded by p-value and how much they explain", () => {
  expect(evidenceStrength(f("group_difference", { p_value: 0.0001, variance_explained: 0.12 }))?.level).toBe("strong");
  expect(evidenceStrength(f("group_difference", { p_value: 0.0001, variance_explained: 0.01 }))?.level).toBe("moderate");
  expect(evidenceStrength(f("group_difference", { p_value: 0.03 }))?.level).toBe("weak");
});

test("drivers are graded by how much the model beats a simple guess", () => {
  expect(evidenceStrength(f("drivers", { auc: 0.8, baseline_auc: 0.6 }))?.level).toBe("strong");
  expect(evidenceStrength(f("drivers", { auc: 0.63, baseline_auc: 0.6 }))?.level).toBe("weak");
});

test("A/B tests flag a broken split first, then read the interval", () => {
  expect(evidenceStrength(f("ab_test", { srm_detected: true, ci_low_pts: 1, ci_high_pts: 3 }))?.level).toBe("caution");
  expect(evidenceStrength(f("ab_test", { ci_low_pts: 1, ci_high_pts: 3, p_value: 0.001 }))?.level).toBe("strong");
  expect(evidenceStrength(f("ab_test", { ci_low_pts: -0.5, ci_high_pts: 2, p_value: 0.2 }))?.label).toBe("Not conclusive");
  expect(evidenceStrength(f("anomalies", { count: 2 }))).toBeNull();
});
