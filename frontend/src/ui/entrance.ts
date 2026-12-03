import { useEffect, useRef, useState } from "react";
import { useReducedMotionSafe } from "./motion";

const DURATION_MS = 900;
const easeOut = (t: number) => 1 - Math.pow(1 - t, 3);

/** Keys that have already played their entrance this session: coming back to a view shows the number at
 *  rest instead of counting it up again. */
const played = new Set<string>();

/** Whether `key` has already had its entrance this session (for drawings that play once, like the lines). */
export function hasPlayed(key: string): boolean {
  return played.has(key);
}

/** Marks `key` as played, so its entrance does not run again this session. */
export function markPlayed(key: string): void {
  played.add(key);
}

/** A number that counts up from zero the first time `key` is shown, and glides from its old value to the
 *  new one whenever `target` changes after that. Gives `target` itself under reduced motion. */
export function useCountUp(target: number, key: string): number {
  const { reduced } = useReducedMotionSafe();
  const still = reduced || !Number.isFinite(target);
  const [shown, setShown] = useState(() => (hasPlayed(key) ? target : 0));
  const from = useRef(shown);

  useEffect(() => {
    markPlayed(key);
    if (still) {
      from.current = target;
      return;
    }
    const start = from.current;
    if (start === target) return;
    let frame = 0;
    const t0 = performance.now();
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / DURATION_MS);
      const v = start + (target - start) * easeOut(k);
      from.current = v;
      setShown(v);
      if (k < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target, key, still]);

  return still ? target : shown;
}

/** "+6.9%", "$12.8M", "1,204 rows": the text around the first number, the number, and how it was written. */
export function parseFigure(text: string) {
  const m = /^(.*?)(\d[\d,]*(?:\.\d+)?)(.*)$/s.exec(text);
  if (!m) return null;
  const raw = m[2];
  return {
    prefix: m[1],
    value: Number(raw.replace(/,/g, "")),
    decimals: raw.split(".")[1]?.length ?? 0,
    grouped: raw.includes(","),
    suffix: m[3],
  };
}
