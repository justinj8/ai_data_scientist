import { AlertTriangle, ChevronRight } from "lucide-react";
import { motion } from "motion/react";
import { Suspense, useEffect, useId, useState } from "react";
import { CodeBlock } from "../../components/CodeBlock";
import { Shimmer } from "../../ui/Shimmer";
import { Spinner } from "../../ui/Spinner";
import { fadeSlide, useReducedMotionSafe } from "../../ui/motion";
import { TOOL_LABELS } from "./labels";
import type { Step } from "./reducer";
import { preloadable } from "../../ui/preloadable";

// Outputs can hold Plotly charts; load the renderer only when a step is opened.
const BlockView = preloadable(() => import("../../components/BlockView").then((m) => ({ default: m.BlockView })));

/** One step in "How I got this": a row that opens to its SQL or Python and its output. */
export function StepCard({
  step,
  index,
  label,
  initiallyOpen = false,
  anchorId,
}: {
  step: Step;
  index: number;
  /** Shown in place of the index: an Investigate citation label such as "H2.3". */
  label?: string;
  initiallyOpen?: boolean;
  /** The row's element id, so a citation can scroll to it. */
  anchorId?: string;
}) {
  useEffect(() => BlockView.preload(), []); // so opening a step shows its tables at once
  const [open, setOpen] = useState(initiallyOpen);
  const id = useId();
  const { transition } = useReducedMotionSafe();
  const running = !step.output;
  const failed = step.output?.is_error ?? false;
  const tool = TOOL_LABELS[step.tool] ?? step.tool;
  const title = step.purpose || tool;
  const blocks = step.output?.blocks ?? [];
  const hasDetail = Boolean(step.code) || blocks.length > 0;
  const seconds = step.output && step.output.duration_s > 0 ? `${step.output.duration_s.toFixed(1)}s` : null;

  return (
    <li id={anchorId} className="scroll-mt-24">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        disabled={!hasDetail}
        aria-expanded={hasDetail ? open : undefined}
        aria-controls={hasDetail ? id : undefined}
        className="flex w-full items-center gap-3 rounded-[10px] px-2.5 py-2 text-left transition-colors duration-150 hover:bg-fill disabled:cursor-default disabled:hover:bg-transparent"
      >
        <span
          className={`flex shrink-0 justify-end text-[12px] leading-4 text-tertiary tabular-nums ${label ? "w-8" : "w-4"}`}
        >
          {failed ? <AlertTriangle size={13} strokeWidth={1.75} className="text-orange" aria-label="Failed" /> : (label ?? index)}
        </span>
        <span className="min-w-0 flex-1 truncate text-[14px] leading-[19px] text-label">{title}</span>
        {step.purpose && <span className="hidden shrink-0 text-[12px] leading-4 text-tertiary sm:inline">{tool}</span>}
        {running ? (
          <Spinner size={12} label="Running" />
        ) : (
          seconds && <span className="shrink-0 text-[12px] leading-4 text-tertiary tabular-nums">{seconds}</span>
        )}
        {hasDetail && (
          <ChevronRight
            size={13}
            strokeWidth={1.75}
            aria-hidden="true"
            className={`shrink-0 text-tertiary transition-transform duration-150 ${open ? "rotate-90" : ""}`}
          />
        )}
      </button>
      {open && hasDetail && (
        <motion.div
          id={id}
          variants={fadeSlide}
          initial="hidden"
          animate="visible"
          transition={transition}
          className="space-y-3 pt-1 pr-2.5 pb-3 pl-[38px]"
        >
          {step.code && <CodeBlock code={step.code} language={step.language ?? "python"} />}
          {blocks.length > 0 && (
            <Suspense fallback={<Shimmer className="h-24 w-full rounded-control" />}>
              {blocks.map((b, i) => (
                <BlockView key={i} block={b} compact />
              ))}
            </Suspense>
          )}
        </motion.div>
      )}
    </li>
  );
}
