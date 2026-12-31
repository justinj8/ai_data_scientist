import { Database, FileUp, FlaskConical, LayoutGrid, LineChart, MessageSquareText, Upload } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { useDataActions } from "../../shell/useDataActions";
import { BrandMark } from "../../ui/BrandMark";
import { Button } from "../../ui/Button";
import { fadeSlide, spring, useReducedMotionSafe } from "../../ui/motion";
import { Spinner } from "../../ui/Spinner";
import { acceptedFiles } from "./dropFiles";
import { Hero, Page } from "./Hero";

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const STEP_ICON = { size: 15, strokeWidth: 1.75, "aria-hidden": true } as const;

const STEPS = [
  { icon: <LineChart {...STEP_ICON} />, title: "Briefing", text: "What stands out in your data, written up and checked against it." },
  { icon: <MessageSquareText {...STEP_ICON} />, title: "Ask", text: "Questions in plain English, answered with the SQL and Python behind them." },
  { icon: <LayoutGrid {...STEP_ICON} />, title: "Board", text: "Pin the charts that matter, arrange them and export a report." },
] as const;

function isFileDrag(e: DragEvent) {
  return Array.from(e.dataTransfer?.types ?? []).includes("Files");
}

/**
 * The first thing a visitor sees in an empty workspace: what Apollo does in one line, the sample data as the
 * one-click way in, their own files or database beside it, and a drop zone over the whole page.
 */
export function Welcome({ wid }: { wid: string }) {
  const data = useDataActions(wid);
  const { reduced, transition } = useReducedMotionSafe();
  const [dragging, setDragging] = useState(false);
  const [skipped, setSkipped] = useState<string[]>([]);
  // The sun in the caption's mark rises once, just after the page settles: the welcome's one flourish.
  const [sunrise, setSunrise] = useState(false);
  useEffect(() => {
    const t = window.setTimeout(() => setSunrise(true), 450);
    return () => window.clearTimeout(t);
  }, []);
  // dragenter/dragleave fire for every child crossed; count them so the highlight doesn't flicker.
  const depth = useRef(0);

  const enter = (i: number) => (reduced ? transition : { ...spring, delay: 0.05 + i * 0.06 });

  const onDragEnter = (e: DragEvent) => {
    if (!isFileDrag(e)) return;
    e.preventDefault();
    depth.current += 1;
    setDragging(true);
  };
  const onDragLeave = (e: DragEvent) => {
    if (!isFileDrag(e)) return;
    depth.current = Math.max(0, depth.current - 1);
    if (depth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    if (!isFileDrag(e)) return;
    e.preventDefault();
    depth.current = 0;
    setDragging(false);
    const { ok, skipped: rest } = acceptedFiles(Array.from(e.dataTransfer.files));
    setSkipped(rest);
    if (ok.length) data.uploadFiles(ok);
  };

  return (
    <div
      data-testid="welcome"
      className="relative"
      onDragEnter={onDragEnter}
      onDragOver={(e) => isFileDrag(e) && e.preventDefault()}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <Page>
        <motion.div variants={fadeSlide} initial="hidden" animate="visible" transition={enter(0)}>
          <Hero
            caption={
              <p className="glass-control inline-flex items-center gap-1.5 rounded-full py-1 pr-3 pl-1.5 text-[12px] leading-4 text-secondary">
                <BrandMark size={16} awake={sunrise} />
                Apollo, your AI data scientist
              </p>
            }
            title="Your data, briefed in seconds."
            subtitle="Apollo reads your tables, writes up what stands out and answers your questions, with the SQL and Python behind every number."
          />
        </motion.div>

        <motion.div variants={fadeSlide} initial="hidden" animate="visible" transition={enter(1)} className="mt-7 flex flex-col items-center">
          <Button variant="primary" onClick={data.loadSample} disabled={data.busy} className="h-11 px-6 text-[15px]">
            {data.loadingSample ? <Spinner size={15} label="Loading sample data" /> : <FlaskConical {...ICON} />}
            {data.loadingSample ? "Loading the sample…" : "Try it with sample data"}
          </Button>
          <p className="mt-2 text-[12px] leading-4 text-tertiary">Retail orders, customers and an A/B test. One click, nothing to set up.</p>

          <div className="mt-6 flex flex-wrap justify-center gap-2">
            <Button onClick={data.pickFiles} disabled={data.busy}>
              {data.uploading ? <Spinner size={14} label="Uploading files" /> : <Upload {...ICON} />}
              {data.uploading ? "Loading files…" : "Upload files"}
            </Button>
            {data.canConnect && (
              <Button onClick={data.openConnect} disabled={data.busy}>
                <Database {...ICON} />
                Connect a database
              </Button>
            )}
          </div>
          <p className="mt-2 hidden text-[12px] leading-4 text-tertiary [@media(pointer:fine)]:block">or drop CSV and Excel files anywhere here</p>
        </motion.div>

        {data.error && (
          <p role="alert" className="t-callout mt-4 text-red">
            {data.error.message}
          </p>
        )}
        {skipped.length > 0 && (
          <p role="alert" className="t-callout mt-4 text-orange">
            Apollo reads CSV, TSV, text and Excel (.xlsx, .xlsm) files, so it skipped {skipped.join(", ")}.
          </p>
        )}
        {data.warnings.length > 0 && (
          <ul className="mt-3 space-y-0.5 text-[12px] leading-4 text-orange">
            {data.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}

        <motion.ol
          aria-label="How Apollo works"
          variants={fadeSlide}
          initial="hidden"
          animate="visible"
          transition={enter(2)}
          className="glass mx-auto mt-14 grid w-[min(760px,100%)] grid-cols-1 divide-y divide-separator overflow-hidden rounded-[var(--r-pane)] text-left min-[700px]:grid-cols-3 min-[700px]:divide-x min-[700px]:divide-y-0"
        >
          {STEPS.map((s, i) => (
            <li key={s.title} className="flex flex-col gap-1.5 px-5 py-4">
              <span className="flex items-center gap-2 text-[13px] leading-[18px] font-medium text-label">
                <span className="inline-flex size-6 items-center justify-center rounded-[7px] bg-[color-mix(in_srgb,var(--accent)_10%,transparent)] text-accent">
                  {s.icon}
                </span>
                <span>
                  <span className="sr-only">Step {i + 1}: </span>
                  {s.title}
                </span>
              </span>
              <span className="text-[13px] leading-[18px] text-secondary">{s.text}</span>
            </li>
          ))}
        </motion.ol>
      </Page>

      {/* While files are dragged over the page: a quiet outline and one line of what will happen. */}
      {dragging && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[22px] bg-[color-mix(in_srgb,var(--accent)_6%,transparent)] outline-2 outline-offset-[-2px] outline-dashed outline-[color-mix(in_srgb,var(--accent)_55%,transparent)]"
          style={{ animation: "ui-fade-in 150ms ease-out" }}
        >
          <span className="material shadow-float inline-flex items-center gap-2 rounded-full px-4 py-2 text-[14px] font-medium text-label">
            <FileUp {...ICON} className="text-accent" />
            Drop to load these files
          </span>
        </div>
      )}
      {data.host}
    </div>
  );
}
