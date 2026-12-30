import { AnimatePresence, motion, type Variants } from "motion/react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { Finding } from "../../api/types";
import { CountUp } from "../../ui/CountUp";
import { spring, useReducedMotionSafe } from "../../ui/motion";
import { enterDelay } from "./briefingState";
import { evidenceStrength, STRENGTH_TONE } from "./evidence";
import { FindingDetail } from "./FindingDetail";
import { MiniChart } from "./MiniChart";
import { miniSeries } from "./miniSeries";

/** Cards rise a little further than other entrances, so the row reads as arriving after the headline. */
const rise: Variants = {
  hidden: { opacity: 0, y: 10 },
  visible: { opacity: 1, y: 0 },
};

/** Translucent card surface shared by finding cards and their reading placeholders. */
export const CARD_SURFACE = "card-surface";

/** One finding: a label, its figure counting up, its own small chart and a sentence. Pointing at the chart
 *  reads out each point; clicking opens the card in place, full width, with the full chart and actions. */
export function FindingCard({
  wid,
  finding,
  index,
  open,
  onToggle,
  pinned,
  onPinned,
}: {
  wid: string;
  finding: Finding;
  index: number;
  open: boolean;
  onToggle: () => void;
  pinned: boolean;
  onPinned: (id: string) => void;
}) {
  const { reduced, transition } = useReducedMotionSafe();
  const series = useMemo(() => miniSeries(finding), [finding]);
  // The card face shows tested findings only; a plain comparison says so in its detail.
  const strength = useMemo(() => (finding.kind === "trend" ? null : evidenceStrength(finding)), [finding]);
  const [readout, setReadout] = useState<string | null>(null);
  const detailId = useId();
  const titleId = useId();
  const card = useRef<HTMLElement>(null);
  const face = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) card.current?.scrollIntoView({ block: "nearest", behavior: reduced ? "auto" : "smooth" });
  }, [open, reduced]);

  const resting = series ? series.points[series.focus].label : null;

  return (
    <motion.article
      ref={card}
      // Cards slide to their new places when one opens; the opened card itself jumps to full width.
      layout={reduced ? false : "position"}
      variants={rise}
      initial="hidden"
      animate="visible"
      // A stagger so each row of three arrives as one sequence, settling in about half a second.
      transition={reduced ? transition : { ...spring, delay: enterDelay(index) }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          onToggle();
          face.current?.focus();
        }
      }}
      className={`${CARD_SURFACE} min-w-0 rounded-[18px] ${open ? "col-span-full" : ""}`}
    >
      <button
        ref={face}
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={detailId}
        className={`flex w-full flex-col items-start rounded-[18px] px-5 py-[18px] text-left transition-[background-color,transform] duration-150 ${
          open ? "" : "hover:bg-[var(--card-fill-hover)] active:scale-[0.99]"
        }`}
      >
        <span className="flex w-full items-baseline justify-between gap-3 text-[12px] leading-4">
          <span className="flex min-w-0 shrink-0 items-baseline gap-1.5 text-tertiary">
            {finding.label}
            {strength && (
              <span className={`rounded-[5px] px-1.5 text-[10.5px] leading-4 font-semibold ${STRENGTH_TONE[strength.level]}`} title={strength.reason}>
                {strength.label}
              </span>
            )}
          </span>
          {series && !open && (
            <span className={`min-w-0 truncate tabular-nums ${readout ? "text-label" : "text-tertiary"}`}>{readout ?? resting}</span>
          )}
        </span>
        <span className="t-figure mt-1.5 text-[38px] leading-[42px] text-label">
          <CountUp text={finding.value} id={`finding:${finding.id}`} />
        </span>
        {open && (
          <span id={titleId} className="t-heading mt-2 text-[19px] leading-6 text-label">
            {finding.title}
          </span>
        )}
        {series && !open && (
          <span className="mt-3 block w-full">
            <MiniChart series={series} playKey={`mini:${finding.id}`} onReadout={setReadout} />
          </span>
        )}
        <span className={`mt-3 text-[13.5px] leading-[19px] text-secondary ${open ? "max-w-[640px]" : "line-clamp-3"}`}>{finding.text}</span>
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            id={detailId}
            role="region"
            aria-labelledby={titleId}
            className="overflow-hidden"
            initial={reduced ? false : { height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={reduced ? { opacity: 0, transition: { duration: 0 } } : { height: 0, opacity: 0 }}
            transition={reduced ? { duration: 0 } : { duration: 0.32, ease: [0.22, 1, 0.36, 1] }}
          >
            <FindingDetail wid={wid} finding={finding} pinned={pinned} onPinned={onPinned} />
          </motion.div>
        )}
      </AnimatePresence>
    </motion.article>
  );
}
