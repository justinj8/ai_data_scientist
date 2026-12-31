import { motion } from "motion/react";
import { useEffect, useId, useState, type PointerEvent } from "react";
import { hasPlayed, markPlayed } from "../../ui/entrance";
import { useWidth } from "../../ui/useWidth";
import { useReducedMotionSafe } from "../../ui/motion";
import type { MiniSeries } from "./miniSeries";

const PAD = 4;
const LABEL_H = 15;
const DRAW = { duration: 0.9, ease: [0.22, 1, 0.36, 1] } as const;

/** A finding's own small chart. It draws itself in once per session; pointing at it scrubs through the
 *  points and reports "label · value" through `onReadout` (null when the pointer leaves). */
export function MiniChart({
  series,
  height = 56,
  playKey,
  onReadout,
}: {
  series: MiniSeries;
  height?: number;
  playKey: string;
  onReadout?: (text: string | null) => void;
}) {
  const { ref, width } = useWidth();
  const { reduced } = useReducedMotionSafe();
  const [hover, setHover] = useState<number | null>(null);
  // Decided once: the entrance plays the first time this chart appears, never on a later visit.
  const [animate] = useState(() => !reduced && !hasPlayed(playKey));
  useEffect(() => markPlayed(playKey), [playKey]);

  const { points, shape } = series;
  const n = points.length;
  const active = hover ?? series.focus;

  const pick = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i =
      shape === "hbars"
        ? Math.floor(((e.clientY - r.top) / r.height) * Math.min(n, 5))
        : shape === "bars"
          ? Math.floor(((e.clientX - r.left) / r.width) * n)
          : Math.round(((e.clientX - r.left - PAD) / (r.width - 2 * PAD)) * (n - 1));
    const at = Math.max(0, Math.min((shape === "hbars" ? Math.min(n, 5) : n) - 1, i));
    setHover(at);
    onReadout?.(`${points[at].label} · ${series.format(points[at].value)}`);
  };
  const leave = () => {
    setHover(null);
    onReadout?.(null);
  };

  return (
    // A span, not a div: the chart sits inside the card's button.
    <span ref={ref} className="block w-full" style={{ height }}>
      {width > 0 && (
        <svg
          width={width}
          height={height}
          className="block cursor-crosshair overflow-visible touch-none"
          onPointerMove={pick}
          onPointerDown={pick}
          onPointerLeave={leave}
          aria-hidden="true"
        >
          {shape === "line" ? (
            <Line series={series} width={width} height={height} active={active} hovering={hover !== null} animate={animate} />
          ) : (
            <Bars series={series} width={width} height={height} active={active} animate={animate} />
          )}
        </svg>
      )}
    </span>
  );
}

function Line({
  series,
  width,
  height,
  active,
  hovering,
  animate,
}: {
  series: MiniSeries;
  width: number;
  height: number;
  active: number;
  hovering: boolean;
  animate: boolean;
}) {
  const gid = useId();
  const { points, marks } = series;
  const values = points.map((p) => p.value);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (i: number) => PAD + (i / Math.max(1, points.length - 1)) * (width - 2 * PAD);
  const y = (v: number) => PAD + (1 - (v - lo) / span) * (height - 2 * PAD);
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join("");
  const area = `${line}L${x(points.length - 1).toFixed(1)},${height}L${x(0).toFixed(1)},${height}Z`;
  const ax = x(active);
  const ay = y(points[active].value);

  return (
    <>
      <defs>
        <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.3} />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
        </linearGradient>
      </defs>
      <motion.path
        d={area}
        fill={`url(#${gid})`}
        initial={animate ? { opacity: 0 } : false}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.6, delay: animate ? 0.35 : 0 }}
      />
      <motion.path
        d={line}
        fill="none"
        stroke="var(--accent)"
        strokeWidth={1.8}
        strokeLinejoin="round"
        strokeLinecap="round"
        initial={animate ? { pathLength: 0 } : false}
        animate={{ pathLength: 1 }}
        transition={DRAW}
      />
      {marks.map((i) => (
        <circle key={i} cx={x(i)} cy={y(points[i].value)} r={2.6} fill="var(--orange)" />
      ))}
      {hovering && <line x1={ax} x2={ax} y1={0} y2={height} stroke="var(--separator)" strokeWidth={1} />}
      <motion.g initial={animate ? { opacity: 0 } : false} animate={{ opacity: 1 }} transition={{ delay: animate ? 0.8 : 0 }}>
        <circle cx={ax} cy={ay} r={hovering ? 4 : 3.2} fill="var(--accent)" stroke="var(--raised)" strokeWidth={1.5} />
      </motion.g>
    </>
  );
}

function Bars({
  series,
  width,
  height,
  active,
  animate,
}: {
  series: MiniSeries;
  width: number;
  height: number;
  active: number;
  animate: boolean;
}) {
  const horizontal = series.shape === "hbars";
  const points = horizontal ? series.points.slice(0, 5) : series.points;
  const n = points.length;
  const hi = Math.max(...points.map((p) => Math.abs(p.value))) || 1;
  const slot = (horizontal ? height : width) / n;
  // A few wide bars get their names underneath; a crowded row relies on the readout instead.
  const labelled = !horizontal && n <= 6 && slot >= 36;
  // About 5.6 px a character at 10.5 px, so "Apparel" fits whole under a bar and only longer names shorten.
  const chars = Math.max(3, Math.floor(slot / 5.6));
  const plotH = labelled ? height - LABEL_H : height;
  const thick = Math.max(3, Math.min(horizontal ? 7 : 26, slot * 0.62));

  return (
    <>
      {points.map((p, i) => {
        const len = Math.max(2, (Math.abs(p.value) / hi) * ((horizontal ? width : plotH) - PAD));
        const on = i === active;
        const rect = horizontal
          ? { x: 0, y: i * slot + (slot - thick) / 2, width: len, height: thick }
          : { x: i * slot + (slot - thick) / 2, y: plotH - len, width: thick, height: len };
        const name = p.label.length > chars ? `${p.label.slice(0, chars - 1)}…` : p.label;
        return (
          <g key={p.label}>
          {labelled && (
            <text
              x={i * slot + slot / 2}
              y={height - 2}
              textAnchor="middle"
              fontSize={10.5}
              fill={on ? "var(--label)" : "var(--tertiary)"}
              className="select-none"
            >
              {name}
            </text>
          )}
          <motion.rect
            {...rect}
            rx={Math.min(3, thick / 2)}
            fill="var(--accent)"
            style={{ transformBox: "fill-box", transformOrigin: horizontal ? "left center" : "center bottom" }}
            initial={animate ? (horizontal ? { scaleX: 0 } : { scaleY: 0 }) : false}
            animate={{ scaleX: 1, scaleY: 1, opacity: on ? 1 : 0.32 }}
            transition={{
              scaleX: { ...DRAW, delay: animate ? i * 0.05 : 0 },
              scaleY: { ...DRAW, delay: animate ? i * 0.05 : 0 },
              opacity: { duration: 0.15 },
            }}
          />
          </g>
        );
      })}
    </>
  );
}
