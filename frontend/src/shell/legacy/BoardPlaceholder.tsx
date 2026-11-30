import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "../../api/client";
import { InsightCard } from "../../features/dashboard/InsightCard";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../../state/workspaces";
import type { ViewProps } from "../views";

/** Stand-in until the sortable Board (Task 16): the v1 pinned cards, with exports. */
export default function BoardPlaceholder({ wid }: ViewProps) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const focus = useWorkspaceStore((s) => s.workspaces[wid]?.focusInsight ?? null);
  const insights = useQuery({ queryKey: ["insights", wid], queryFn: () => api.getInsights(wid) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["insights", wid] });
  const update = useMutation({
    mutationFn: (p: { id: string; patch: { title?: string; note?: string; order?: number } }) => api.patchInsight(wid, p.id, p.patch),
    onSuccess: refresh,
  });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteInsight(wid, id), onSuccess: refresh });
  const data = insights.data;
  const items = data?.insights ?? [];

  useEffect(() => {
    if (!focus || !data?.insights.some((i) => i.id === focus)) return;
    document.getElementById(`insight-${focus}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
    store.dispatch(wid, { type: "focus", insightId: null });
  }, [focus, data, store, wid]);

  return (
    <div className="pt-6">
      <div className="mb-5 flex items-baseline gap-4">
        <h1 className="t-title">Board</h1>
        <div className="ml-auto flex gap-4 text-[13px]">
          <a className="text-accent hover:underline" href={api.exportUrl(wid, "notebook")} download>Export notebook</a>
          <a className="text-accent hover:underline" href={api.exportUrl(wid, "report")} download>Export report</a>
        </div>
      </div>
      {items.length === 0 && !insights.isLoading ? (
        <p className="t-body text-secondary">Pin answers and findings to build your board.</p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {items.map((ins, i) => (
            <div key={ins.id} id={`insight-${ins.id}`}>
              <InsightCard
                insight={ins}
                isFirst={i === 0}
                isLast={i === items.length - 1}
                onUpdate={(patch) => update.mutate({ id: ins.id, patch })}
                onMove={(d) => update.mutate({ id: ins.id, patch: { order: i + d } })}
                onRemove={() => remove.mutate(ins.id)}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
