import { BarChart3, Check, Code2, Database, FlaskConical, LineChart, ScanSearch, Sparkles, X, type LucideIcon } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState, type ReactNode } from "react";
import { useReducedMotionSafe } from "../../ui/motion";
import { Spinner } from "../../ui/Spinner";
import { formatDuration } from "./headline";
import { TOOL_LABELS } from "./labels";
import type { Step, Turn } from "./reducer";

const TOOL_ICONS: Record<string, LucideIcon> = {
  run_sql: Database,
  run_python: Code2,
  create_chart: BarChart3,
  profile_dataset: ScanSearch,
  statistical_test: FlaskConical,
  train_model: Sparkles,
  forecast: LineChart,
  detect_anomalies: ScanSearch,
  segment: Sparkles,
};

/** Seconds since `since`, ticking ten times a second while mounted. */
function useElapsed(since: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 100);
    return () => clearInterval(id);
  }, []);
  return Math.max(0, (now - since) / 1000);
}

/** While a question runs: each step as it starts, with a spinner until it finishes and then its time, and
 *  a last line for what the model is doing between steps. */
export function LiveSteps({ turn }: { turn: Turn }) {
  const { reduced } = useReducedMotionSafe();
  const elapsed = useElapsed(turn.startedAt);
  const running = turn.steps.some((s) => !s.output);
  const enter = reduced ? false : { opacity: 0, y: 6 };

  return (
    <div>
      <ol aria-label="Progress" className="relative space-y-2">
        {/* The thread the steps hang on. */}
        <span aria-hidden="true" className="absolute top-2 bottom-2 left-[9px] w-px bg-separator" />
        <AnimatePresence initial={false}>
          {turn.steps.map((st) => (
            <motion.li key={st.step_id} initial={enter} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
              <StepRow step={st} />
            </motion.li>
          ))}
          {!running && (
            <motion.li key="next" initial={enter} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.2 }}>
              <span className="relative flex items-center gap-2.5 text-[14px] leading-[19px] text-secondary">
                <Marker>
                  <Spinner size={12} label="Working" />
                </Marker>
                <span>{turn.steps.length ? "Deciding the next step…" : "Reading the question…"}</span>
              </span>
            </motion.li>
          )}
        </AnimatePresence>
      </ol>
      <p className="mt-2 pl-[30px] text-[12px] leading-4 text-tertiary tabular-nums" aria-hidden="true">
        {formatDuration(elapsed)}
      </p>
    </div>
  );
}

function Marker({ tone = "idle", children }: { tone?: "idle" | "ok" | "bad"; children: ReactNode }) {
  const ring = tone === "ok" ? "bg-green text-white" : tone === "bad" ? "bg-red text-white" : "bg-bg text-secondary";
  return <span className={`relative z-10 flex size-[19px] shrink-0 items-center justify-center rounded-full ${ring}`}>{children}</span>;
}

function StepRow({ step }: { step: Step }) {
  const Icon = TOOL_ICONS[step.tool] ?? Code2;
  const done = step.output !== undefined;
  const failed = step.output?.is_error ?? false;
  return (
    <span className="relative flex items-center gap-2.5 text-[14px] leading-[19px]">
      <Marker tone={done ? (failed ? "bad" : "ok") : "idle"}>
        {done ? failed ? <X size={11} strokeWidth={3} aria-label="Failed" /> : <Check size={11} strokeWidth={3} aria-label="Done" /> : <Spinner size={12} label="Running" />}
      </Marker>
      <Icon size={15} strokeWidth={1.75} aria-hidden="true" className="shrink-0 text-tertiary" />
      <span className={`min-w-0 truncate ${done ? "text-secondary" : "text-label"}`}>
        {step.purpose ?? TOOL_LABELS[step.tool] ?? step.tool}
      </span>
      <span className="ml-auto shrink-0 pl-3 text-[12px] text-tertiary tabular-nums">
        {done ? formatDuration(step.output!.duration_s) : (TOOL_LABELS[step.tool] ?? "")}
      </span>
    </span>
  );
}
