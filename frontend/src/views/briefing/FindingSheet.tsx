import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, MessageCircle, Pin } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { Finding } from "../../api/types";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { Sheet } from "../../ui/Sheet";
import { Shimmer } from "../../ui/Shimmer";
import { insightBlock, metricRows } from "./briefingState";

// Plotly is large; load it only when a sheet with a chart opens.
const PlotlyChart = lazy(() => import("../../components/PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const CHART_HEIGHT = 300;

/** The detail of one finding: its chart, supporting numbers and method, with follow-up and pin actions. */
export function FindingSheet({ wid, finding, onClose }: { wid: string; finding: Finding | null; onClose: () => void }) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const [pinned, setPinned] = useState<ReadonlySet<string>>(() => new Set());

  const pin = useMutation({
    mutationFn: (f: Finding) => api.createInsight(wid, { title: f.title, block: insightBlock(f), note: f.text }),
    onSuccess: (insight, f) => {
      setPinned((s) => new Set(s).add(f.id));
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

  const askFollowUp = (f: Finding) => {
    store.dispatch(wid, { type: "prefill", text: `Tell me more about: ${f.title}` });
    store.dispatch(wid, { type: "view", view: "ask" });
    onClose();
  };

  const rows = finding ? metricRows(finding.metrics) : [];
  const isPinned = finding ? pinned.has(finding.id) : false;
  const pinning = pin.isPending && pin.variables?.id === finding?.id;

  return (
    <Sheet
      open={finding !== null}
      onOpenChange={(o) => {
        if (!o) {
          pin.reset();
          onClose();
        }
      }}
      title={finding?.title ?? "Finding"}
      description={finding?.text}
    >
      {finding && (
        <div className="pt-2">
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

          <p className="mt-3 text-[12px] leading-4 text-tertiary">
            Method: {finding.method.replace(/\.$/, "")}. Table: {finding.table}.
          </p>

          {pin.error && (
            <p role="alert" className="t-callout mt-3 text-red">
              Couldn't pin this finding. {pin.error.message}
            </p>
          )}

          <div className="mt-5 flex flex-wrap justify-end gap-2">
            <Button onClick={() => askFollowUp(finding)}>
              <MessageCircle {...ICON} />
              Ask a follow-up
            </Button>
            <Button variant="primary" onClick={() => pin.mutate(finding)} disabled={isPinned || pinning}>
              {isPinned ? <Check {...ICON} /> : <Pin {...ICON} />}
              {isPinned ? "Pinned" : pinning ? "Pinning…" : "Pin to Board"}
            </Button>
          </div>
        </div>
      )}
    </Sheet>
  );
}
