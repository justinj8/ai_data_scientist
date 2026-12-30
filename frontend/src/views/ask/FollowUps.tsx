import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Pencil, Pin, RotateCcw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { ChartBlock, UIBlock } from "../../api/types";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { PILL } from "./pill";
import type { Turn } from "./reducer";

const ICON = { size: 13, strokeWidth: 1.75 } as const;

/** Pinning an answer keeps its chart when it has one, else the answer text itself. */
function insightFor(turn: Turn, headline: string | null, chart: ChartBlock | null) {
  const title = (headline ?? turn.question).slice(0, 120);
  const block: UIBlock = chart ?? { type: "text", text: turn.answer ?? "", format: "markdown" };
  return {
    title,
    block,
    note: chart ? headline : null,
    question_id: turn.id.startsWith("local-") ? null : turn.id,
  };
}

/** Suggested follow-up questions as pills, plus "Pin to Board", "Copy", "Ask again" and "Edit question". */
export function FollowUps({
  wid,
  turn,
  headline,
  chart,
  followUps,
  disabled,
  onAsk,
}: {
  wid: string;
  turn: Turn;
  headline: string | null;
  chart: ChartBlock | null;
  followUps: string[];
  disabled: boolean;
  onAsk: (question: string) => void;
}) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const [pinned, setPinned] = useState(false);
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(turn.answer ?? "");
      setCopied(true);
      toast("Answer copied");
    } catch {
      toast.error("Couldn't copy the answer.");
    }
  };
  const edit = () => {
    store.dispatch(wid, { type: "prefill", text: turn.question });
  };

  const pin = useMutation({
    mutationFn: () => api.createInsight(wid, insightFor(turn, headline, chart)),
    onSuccess: (insight) => {
      setPinned(true);
      void qc.invalidateQueries({ queryKey: ["insights", wid] });
      toast("Pinned to Board", {
        action: {
          label: "Open Board",
          onClick: () => {
            store.dispatch(wid, { type: "focus", insightId: insight.id });
            store.dispatch(wid, { type: "view", view: "board" });
          },
        },
      });
    },
  });

  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {followUps.map((q) => (
        <button key={q} type="button" onClick={() => onAsk(q)} disabled={disabled} className={PILL}>
          {q}
        </button>
      ))}
      <button
        type="button"
        onClick={() => pin.mutate()}
        disabled={pinned || pin.isPending}
       
        className={PILL}
      >
        {pinned ? <Check {...ICON} aria-hidden="true" /> : <Pin {...ICON} aria-hidden="true" />}
        {pinned ? "Pinned" : pin.isPending ? "Pinning…" : "Pin to Board"}
      </button>
      <button type="button" onClick={() => void copy()} className={PILL}>
        {copied ? <Check {...ICON} aria-hidden="true" /> : <Copy {...ICON} aria-hidden="true" />}
        {copied ? "Copied" : "Copy"}
      </button>
      <button type="button" onClick={() => onAsk(turn.question)} disabled={disabled} className={PILL}>
        <RotateCcw {...ICON} aria-hidden="true" />
        Ask again
      </button>
      <button type="button" onClick={edit} className={PILL}>
        <Pencil {...ICON} aria-hidden="true" />
        Edit question
      </button>
      {pin.error && (
        <p role="alert" className="basis-full text-[13px] leading-[18px] text-red">
          Couldn't pin this answer. {pin.error.message}
        </p>
      )}
    </div>
  );
}
