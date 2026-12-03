import { motion } from "motion/react";
import { useEffect, useState } from "react";
import { hasPlayed, markPlayed } from "../../ui/entrance";
import { useReducedMotionSafe } from "../../ui/motion";

/** A tiny trend line under a KPI: the last periods, gaps skipped, the last point dotted. */
export function Sparkline({
  values,
  width = 120,
  height = 28,
  playKey,
}: {
  values: (number | null)[];
  width?: number;
  height?: number;
  /** Draws the line in the first time this key appears this session. */
  playKey?: string;
}) {
  const { reduced } = useReducedMotionSafe();
  const [animate] = useState(() => !reduced && playKey !== undefined && !hasPlayed(playKey));
  useEffect(() => {
    if (playKey) markPlayed(playKey);
  }, [playKey]);
  const pts = values.map((v, i) => [i, v] as const).filter((p): p is readonly [number, number] => p[1] != null);
  if (pts.length < 2) return null;
  const draw = { duration: 0.9, ease: [0.22, 1, 0.36, 1] } as const;
  const ys = pts.map((p) => p[1]);
  const lo = Math.min(...ys);
  const hi = Math.max(...ys);
  const span = hi - lo || 1;
  const last = values.length - 1 || 1;
  const pad = 2;
  const xy = pts.map(([i, v]) => [pad + (i / last) * (width - 2 * pad), pad + (1 - (v - lo) / span) * (height - 2 * pad)] as const);
  const line = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const area = `${line}L${xy[xy.length - 1][0].toFixed(1)},${height}L${xy[0][0].toFixed(1)},${height}Z`;
  const [ex, ey] = xy[xy.length - 1];
  return (
    <svg aria-hidden="true" width="100%" height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" className="block overflow-visible">
      <motion.path d={area} fill="var(--accent)" initial={animate ? { opacity: 0 } : false} animate={{ opacity: 0.1 }} transition={{ duration: 0.5, delay: animate ? 0.4 : 0 }} />
      <motion.path
        d={line}
        fill="none"
        stroke="var(--accent)"
        strokeWidth={1.6}
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
        initial={animate ? { pathLength: 0 } : false}
        animate={{ pathLength: 1 }}
        transition={draw}
      />
      <motion.circle cx={ex} cy={ey} r={2.4} fill="var(--accent)" initial={animate ? { opacity: 0 } : false} animate={{ opacity: 1 }} transition={{ delay: animate ? 0.8 : 0 }} />
    </svg>
  );
}
