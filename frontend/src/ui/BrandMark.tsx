import { useId, useRef, type PointerEvent } from "react";

/**
 * Apollo's mark: a sun low behind a mountain ridge that is also a line of measurements. The sun rises when the
 * pointer is over the mark (or over a `.group` that holds it), and in dark mode it is a crescent moon over the
 * night range, like the scenery behind the app. Colours and motion live in index.css under `.apollo-logo`, so the
 * mark costs no React renders while it moves. Matches public/favicon.svg.
 */
export function BrandMark({ size = 20, awake = false }: { size?: number; awake?: boolean }) {
  const id = useId().replace(/:/g, "");
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 32 32"
      className="apollo-logo shrink-0"
      data-awake={awake || undefined}
    >
      <defs>
        <linearGradient id={`${id}-sky`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" style={{ stopColor: "var(--apollo-sky-top)" }} />
          <stop offset="1" style={{ stopColor: "var(--apollo-sky-bottom)" }} />
        </linearGradient>
        <mask id={`${id}-crescent`} maskUnits="userSpaceOnUse" x="0" y="-8" width="40" height="40">
          <circle cx="21" cy="9.5" r="4.4" fill="#fff" />
          <circle className="apollo-shade" cx="22.9" cy="8.3" r="3.7" />
        </mask>
        <clipPath id={`${id}-tile`}>
          <rect width="32" height="32" rx="8" />
        </clipPath>
      </defs>
      <g clipPath={`url(#${id}-tile)`}>
        <rect width="32" height="32" fill={`url(#${id}-sky)`} />
        <g className="apollo-sun">
          <circle className="apollo-pulse" cx="21" cy="9.5" r="4.4" />
          <g className="apollo-rays">
            {Array.from({ length: 8 }, (_, i) => (
              <line key={i} x1="21" y1="2.6" x2="21" y2="1.2" transform={`rotate(${i * 45} 21 9.5)`} />
            ))}
          </g>
          <circle className="apollo-disc" cx="21" cy="9.5" r="4.4" mask={`url(#${id}-crescent)`} />
        </g>
        <path className="apollo-land" d="M-1 26.8 2 24 8 18.5 12.5 21.5 18 15 23 19.5 30 14 33 12.6V33H-1Z" />
        <path className="apollo-ridge" d="M2 24 8 18.5 12.5 21.5 18 15 23 19.5 30 14" />
      </g>
    </svg>
  );
}

/**
 * The quiet signature at the foot of the sidebar: the mark and the name. Moving across it steers the sun over the
 * sky; a click sends a ring out from the sun. Decorative only, so it is hidden from assistive tech.
 */
export function ApolloSignature() {
  const ref = useRef<HTMLDivElement>(null);

  const steer = (e: PointerEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el) return;
    const box = el.getBoundingClientRect();
    const t = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    // The sun travels from the left of the sky (x 9) to the right (x 25) and is highest midway, like a day.
    el.style.setProperty("--sun-dx", `${(-12 + 16 * t).toFixed(2)}px`);
    el.style.setProperty("--sun-dy", `${(-2.2 * (1 - (2 * t - 1) ** 2)).toFixed(2)}px`);
  };

  const settle = () => {
    ref.current?.style.removeProperty("--sun-dx");
    ref.current?.style.removeProperty("--sun-dy");
  };

  const pulse = () => {
    const el = ref.current;
    if (!el) return;
    el.removeAttribute("data-pulse");
    void el.getBoundingClientRect(); // restart the animation on every click
    el.setAttribute("data-pulse", "");
  };

  return (
    <div
      ref={ref}
      aria-hidden="true"
      data-testid="apollo-signature"
      className="apollo-signature group mt-auto flex cursor-default items-center gap-2 rounded-[8px] px-2 pt-3 pb-0.5 select-none"
      onPointerMove={steer}
      onPointerLeave={settle}
      onClick={pulse}
    >
      <BrandMark size={18} />
      <span className="font-[family-name:var(--font-display)] text-[13px] font-semibold tracking-[0.01em] text-tertiary transition-colors duration-300 group-hover:text-secondary">
        Apollo
      </span>
    </div>
  );
}
