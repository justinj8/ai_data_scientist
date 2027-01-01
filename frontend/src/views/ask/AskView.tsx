import { useQuery, useQueryClient } from "@tanstack/react-query";
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { useIsPublic, useModelKey } from "../../api/publicMode";
import type { ViewProps } from "../../shell/views";
import { useWorkspaceModel } from "../../shell/workspaceQueries";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../../state/workspaces";
import { Glyph } from "../../ui/Glyph";
import { useReducedMotionSafe } from "../../ui/motion";
import { Answer } from "./Answer";
import { Composer } from "./Composer";
import { starterQuestions } from "./labels";
import { InvestigationLive } from "./Investigation";
import { LiveSteps } from "./LiveSteps";
import { PILL } from "./pill";
import { emptyThread, type Turn } from "./reducer";
import type { AskMode } from "../../api/types";
import { loadHistory, runAsk, stopAsk } from "./stream";
import { preloadChartsWhenIdle } from "../../components/lazyChart";

const LIVE_TAIL = 1200;

/** Ask: a calm conversation. Questions as blue bubbles, answers that stream in, a floating composer. */
export default function AskView({ wid, openSettings }: ViewProps) {
  useEffect(() => preloadChartsWhenIdle(), []); // its charts then draw without waiting for Plotly
  const store = useWorkspaceStoreApi();
  const qc = useQueryClient();
  const thread = useWorkspaceStore((s) => s.workspaces[wid]?.thread ?? emptyThread);
  const running = useWorkspaceStore((s) => (s.workspaces[wid]?.streaming ?? null) !== null);
  const hydrated = useWorkspaceStore((s) => s.workspaces[wid]?.hydrated ?? false);
  const { model, ready } = useWorkspaceModel(wid);
  const isPublic = useIsPublic();
  const hasKey = useModelKey() !== null;
  const needsKey = isPublic && !hasKey;
  const { reduced } = useReducedMotionSafe();
  const [historyFailed, setHistoryFailed] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const turns = thread.turns;

  // Saved questions load the first time the workspace's Ask view opens.
  useEffect(() => {
    if (hydrated || running) return;
    let cancelled = false;
    void loadHistory(store, wid).then((ok) => {
      if (!cancelled) setHistoryFailed(!ok);
    });
    return () => {
      cancelled = true;
    };
  }, [store, wid, hydrated, running]);

  // Stable callbacks, so finished turns (memoized) don't re-render on every streamed token.
  const ask = useCallback(
    (question: string, mode: AskMode = "ask") => {
      void runAsk(store, wid, question, model, mode).finally(() => qc.invalidateQueries({ queryKey: ["models"] }));
    },
    [store, wid, model, qc],
  );
  const settingsRef = useRef(openSettings);
  useEffect(() => {
    settingsRef.current = openSettings;
  }, [openSettings]);
  const openSettingsStable = useCallback(() => settingsRef.current(), []);

  // A new question (or the history arriving) scrolls to the end; streaming text is followed only while
  // the reader is already near the bottom.
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end", behavior: reduced ? "auto" : "smooth" });
  }, [turns.length, reduced]);
  const lastTurn = turns[turns.length - 1];
  useLayoutEffect(() => {
    const el = end.current;
    if (!running || !el?.scrollIntoView) return;
    if (el.getBoundingClientRect().top < window.innerHeight + 240) el.scrollIntoView({ block: "end" });
  }, [lastTurn, running]);

  return (
    <div className="flex flex-1 flex-col">
      <div className="mx-auto mt-[18px] w-[min(680px,92%)] flex-1">
        {turns.length === 0
          ? (hydrated || historyFailed) && <Empty wid={wid} onAsk={ask} />
          : turns.map((t) => (
              <TurnView key={t.key} wid={wid} turn={t} busy={running} onAsk={ask} openSettings={openSettingsStable} />
            ))}
      </div>
      <Composer
        key={wid}
        wid={wid}
        running={running}
        ready={ready}
        placeholder={turns.length > 0 ? "Ask a follow-up" : "Ask anything about your data"}
        onSend={ask}
        onStop={() => stopAsk(store, wid)}
        needsKey={needsKey}
        onAddModel={openSettings}
      />
      <div ref={end} aria-hidden="true" />
      <AskStatus turn={lastTurn} />
    </div>
  );
}

/** What a screen reader hears as a question runs and ends (errors already announce themselves as alerts). */
function AskStatus({ turn }: { turn: Turn | undefined }) {
  const status = turn?.status;
  // Adjusted during render: only a change of status is announced, so history loading in stays silent.
  const [seen, setSeen] = useState(status);
  const [message, setMessage] = useState("");
  if (status !== seen) {
    setSeen(status);
    if (status === "running") setMessage("Working on your question…");
    else if (seen === "running") setMessage(status === "done" ? "Answer ready." : status === "stopped" ? "Question stopped." : "");
  }
  return (
    <div role="status" aria-live="polite" className="sr-only">
      {message}
    </div>
  );
}

const TurnView = memo(function TurnView({
  wid,
  turn,
  busy,
  onAsk,
  openSettings,
}: {
  wid: string;
  turn: Turn;
  busy: boolean;
  onAsk: (question: string, mode?: AskMode) => void;
  openSettings: () => void;
}) {
  const live = turn.status === "running";
  const streaming = live && !turn.final && turn.provisional !== "";
  const Progress = turn.mode === "investigate" ? InvestigationLive : LiveSteps;
  const answerText = turn.final && turn.provisional ? turn.provisional : turn.answer;

  return (
    <section aria-label={turn.question} className="mb-10">
      <div className="flex justify-end">
        <p
          style={{ borderRadius: "18px 18px 4px 18px" }}
          className="max-w-[85%] bg-accent px-[14px] py-[9px] text-[15px] leading-[21px] break-words whitespace-pre-wrap text-white"
        >
          {turn.question}
        </p>
      </div>

      <div className="glass mt-[14px] rounded-[var(--r-pane)] px-6 pt-5 pb-5 max-[560px]:px-4" aria-busy={live}>
        {streaming ? (
          <>
            <Progress turn={turn} />
            <p className="mt-4 text-[15px] leading-[22px] break-words whitespace-pre-wrap text-secondary">
              {turn.provisional.length > LIVE_TAIL ? `…${turn.provisional.slice(-LIVE_TAIL)}` : turn.provisional}
              <span
                aria-hidden="true"
                className="ml-0.5 inline-block h-[1.05em] w-[2px] translate-y-[3px] rounded-full bg-accent"
                style={{ animation: "ui-caret 1s steps(2, start) infinite" }}
              />
            </p>
          </>
        ) : answerText !== null ? (
          <Answer wid={wid} turn={turn} text={answerText} busy={busy} onAsk={onAsk} />
        ) : live ? (
          <Progress turn={turn} />
        ) : (
          turn.status === "done" && <p className="text-[15px] text-secondary">No answer was saved for this question.</p>
        )}

        {turn.status === "error" && turn.error && (
          <div role="alert" className="mt-3 text-[14px] leading-[19px] text-red">
            <p>{turn.error.message}</p>
            <div className="mt-1.5 flex gap-4 text-[13px] font-medium">
              {(turn.error.action === "update_credentials" || turn.error.action === "switch_model") && (
                <button type="button" onClick={openSettings} className="text-accent hover:underline">
                  {turn.error.action === "switch_model" ? "Choose another model" : "Open settings"}
                </button>
              )}
              {(turn.error.action === "retry" || turn.error.action === "switch_model") && (
                <button type="button" onClick={() => onAsk(turn.question, turn.mode)} disabled={busy} className="text-accent hover:underline disabled:opacity-40">
                  Try again
                </button>
              )}
            </div>
          </div>
        )}
        {turn.status === "stopped" && (
          <p className="mt-3 flex items-center gap-3 text-[13px] leading-[18px] text-tertiary">
            <span>Stopped.</span>
            <button type="button" onClick={() => onAsk(turn.question, turn.mode)} disabled={busy} className="font-medium text-accent hover:underline disabled:opacity-40">
              Ask again
            </button>
          </p>
        )}
      </div>
    </section>
  );
});

function Empty({ wid, onAsk }: { wid: string; onAsk: (question: string) => void }) {
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sources = schema.data?.sources ?? [];
  const starters = starterQuestions(sources);
  return (
    <div className="glass mx-auto flex flex-col items-center rounded-[var(--r-pane)] px-8 py-9 text-center max-[560px]:px-5 mt-[8vh] w-full max-w-[680px]">
      <Glyph name="ask" className="mb-5" />
      <h2 className="t-title text-label">Ask a question about your data</h2>
      <p className="mx-auto mt-1.5 max-w-[460px] text-[15px] leading-[22px] text-pretty text-secondary">
        Each answer shows the SQL and Python behind it, and every number is checked against your data.
      </p>
      {schema.isSuccess && starters.length === 0 && (
        <p className="mt-4 text-[13px] text-tertiary">Add data from the sidebar to start asking.</p>
      )}
      {starters.length > 0 && (
        <div className="mx-auto mt-6 flex max-w-[600px] flex-wrap justify-center gap-2">
          {starters.map((q) => (
            <button key={q} type="button" onClick={() => onAsk(q)} className={PILL}>
              {q}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
