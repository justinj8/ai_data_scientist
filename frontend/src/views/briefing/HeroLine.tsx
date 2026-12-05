import { motion } from "motion/react";
import { useEffect, useId, useState } from "react";
import { hasPlayed, markPlayed } from "../../ui/entrance";
import { useReducedMotionSafe } from "../../ui/motion";
import { useWidth } from "../../ui/useWidth";
import type { MiniSeries } from "./miniSeries";

const HEIGHT = 64;
/** Room at the right for the end dot, so it is never clipped. */
const PAD = 6;

/** The headline's own trend, drawn as a wide, quiet band under the text (never across it): the past fades in
 *  from the left and the line ends on today's value. Its entrance plays the first time this briefing is shown. */
export function HeroLine({ series, playKey }: { series: MiniSeries; playKey: string }) {
  const { ref, width } = useWidth();
  const { reduced } = useReducedMotionSafe();
  const [animate] = useState(() => !reduced && !hasPlayed(playKey));
  useEffect(() => markPlayed(playKey), [playKey]);
  const gid = useId();

  const values = series.points.map((p) => p.value);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (i: number) => (i / Math.max(1, values.length - 1)) * (width - PAD * 2) + PAD;
  const y = (v: number) => 8 + (1 - (v - lo) / span) * (HEIGHT - 16);
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const area = `${line}L${x(values.length - 1).toFixed(1)},${HEIGHT}L${x(0).toFixed(1)},${HEIGHT}Z`;
  const last = values.length - 1;

  return (
    <span
      ref={ref}
      aria-hidden="true"
      // In the flow under the subtitle; the ask bar below overlaps its fading foot. The left end fades in, so
      // the line reads as a backdrop rather than a chart with edges.
      className="pointer-events-none relative mt-4 -mb-3 block w-[min(720px,100%)] [mask-image:linear-gradient(to_right,transparent,black_30%)]"
      style={{ height: HEIGHT }}
    >
      {width > 0 && (
        <svg width={width} height={HEIGHT} className="block overflow-visible">
          <defs>
            <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.16} />
              <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
            </linearGradient>
          </defs>
          <motion.path
            d={area}
            fill={`url(#${gid})`}
            initial={animate ? { opacity: 0 } : false}
            animate={{ opacity: 1 }}
            transition={{ duration: 1, delay: animate ? 0.6 : 0 }}
          />
          <motion.path
            d={line}
            fill="none"
            stroke="var(--accent)"
            strokeOpacity={0.55}
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            initial={animate ? { pathLength: 0 } : false}
            animate={{ pathLength: 1 }}
            transition={{ duration: 1.6, ease: [0.22, 1, 0.36, 1] }}
          />
          <motion.circle
            cx={x(last)}
            cy={y(values[last])}
            r={4}
            fill="var(--accent)"
            initial={animate ? { scale: 0, opacity: 0 } : false}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ delay: animate ? 1.45 : 0, type: "spring", stiffness: 500, damping: 18 }}
          />
        </svg>
      )}
    </span>
  );
}
