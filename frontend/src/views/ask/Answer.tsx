import { ImageDown } from "lucide-react";
import { lazy, Suspense, useRef } from "react";
import type { ChartBlock } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import { fileStem } from "../../components/csv";
import { IconButton } from "../../ui/IconButton";
import { Shimmer } from "../../ui/Shimmer";
import { FollowUps } from "./FollowUps";
import { splitFollowUps, splitHeadline } from "./headline";
import { HowIGotThis } from "./HowIGotThis";
import type { Step, Turn } from "./reducer";
import { VerificationBadge } from "./VerificationBadge";

// Plotly is large; load it only when an answer has a chart.
const PlotlyChart = lazy(() => import("../../components/PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

const CHART_HEIGHT = 260;

/** The key chart: the first chart a successful step produced. */
function firstChart(steps: Step[]): ChartBlock | null {
  for (const st of steps) {
    if (!st.output || st.output.is_error) continue;
    const chart = st.output.blocks.find((b): b is ChartBlock => b.type === "chart");
    if (chart) return chart;
  }
  return null;
}

/**
 * A finished (or final, still being checked) answer: the one-line headline, the explanation, the key
 * chart, "How I got this" with the verification mark, then follow-ups and "Pin to Board".
 */
export function Answer({
  wid,
  turn,
  text,
  busy,
  onAsk,
}: {
  wid: string;
  turn: Turn;
  /** The answer text to show: the saved answer, or the streamed text once it's final. */
  text: string;
  /** A question is running in this workspace, so follow-ups wait. */
  busy: boolean;
  onAsk: (question: string) => void;
}) {
  const { headline, body } = splitHeadline(text);
  const { body: main, followUps } = splitFollowUps(body);
  const chart = firstChart(turn.steps);
  const settled = turn.status !== "running";
  const figureRef = useRef<HTMLElement>(null);
  const saveChart = async () => {
    if (!figureRef.current) return;
    const { downloadChartPng } = await import("../../components/PlotlyChart");
    await downloadChartPng(figureRef.current, fileStem(chart?.title ?? headline, "chart"));
  };

  return (
    <div>
      {headline && (
        <h4 className="t-heading m-0 mb-1.5 text-[24px] leading-[30px] tracking-[-0.02em] text-balance text-label">
          {headline}
        </h4>
      )}
      {main && (
        <div className="text-[15px] leading-[22px] text-label [&_.prose-answer>:first-child]:mt-0">
          <Markdown text={main} />
        </div>
      )}
      {chart && (
        <figure ref={figureRef} className="group/chart hairline relative mt-[14px] rounded-card bg-surface px-[14px] py-3">
          {settled && (
            <IconButton
              label="Save chart as image"
              title="Save as image"
              onClick={() => void saveChart()}
              className="absolute top-2 right-2 z-10 h-7 w-7 opacity-0 group-hover/chart:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100"
            >
              <ImageDown size={14} strokeWidth={1.75} aria-hidden="true" />
            </IconButton>
          )}
          <Suspense fallback={<Shimmer className="w-full rounded-control" style={{ height: CHART_HEIGHT }} />}>
            <PlotlyChart figure={chart.figure} height={CHART_HEIGHT} />
          </Suspense>
          {chart.title && <figcaption className="sr-only">{chart.title}</figcaption>}
        </figure>
      )}
      <HowIGotThis
        turn={turn}
        trailing={<VerificationBadge v={turn.verification} checking={!settled && turn.answer !== null} />}
      />
      {settled && turn.answer !== null && (
        <FollowUps
          wid={wid}
          turn={turn}
          headline={headline}
          chart={chart}
          followUps={followUps}
          disabled={busy}
          onAsk={onAsk}
        />
      )}
    </div>
  );
}
