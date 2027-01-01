import { Check, ChevronRight, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useState, type ReactNode } from "react";
import type { Hypothesis, Verdict } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import { fadeSlide, useReducedMotionSafe } from "../../ui/motion";
import { Spinner } from "../../ui/Spinner";
import { formatDuration } from "./headline";
import { useElapsed } from "../../hooks/useElapsed";
import { Marker, StepRow } from "./LiveSteps";
import { branchOf, REPORT, SCOPE, stepLabels } from "./citations";
import type { Step, Turn } from "./reducer";
import { StepCard } from "./StepCard";

const VERDICT: Record<Verdict, { text: string; className: string }> = {
  supported: { text: "Supported", className: "text-green bg-[color-mix(in_srgb,var(--green)_13%,transparent)]" },
  partly: { text: "Partly", className: "text-accent bg-[color-mix(in_srgb,var(--accent)_12%,transparent)]" },
  rejected: { text: "Ruled out", className: "text-secondary bg-fill" },
  inconclusive: { text: "Unclear", className: "text-orange bg-[color-mix(in_srgb,var(--orange)_12%,transparent)]" },
};

export function VerdictChip({ h }: { h: Hypothesis }) {
  if (h.status === "failed") {
    return <Chip className="text-red bg-[color-mix(in_srgb,var(--red)_10%,transparent)]">Not tested</Chip>;
  }
  if (!h.verdict) return null;
  const v = VERDICT[h.verdict];
  return (
    <Chip className={v.className} title={h.confidence ? `${h.confidence} confidence` : undefined}>
      {v.text}
      {h.confidence && h.verdict !== "rejected" && h.verdict !== "inconclusive" && (
        <span className="font-normal opacity-75"> · {h.confidence}</span>
      )}
    </Chip>
  );
}

function Chip({ className, title, children }: { className: string; title?: string; children: ReactNode }) {
  return (
    <span
      title={title}
      className={`inline-flex shrink-0 items-center rounded-full px-2 py-[1px] text-[12px] leading-[17px] font-semibold whitespace-nowrap ${className}`}
    >
      {children}
    </span>
  );
}

/** Investigate, while it runs: the scoping steps, then each hypothesis with its progress, then the report. */
export function InvestigationLive({ turn }: { turn: Turn }) {
  const { reduced } = useReducedMotionSafe();
  const elapsed = useElapsed(turn.startedAt);
  const inv = turn.investigation;
  const enter = reduced ? false : { opacity: 0, y: 6 };
  const scope = turn.steps.filter((s) => (s.hypothesis_id ?? SCOPE) === SCOPE);
  const report = turn.steps.filter((s) => s.hypothesis_id === REPORT);
  const settled = inv !== null && inv.hypotheses.every((h) => h.status === "done" || h.status === "failed");

  return (
    <div>
      <p className="mb-2.5 text-[12px] leading-4 font-semibold tracking-[0.04em] text-tertiary uppercase">Investigation</p>
      {inv === null ? (
        <ol aria-label="Scoping" className="relative space-y-2">
          <span aria-hidden="true" className="absolute top-2 bottom-2 left-[9px] w-px bg-separator" />
          <AnimatePresence initial={false}>
            {scope.map((st) => (
              <motion.li key={st.step_id} initial={enter} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
                <StepRow step={st} />
              </motion.li>
            ))}
            {!scope.some((s) => !s.output) && (
              <motion.li key="next" initial={enter} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2 }}>
                <Working text={scope.length ? "Writing hypotheses to test…" : "Pinning down what changed…"} />
              </motion.li>
            )}
          </AnimatePresence>
        </ol>
      ) : (
        <>
          {inv.finding && <p className="mb-3 text-[14px] leading-[20px] text-secondary">{inv.finding}</p>}
          <ol aria-label="Hypotheses" className="space-y-1.5">
            {inv.hypotheses.map((h) => (
              <motion.li key={h.id} initial={enter} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
                <LiveHypothesis h={h} steps={turn.steps.filter((s) => s.hypothesis_id === h.id)} />
              </motion.li>
            ))}
          </ol>
          {settled && (
            <ol className="relative mt-3 space-y-2">
              {report.map((st) => (
                <li key={st.step_id}>
                  <StepRow step={st} />
                </li>
              ))}
              {!report.some((s) => !s.output) && (
                <li>
                  <Working text="Ranking the causes and writing the report…" />
                </li>
              )}
            </ol>
          )}
        </>
      )}
      <p className="mt-2 pl-[30px] text-[12px] leading-4 text-tertiary tabular-nums" aria-hidden="true">
        {formatDuration(elapsed)}
      </p>
    </div>
  );
}

function Working({ text }: { text: string }) {
  return (
    <span className="relative flex items-center gap-2.5 text-[14px] leading-[19px] text-secondary">
      <Marker>
        <Spinner size={12} label="Working" />
      </Marker>
      <span>{text}</span>
    </span>
  );
}

function LiveHypothesis({ h, steps }: { h: Hypothesis; steps: Step[] }) {
  const current = steps.at(-1);
  const done = h.status === "done" || h.status === "failed";
  const tone = h.status === "failed" ? "bad" : done ? "ok" : "idle";
  return (
    <div className="flex items-start gap-2.5 text-[14px] leading-[19px]">
      <Marker tone={tone}>
        {h.status === "running" ? (
          <Spinner size={12} label="Testing" />
        ) : h.status === "failed" ? (
          <X size={11} strokeWidth={3} aria-label="Failed" />
        ) : done ? (
          <Check size={11} strokeWidth={3} aria-label="Tested" />
        ) : (
          <span aria-label="Waiting" className="size-[5px] rounded-full bg-tertiary" />
        )}
      </Marker>
      <span className="min-w-0 flex-1">
        <span className={`block ${h.status === "pending" ? "text-secondary" : "text-label"}`}>
          <span className="mr-1.5 text-[12px] text-tertiary tabular-nums">{h.id}</span>
          {h.title}
        </span>
        <span className="block truncate text-[12px] leading-4 text-tertiary">
          {h.status === "running"
            ? current
              ? `${current.purpose ?? current.tool}${current.output ? "" : "…"}`
              : "Starting…"
            : h.status === "pending"
              ? "Waiting for a free slot"
              : h.status === "failed"
                ? (h.error ?? "Couldn't be tested")
                : h.impact || `${steps.length} ${steps.length === 1 ? "step" : "steps"}`}
        </span>
      </span>
      {done && <VerdictChip h={h} />}
    </div>
  );
}

export type Focus = { label: string; n: number } | null;

/**
 * Under an Investigate report: every hypothesis that was tested, with its verdict, size and summary, opening
 * to its write-up and the steps behind it (labelled as the report cites them). `focus` is the citation the
 * reader last clicked: its branch opens and the step scrolls into view, open.
 */
export function InvestigationEvidence({ turn, focus }: { turn: Turn; focus: Focus }) {
  const inv = turn.investigation;
  const labels = stepLabels(turn.steps);
  const branch = focus ? branchOf(focus.label) : null;

  useEffect(() => {
    if (!focus) return;
    const el = document.getElementById(anchor(turn.key, focus.label));
    el?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }, [focus, turn.key]);

  if (!inv) return null;
  const stepsOf = (hid: string) => turn.steps.filter((s) => (s.hypothesis_id ?? SCOPE) === hid);
  const group = (hid: string) => ({ steps: stepsOf(hid), labels, turnKey: turn.key, focus: branch === hid ? focus : null });
  const report = stepsOf(REPORT);

  return (
    <section aria-label="Hypotheses tested" className="mt-5">
      <h5 className="mb-2 text-[12px] leading-4 font-semibold tracking-[0.04em] text-tertiary uppercase">
        Hypotheses tested · {inv.hypotheses.length}
      </h5>
      <div className="hairline divide-y divide-separator overflow-hidden rounded-card bg-surface">
        {inv.hypotheses.map((h) => (
          <Branch
            key={h.id}
            {...group(h.id)}
            head={
              <>
                <span className="mr-1.5 text-[12px] text-tertiary tabular-nums">{h.id}</span>
                <span className="text-label">{h.title}</span>
              </>
            }
            sub={h.status === "failed" ? h.error ?? "" : h.impact}
            chip={<VerdictChip h={h} />}
            body={h.detail || h.summary}
          />
        ))}
        <Branch
          {...group(SCOPE)}
          head={<span className="text-secondary">How the change was scoped</span>}
          sub=""
          body={inv.finding}
        />
        {report.length > 0 && (
          <Branch {...group(REPORT)} head={<span className="text-secondary">Checks while writing the report</span>} sub="" body="" />
        )}
      </div>
    </section>
  );
}

const anchor = (turnKey: string, label: string) => `${turnKey}-step-${label}`;

function Branch({
  steps,
  labels,
  turnKey,
  focus,
  head,
  sub,
  chip,
  body,
}: {
  steps: Step[];
  labels: Map<string, string>;
  turnKey: string;
  focus: Focus;
  head: ReactNode;
  sub: string;
  chip?: ReactNode;
  body: string;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const { transition } = useReducedMotionSafe();
  // A citation into this branch opens it (adjusted during render, so the step is there to scroll to).
  const [seen, setSeen] = useState<Focus>(null);
  if (focus !== seen) {
    setSeen(focus);
    if (focus) setOpen(true);
  }
  const hasDetail = steps.length > 0 || body !== "";

  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        disabled={!hasDetail}
        aria-expanded={hasDetail ? open : undefined}
        aria-controls={hasDetail ? id : undefined}
        className="flex w-full items-start gap-3 px-3.5 py-2.5 text-left transition-colors duration-150 hover:bg-fill disabled:cursor-default disabled:hover:bg-transparent"
      >
        <ChevronRight
          size={13}
          strokeWidth={1.75}
          aria-hidden="true"
          className={`mt-[3px] shrink-0 text-tertiary transition-transform duration-150 ${open ? "rotate-90" : ""} ${hasDetail ? "" : "invisible"}`}
        />
        <span className="min-w-0 flex-1 text-[14px] leading-[19px]">
          <span className="block">{head}</span>
          {sub && <span className="mt-0.5 block text-[13px] leading-[18px] text-secondary">{sub}</span>}
        </span>
        {chip}
        <span className="mt-[1px] shrink-0 text-[12px] leading-4 text-tertiary tabular-nums">
          {steps.length} {steps.length === 1 ? "step" : "steps"}
        </span>
      </button>
      {open && hasDetail && (
        <motion.div id={id} variants={fadeSlide} initial="hidden" animate="visible" transition={transition} className="px-1.5 pb-2">
          {body && (
            <div className="px-[34px] pb-1 text-[14px] leading-[20px] text-secondary">
              <Markdown text={body} />
            </div>
          )}
          <ol>
            {steps.map((st, i) => {
              const label = labels.get(st.step_id) ?? String(i + 1);
              const focused = focus?.label === label;
              return (
                <StepCard
                  key={focused ? `${st.step_id}-${focus.n}` : st.step_id}
                  step={st}
                  index={i + 1}
                  label={label}
                  anchorId={anchor(turnKey, label)}
                  initiallyOpen={focused}
                />
              );
            })}
          </ol>
        </motion.div>
      )}
    </div>
  );
}
