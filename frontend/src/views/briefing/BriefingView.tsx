import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, FlaskConical, Upload } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import type { Briefing } from "../../api/types";
import { openPalette } from "../../palette/openPalette";
import type { ViewProps } from "../../shell/views";
import { useDataActions } from "../../shell/useDataActions";
import { Button } from "../../ui/Button";
import { Glyph } from "../../ui/Glyph";
import { Shimmer } from "../../ui/Shimmer";
import { Spinner } from "../../ui/Spinner";
import { AskBar } from "./AskBar";
import { CARD_SURFACE, FindingCard } from "./FindingCard";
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

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const GRID = "mx-auto mt-[30px] grid w-[min(860px,94%)] grid-cols-1 gap-[14px] min-[700px]:grid-cols-3";

/** The Briefing: the top finding as a Spotlight-style headline, an ask bar, and the findings as cards. */
export default function BriefingView({ wid }: ViewProps) {
  const qc = useQueryClient();

  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sources = schema.data?.sources;
  const withData = sources ? hasData(sources) : false;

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
      return <NoData wid={wid} />;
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

function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex max-w-[860px] flex-col items-stretch pt-[30px] pb-6 text-center">{children}</div>;
}

function Hero({ caption, title, subtitle, backdrop }: { caption?: ReactNode; title: string; subtitle?: string; backdrop?: ReactNode }) {
  return (
    <header className="relative isolate flex flex-col items-center px-2">
      {backdrop}
      {caption}
      <h1 className="mx-auto mt-[14px] mb-[6px] max-w-[820px] t-display text-[clamp(34px,7.5vw,58px)] leading-[1.04] tracking-[-0.038em] text-balance text-label">
        {title}
      </h1>
      {subtitle && <p className="mx-auto max-w-[620px] text-[17px] leading-[22px] text-pretty text-secondary">{subtitle}</p>}
    </header>
  );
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

  const caption = (
    <p className="inline-flex items-center gap-1 rounded-full bg-fill px-3 py-1 text-[12px] leading-4 text-secondary">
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
        backdrop={heroSeries && <HeroLine series={heroSeries} playKey={`hero:${briefing.fingerprint}`} />}
      />
      {regenerateError && (
        <p role="alert" className="t-callout mt-2 text-red">
          Couldn't regenerate the briefing. {regenerateError}
        </p>
      )}
      <AskBar onOpen={onAsk} />

      {shown.length > 0 && (
        <div className={GRID}>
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
          onClick={() => setExpanded(true)}
          className="mx-auto mt-[18px] text-[13px] leading-[18px] text-accent hover:underline"
        >
          {more}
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

function NoData({ wid }: { wid: string }) {
  const data = useDataActions(wid);
  return (
    <Page>
      <Hero
        caption={<Glyph name="chart" className="mb-2" />}
        title="Add data to get a briefing"
        subtitle={data.canConnect ? "Upload CSV or Excel files, connect a database, or start with the sample retail data." : "Upload CSV or Excel files, or start with the sample retail data."}
      />
      <div className="mt-6 flex flex-wrap justify-center gap-2">
        <Button variant="primary" onClick={data.pickFiles} disabled={data.busy}>
          <Upload {...ICON} />
          Upload files
        </Button>
        {data.canConnect && (
          <Button onClick={data.openConnect} disabled={data.busy}>
            <Database {...ICON} />
            Connect a database
          </Button>
        )}
        <Button onClick={data.loadSample} disabled={data.busy}>
          <FlaskConical {...ICON} />
          Load sample data
        </Button>
      </div>
      {data.busy && (
        <p className="mt-4 flex items-center justify-center gap-2 text-[13px] text-secondary">
          <Spinner size={14} label="Loading data" />
          {data.uploading ? "Loading files…" : "Loading sample data…"}
        </p>
      )}
      {data.error && (
        <p role="alert" className="t-callout mt-4 text-red">
          {data.error.message}
        </p>
      )}
      {data.warnings.length > 0 && (
        <ul className="mt-3 space-y-0.5 text-[12px] leading-4 text-orange">
          {data.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {data.host}
    </Page>
  );
}
