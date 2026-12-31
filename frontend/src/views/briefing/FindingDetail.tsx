import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, MessageCircle, Pin } from "lucide-react";
import { lazy, Suspense } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { Finding } from "../../api/types";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { Shimmer } from "../../ui/Shimmer";
import { insightBlock, metricRows } from "./briefingState";
import { evidenceStrength, STRENGTH_TONE } from "./evidence";

// Plotly is large; load it only when a finding opens.
const PlotlyChart = lazy(() => import("../../components/PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const CHART_HEIGHT = 300;

/** The opened finding, inside its card: the full chart, supporting numbers and method, with follow-up and
 *  pin actions. `pinned` survives the card closing, so a pinned finding stays marked. */
export function FindingDetail({
  wid,
  finding,
  pinned,
  onPinned,
}: {
  wid: string;
  finding: Finding;
  pinned: boolean;
  onPinned: (id: string) => void;
}) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const strength = evidenceStrength(finding);

  const pin = useMutation({
    mutationFn: (f: Finding) => api.createInsight(wid, { title: f.title, block: insightBlock(f), note: f.text }),
    onSuccess: (insight, f) => {
      onPinned(f.id);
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

  const askFollowUp = () => {
    store.dispatch(wid, { type: "prefill", text: `Tell me more about: ${finding.title}` });
    store.dispatch(wid, { type: "view", view: "ask" });
  };

  const rows = metricRows(finding);

  return (
    <div className="px-5 pb-5 text-left">
      {finding.chart && (
        <div className="-mx-1">
          <Suspense fallback={<Shimmer className="w-full rounded-card" style={{ height: CHART_HEIGHT }} />}>
            <PlotlyChart figure={finding.chart} height={CHART_HEIGHT} />
          </Suspense>
        </div>
      )}

      {rows.length > 0 && (
        <dl className="mt-4 divide-y divide-separator rounded-card bg-fill px-4">
          {rows.map((r) => (
            <div key={r.label} className="flex items-baseline justify-between gap-4 py-2 text-[14px] leading-[19px]">
              <dt className="text-secondary">{r.label}</dt>
              <dd className="min-w-0 truncate text-right text-label tabular-nums" title={r.value}>
                {r.value}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {strength && (
        <p className="mt-3 mb-0 flex max-w-[640px] items-baseline gap-2 text-[13px] leading-[18px] text-secondary">
          <span className={`shrink-0 rounded-[5px] px-1.5 text-[11px] leading-[17px] font-semibold ${STRENGTH_TONE[strength.level]}`}>
            {strength.label}
          </span>
          <span>{strength.reason}</span>
        </p>
      )}

      <p className="mt-3 text-[12px] leading-4 text-tertiary">
        Method: {finding.method.replace(/\.$/, "")}. Table: {finding.table}.
      </p>

      {pin.error && (
        <p role="alert" className="t-callout mt-3 text-red">
          Couldn't pin this finding. {pin.error.message}
        </p>
      )}

      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <Button onClick={askFollowUp}>
          <MessageCircle {...ICON} />
          Ask a follow-up
        </Button>
        <Button variant="primary" onClick={() => pin.mutate(finding)} disabled={pinned || pin.isPending}>
          {pinned ? <Check {...ICON} /> : <Pin {...ICON} />}
          {pinned ? "Pinned" : pin.isPending ? "Pinning…" : "Pin to Board"}
        </Button>
      </div>
    </div>
  );
}
