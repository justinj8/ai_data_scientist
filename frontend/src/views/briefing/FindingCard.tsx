import { motion } from "motion/react";
import type { Finding } from "../../api/types";
import { fadeSlide, spring, useReducedMotionSafe } from "../../ui/motion";

/** Translucent card surface shared by finding cards and their reading placeholders. */
export const CARD_SURFACE =
  "bg-[color-mix(in_srgb,var(--surface)_78%,transparent)] backdrop-blur-[20px] shadow-[0_0_0_.5px_rgba(0,0,0,.07),0_6px_24px_-10px_rgba(0,0,0,.15)] dark:shadow-[0_0_0_.5px_rgba(255,255,255,.1),0_6px_24px_-10px_rgba(0,0,0,.6)]";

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
      style={{ borderRadius: 18 }}
      className={`${CARD_SURFACE} flex min-w-0 flex-col items-start px-5 py-[18px] text-left transition-[background-color,box-shadow] duration-150 hover:bg-[color-mix(in_srgb,var(--surface)_92%,transparent)] active:scale-[0.99]`}
    >
      <span className="text-[12px] leading-4 text-tertiary">{finding.label}</span>
      <span className="mt-1.5 text-[34px] leading-[38px] font-bold tracking-[-0.03em] text-label tabular-nums">
        {finding.value}
      </span>
      <span className="mt-2 line-clamp-3 text-[13.5px] leading-[19px] text-secondary">{finding.text}</span>
    </motion.button>
  );
}
