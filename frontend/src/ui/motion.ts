import { useReducedMotion, type Transition, type Variants } from "motion/react";

export const spring = { type: "spring", stiffness: 400, damping: 35 } as const;

export const fadeSlide: Variants = {
  hidden: { opacity: 0, y: 4 },
  visible: { opacity: 1, y: 0 },
};

const instant: Transition = { duration: 0 };

/** Spring transition, or an instant one when the user prefers reduced motion. */
export function useReducedMotionSafe(): { reduced: boolean; transition: Transition } {
  const reduced = useReducedMotion() ?? false;
  return { reduced, transition: reduced ? instant : spring };
}
