import { ChevronRight } from "lucide-react";
import { motion } from "motion/react";
import { useId, useState, type ReactNode } from "react";
import { Markdown } from "../../components/Markdown";
import { fadeSlide, useReducedMotionSafe } from "../../ui/motion";
import { formatDuration } from "./headline";
import { PILL_RADIUS } from "./pill";
import type { Turn } from "./reducer";
import { StepCard } from "./StepCard";

function howLabel(turn: Turn): string {
  const n = turn.steps.length;
  const parts = ["How I got this"];
  if (n > 0) parts.push(`${n} ${n === 1 ? "step" : "steps"}`);
  if (turn.durationS !== null) parts.push(formatDuration(turn.durationS));
  return parts.join(" · ");
}

/**
 * The "How I got this · N steps · 4.2s" pill, with `trailing` (the verification mark) beside it. It opens
 * to the plan, the notes and the steps in the order they happened.
 */
export function HowIGotThis({ turn, trailing }: { turn: Turn; trailing?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const { transition } = useReducedMotionSafe();
  const hasTrail = turn.steps.length > 0 || turn.plan !== null || turn.notes.length > 0;
  if (!hasTrail && !trailing) return null;

  return (
    <div className="mt-3">
      <div className="flex flex-wrap items-center gap-y-2">
        {hasTrail && (
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={id}
            style={PILL_RADIUS}
            className="inline-flex items-center gap-1.5 bg-fill px-3 py-[5px] text-[13px] leading-[18px] text-secondary tabular-nums transition-colors duration-150 hover:text-label"
          >
            <ChevronRight
              size={13}
              strokeWidth={1.75}
              aria-hidden="true"
              className={`-ml-0.5 transition-transform duration-150 ${open ? "rotate-90" : ""}`}
            />
            {howLabel(turn)}
          </button>
        )}
        {trailing}
      </div>
      {open && hasTrail && (
        <motion.div
          id={id}
          variants={fadeSlide}
          initial="hidden"
          animate="visible"
          transition={transition}
          className="hairline mt-2.5 rounded-card bg-surface p-1.5"
        >
          {turn.plan && (
            <div className="px-2.5 pt-1 text-[14px] leading-[19px] text-secondary">
              <Markdown text={turn.plan.replace(/^plan:\s*/i, "")} />
            </div>
          )}
          <ol>{trail(turn)}</ol>
        </motion.div>
      )}
    </div>
  );
}

function Note({ text }: { text: string }) {
  return (
    <li className="px-2.5 py-1 pl-[38px] text-[13px] leading-[18px] text-secondary">
      <Markdown text={text} />
    </li>
  );
}

/** Notes and steps interleaved: each step remembers how many notes came before it. */
function trail(turn: Turn): ReactNode[] {
  const out: ReactNode[] = [];
  let shown = 0;
  turn.steps.forEach((step, i) => {
    for (; shown < step.notesBefore; shown++) out.push(<Note key={`n${shown}`} text={turn.notes[shown]} />);
    out.push(<StepCard key={step.step_id} step={step} index={i + 1} />);
  });
  for (; shown < turn.notes.length; shown++) out.push(<Note key={`n${shown}`} text={turn.notes[shown]} />);
  return out;
}
