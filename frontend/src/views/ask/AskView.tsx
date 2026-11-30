import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { ViewProps } from "../../shell/views";
import { useWorkspaceModel } from "../../shell/workspaceQueries";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../../state/workspaces";
import { useReducedMotionSafe } from "../../ui/motion";
import { Spinner } from "../../ui/Spinner";
import { Answer } from "./Answer";
import { Composer } from "./Composer";
import { HowIGotThis } from "./HowIGotThis";
import { starterQuestions } from "./labels";
import { PILL, PILL_RADIUS } from "./pill";
import { emptyThread, type Turn } from "./reducer";
import { loadHistory, runAsk, stopAsk } from "./stream";

const LIVE_TAIL = 1200;

/** Ask: a calm conversation. Questions as blue bubbles, answers that stream in, a floating composer. */
export default function AskView({ wid, openSettings }: ViewProps) {
  const store = useWorkspaceStoreApi();
  const qc = useQueryClient();
  const thread = useWorkspaceStore((s) => s.workspaces[wid]?.thread ?? emptyThread);
  const running = useWorkspaceStore((s) => (s.workspaces[wid]?.streaming ?? null) !== null);
  const hydrated = useWorkspaceStore((s) => s.workspaces[wid]?.hydrated ?? false);
  const { model } = useWorkspaceModel(wid);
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

  const ask = (question: string) => {
    void runAsk(store, wid, question, model).finally(() => qc.invalidateQueries({ queryKey: ["models"] }));
  };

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
              <TurnView key={t.key} wid={wid} turn={t} busy={running} onAsk={ask} openSettings={openSettings} />
            ))}
      </div>
      <Composer
        wid={wid}
        running={running}
        placeholder={turns.length > 0 ? "Ask a follow-up" : "Ask anything about your data"}
        onSend={ask}
        onStop={() => stopAsk(store, wid)}
      />
      <div ref={end} aria-hidden="true" />
    </div>
  );
}

function TurnView({
  wid,
  turn,
  busy,
  onAsk,
  openSettings,
}: {
  wid: string;
  turn: Turn;
  busy: boolean;
  onAsk: (question: string) => void;
  openSettings: () => void;
}) {
  const live = turn.status === "running";
  const streaming = live && !turn.final && turn.provisional !== "";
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

      <div className="mt-[22px]" aria-busy={live}>
        {streaming ? (
          <>
            <p className="text-[15px] leading-[22px] break-words whitespace-pre-wrap text-secondary">
              {turn.provisional.length > LIVE_TAIL ? `…${turn.provisional.slice(-LIVE_TAIL)}` : turn.provisional}
              <span
                aria-hidden="true"
                className="ml-0.5 inline-block h-[1.05em] w-[2px] translate-y-[3px] rounded-full bg-accent"
                style={{ animation: "ui-caret 1s steps(2, start) infinite" }}
              />
            </p>
            <HowIGotThis turn={turn} />
          </>
        ) : answerText !== null ? (
          <Answer wid={wid} turn={turn} text={answerText} busy={busy} onAsk={onAsk} />
        ) : live ? (
          <>
            <Working turn={turn} />
            <HowIGotThis turn={turn} />
          </>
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
                <button type="button" onClick={() => onAsk(turn.question)} disabled={busy} className="text-accent hover:underline disabled:opacity-40">
                  Try again
                </button>
              )}
            </div>
          </div>
        )}
        {turn.status === "stopped" && (
          <p className="mt-3 flex items-center gap-3 text-[13px] leading-[18px] text-tertiary">
            <span>Stopped.</span>
            <button type="button" onClick={() => onAsk(turn.question)} disabled={busy} className="font-medium text-accent hover:underline disabled:opacity-40">
              Ask again
            </button>
          </p>
        )}
      </div>
    </section>
  );
}

/** While nothing is streaming yet: what the analysis is doing right now. */
function Working({ turn }: { turn: Turn }) {
  const current = [...turn.steps].reverse().find((st) => !st.output);
  return (
    <p className="flex items-center gap-2 text-[14px] leading-[19px] text-secondary">
      <Spinner size={14} label="Working" />
      <span className="truncate">{current?.purpose ? `${current.purpose}…` : "Thinking…"}</span>
    </p>
  );
}

function Empty({ wid, onAsk }: { wid: string; onAsk: (question: string) => void }) {
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sources = schema.data?.sources ?? [];
  const starters = starterQuestions(sources);
  return (
    <div className="pt-[12vh] text-center">
      <h2 className="text-[22px] leading-[28px] font-semibold tracking-[-0.02em] text-label">Ask a question about your data</h2>
      <p className="mx-auto mt-1.5 max-w-[460px] text-[15px] leading-[22px] text-pretty text-secondary">
        Each answer shows the SQL and Python behind it, and every number is checked against your data.
      </p>
      {schema.isSuccess && starters.length === 0 && (
        <p className="mt-4 text-[13px] text-tertiary">Add data from the sidebar to start asking.</p>
      )}
      {starters.length > 0 && (
        <div className="mx-auto mt-6 flex max-w-[600px] flex-wrap justify-center gap-2">
          {starters.map((q) => (
            <button key={q} type="button" onClick={() => onAsk(q)} style={PILL_RADIUS} className={PILL}>
              {q}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
