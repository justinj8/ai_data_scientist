import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { OverviewView } from "../../features/dashboard/OverviewView";
import { useWorkspaceStore } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import type { ViewProps } from "../views";

/** Stand-in until the briefing (Task 14): the overview of the chosen table, or a way to add data. */
export default function BriefingPlaceholder({ wid }: ViewProps) {
  const qc = useQueryClient();
  const inspected = useWorkspaceStore((s) => s.workspaces[wid]?.inspector ?? null);
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const sample = useMutation({
    mutationFn: () => api.loadSample(wid),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["schema", wid] }),
  });
  const sources = schema.data?.sources ?? [];
  const first = sources.find((s) => s.status === "ok" && s.tables.length > 0);
  const target = inspected ?? (first ? { source: first.name, table: first.tables[0].name } : null);

  if (schema.isLoading) return null;
  if (!target) {
    return (
      <div className="mx-auto max-w-[560px] pt-[14vh] text-center">
        <h1 className="t-display">Add data to get a briefing</h1>
        <p className="t-body mt-3 text-secondary">
          Upload files or connect a database with the + next to Data in the sidebar, or start with the sample retail data.
        </p>
        <Button variant="primary" className="mt-6" onClick={() => sample.mutate()} disabled={sample.isPending}>
          {sample.isPending ? "Loading sample…" : "Load sample data"}
        </Button>
        {sample.error && <p role="alert" className="t-callout mt-3 text-red">{sample.error.message}</p>}
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-[860px] pt-4">
      <OverviewView sessionId={wid} target={target} />
    </div>
  );
}
