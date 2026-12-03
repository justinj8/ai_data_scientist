import { motion } from "motion/react";
import type { Finding } from "../../api/types";
import { fadeSlide, spring, useReducedMotionSafe } from "../../ui/motion";

/** Translucent card surface shared by finding cards and their reading placeholders. */
export const CARD_SURFACE = "card-surface";

/** One finding: a small label, one big number and a sentence. Opens the finding's sheet. */
export function FindingCard({ finding, index, onOpen }: { finding: Finding; index: number; onOpen: () => void }) {
  const { reduced, transition } = useReducedMotionSafe();
  return (
    <motion.button
      type="button"
      onClick={onOpen}
      variants={fadeSlide}
      initial="hidden"
      animate="visible"
      // A short stagger so the three cards arrive as one sequence; the whole thing settles under 300 ms.
      transition={reduced ? transition : { ...spring, delay: Math.min(index, 3) * 0.03 }}
      className={`${CARD_SURFACE} flex min-w-0 rounded-[18px] flex-col items-start px-5 py-[18px] text-left transition-[background-color,transform] duration-150 hover:bg-[var(--card-fill-hover)] active:scale-[0.99]`}
    >
      <span className="text-[12px] leading-4 text-tertiary">{finding.label}</span>
      <span className="t-figure mt-1.5 text-[38px] leading-[42px] text-label">
        {finding.value}
      </span>
      <span className="mt-2 line-clamp-3 text-[13.5px] leading-[19px] text-secondary">{finding.text}</span>
    </motion.button>
  );
}
