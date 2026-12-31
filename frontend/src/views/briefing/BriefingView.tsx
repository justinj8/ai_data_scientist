import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import type { Briefing } from "../../api/types";
import { openPalette } from "../../palette/openPalette";
import type { ViewProps } from "../../shell/views";
import { Button } from "../../ui/Button";
import { Shimmer } from "../../ui/Shimmer";
import { AskBar } from "./AskBar";
import { CARD_SURFACE, FindingCard } from "./FindingCard";
import { Hero, Page } from "./Hero";
import { HeroLine } from "./HeroLine";
import { miniSeries } from "./miniSeries";
import {
  briefingPhase,
  dataSignature,
  EMPTY_POLL_LIMIT_MS,
  FIRST_FINDINGS,
  hasData,
  moreLabel,
  POLL_MS,
  shouldPoll,
  STALLED_MESSAGE,
  visibleFindings,
} from "./briefingState";
import { Welcome } from "./Welcome";
import { preloadChartsWhenIdle } from "../../components/lazyChart";

const GRID = "mx-auto mt-[30px] grid w-[min(860px,94%)] grid-cols-1 gap-[14px] min-[700px]:grid-cols-3";

/** The Briefing: the top finding as a Spotlight-style headline, an ask bar, and the findings as cards. */
export default function BriefingView({ wid }: ViewProps) {
  const qc = useQueryClient();

  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sources = schema.data?.sources;
  const withData = sources ? hasData(sources) : false;
  // With data there will be charts here and on the Dashboard: have Plotly ready before the first one opens.
  useEffect(() => (withData ? preloadChartsWhenIdle() : undefined), [withData]);

  // "empty" with data means a build should be starting; if it stays empty past the limit, stop polling.
  const [stalled, setStalled] = useState(false);
  const [attempt, setAttempt] = useState(0); // restarts the limit after Try again
  const status = useQuery({
    queryKey: ["briefing", wid],
    queryFn: () => api.getBriefing(wid),
    enabled: withData,
    // GET schedules a build itself; poll while it runs (or is about to).
    refetchInterval: (q) => (shouldPoll(q.state.data, true, stalled) ? POLL_MS : false),
  });
  const waitingToStart = withData && status.data?.state === "empty";
  useEffect(() => {
    if (!waitingToStart) return;
    const timer = setTimeout(() => setStalled(true), EMPTY_POLL_LIMIT_MS);
    return () => {
      clearTimeout(timer);
      setStalled(false); // the wait ended (a build started, the data changed) or Try again restarted it
    };
  }, [waitingToStart, attempt]);

  // Any data change (upload, sample, connect, remove, reconnect, row counts) makes the briefing stale.
  const signature = sources ? dataSignature(sources) : null;
  const lastSignature = useRef<string | null>(null);
  useEffect(() => {
    if (signature === null) return;
    if (lastSignature.current !== null && lastSignature.current !== signature) {
      void qc.invalidateQueries({ queryKey: ["briefing", wid] });
    }
    lastSignature.current = signature;
  }, [signature, qc, wid]);

  const regenerate = useMutation({
    mutationFn: () => api.regenerateBriefing(wid),
    onSuccess: () => {
      setAttempt((n) => n + 1);
      return qc.invalidateQueries({ queryKey: ["briefing", wid] });
    },
  });

  const ask = () => void openPalette();

  if (schema.isPending) return null;

  // Retry whatever failed: reading the data, reading the briefing, or the build itself.
  const retry = () => {
    if (schema.error) void schema.refetch();
    else if (status.error) void status.refetch();
    else regenerate.mutate();
  };

  const fetchError = schema.error ?? status.error;
  const phase = fetchError ? "error" : briefingPhase(status.data, withData, stalled);

  switch (phase) {
    case "nodata":
      return <Welcome wid={wid} />;
    case "reading":
      return <Reading onAsk={ask} />;
    case "error":
      return (
        <Page>
          <Hero
            title="Couldn't write the briefing"
            subtitle={
              fetchError?.message ??
              status.data?.error ??
              (stalled ? STALLED_MESSAGE : "The briefing stopped before it finished. Try again.")
            }
          />
          <div className="mt-6 flex flex-col items-center gap-2">
            <Button variant="primary" onClick={retry} disabled={regenerate.isPending}>
              {regenerate.isPending ? "Trying again…" : "Try again"}
            </Button>
            {regenerate.error && (
              <p role="alert" className="t-callout text-red">
                {regenerate.error.message}
              </p>
            )}
          </div>
          <AskBar onOpen={ask} />
        </Page>
      );
    case "ready":
      return (
        <Ready
          // Reset "Show more" and the open card whenever a new briefing arrives.
          key={status.data!.briefing!.fingerprint + status.data!.briefing!.created_at}
          wid={wid}
          briefing={status.data!.briefing!}
          onAsk={ask}
          onRegenerate={() => regenerate.mutate()}
          regenerating={regenerate.isPending}
          regenerateError={regenerate.error?.message ?? null}
        />
      );
  }
}

function Ready({
  wid,
  briefing,
  onAsk,
  onRegenerate,
  regenerating,
  regenerateError,
}: {
  wid: string;
  briefing: Briefing;
  onAsk: () => void;
  onRegenerate: () => void;
  regenerating: boolean;
  regenerateError: string | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [pinned, setPinned] = useState<ReadonlySet<string>>(() => new Set());
  // The headline's trend, drawn behind it: the briefing's trend finding when it has one.
  const heroSeries = useMemo(() => {
    const trend = briefing.findings.find((f) => f.kind === "trend");
    const s = trend ? miniSeries(trend) : null;
    return s?.shape === "line" && s.points.length > 2 ? s : null;
  }, [briefing.findings]);
  const shown = visibleFindings(briefing.findings, expanded);
  const more = expanded ? "" : moreLabel(briefing.findings.length - FIRST_FINDINGS);
  // "Show more" disappears once pressed: hand focus to the first card it revealed, not to the page.
  const grid = useRef<HTMLDivElement>(null);
  const showMore = () => {
    setExpanded(true);
    requestAnimationFrame(() => grid.current?.querySelectorAll<HTMLElement>("[aria-expanded]")[FIRST_FINDINGS]?.focus());
  };

  const caption = (
    <p className="glass-control inline-flex items-center gap-1 rounded-full px-3 py-1 text-[12px] leading-4 text-secondary">
      <span>Written when you loaded the data</span>
      <span aria-hidden="true">·</span>
      <button
        type="button"
        onClick={onRegenerate}
        disabled={regenerating}
        className="font-medium text-accent hover:underline disabled:opacity-50"
      >
        {regenerating ? "Regenerating…" : "Regenerate"}
      </button>
    </p>
  );

  return (
    <Page>
      <Hero
        caption={caption}
        title={briefing.headline}
        subtitle={briefing.subtitle}
        after={heroSeries && <HeroLine series={heroSeries} playKey={`hero:${briefing.fingerprint}`} />}
      />
      {regenerateError && (
        <p role="alert" className="t-callout mt-2 text-red">
          Couldn't regenerate the briefing. {regenerateError}
        </p>
      )}
      <AskBar onOpen={onAsk} />

      {shown.length > 0 && (
        <div ref={grid} className={GRID}>
          {shown.map((f, i) => (
            <FindingCard
              key={f.id}
              wid={wid}
              finding={f}
              index={i}
              open={open === f.id}
              onToggle={() => setOpen((o) => (o === f.id ? null : f.id))}
              pinned={pinned.has(f.id)}
              onPinned={(id) => setPinned((s) => new Set(s).add(id))}
            />
          ))}
        </div>
      )}
      {more && (
        <button
          type="button"
          onClick={showMore}
          className="glass-control group mx-auto mt-[18px] inline-flex items-center gap-1 rounded-full px-3.5 py-1 text-[13px] leading-[18px] font-medium text-accent transition-colors duration-150 hover:bg-[var(--control-hover)]"
        >
          {more}
          <ChevronDown size={14} strokeWidth={1.75} aria-hidden="true" className="transition-transform duration-150 group-hover:translate-y-px" />
        </button>
      )}

      <p className="mt-16 text-[12px] leading-4 text-tertiary">✓ Every number checked against your data</p>
    </Page>
  );
}

function Reading({ onAsk }: { onAsk: () => void }) {
  return (
    <Page>
      <div role="status" aria-live="polite">
        <Hero title="Reading your data…" subtitle="Your briefing will appear here in a few moments." />
      </div>
      <AskBar onOpen={onAsk} />
      <div className={GRID} aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <div
            key={i}
            data-testid="finding-placeholder"
            className={`${CARD_SURFACE} flex flex-col items-start gap-3 rounded-[18px] px-5 py-[18px]`}
          >
            <Shimmer className="h-3 w-20" />
            <Shimmer className="h-8 w-28" />
            <Shimmer className="h-3 w-full" />
            <Shimmer className="h-3 w-3/4" />
          </div>
        ))}
      </div>
    </Page>
  );
}
