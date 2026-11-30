import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { LoadReport } from "../api/types";
import { ConnectionDialog } from "../features/data/ConnectionDialog";

/**
 * Add data to a workspace: upload files, connect a database or load the sample. Shared by the sidebar's
 * Data + menu and the Briefing's empty state, so both run the same flows.
 *
 * Render `host` once wherever the hook is used: it holds the hidden file input and the connection dialog.
 * `uploading` / `loadingSample` reflect a load started from either place; `error` and `warnings` are this
 * caller's own.
 */
export function useDataActions(wid: string) {
  const qc = useQueryClient();
  // Mutation keys let a load started here or in the sidebar show as busy in both places.
  const uploadKey = ["data", wid, "upload"];
  const sampleKey = ["data", wid, "sample"];
  const fileInput = useRef<HTMLInputElement>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const [warnings, setWarnings] = useState<string[]>([]);
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["schema", wid] });

  const upload = useMutation({
    mutationKey: uploadKey,
    mutationFn: async (files: File[]) => {
      const out: LoadReport[] = [];
      for (const f of files) out.push(...(await api.uploadFile(wid, f)).tables);
      return out;
    },
    onMutate: () => setWarnings([]),
    onSuccess: (r) => setWarnings(r.flatMap((t) => t.warnings.map((w) => `${t.table}: ${w}`))),
    onSettled: refresh,
  });
  const sample = useMutation({ mutationKey: sampleKey, mutationFn: () => api.loadSample(wid), onSettled: refresh });

  const uploading = useIsMutating({ mutationKey: uploadKey }) > 0;
  const loadingSample = useIsMutating({ mutationKey: sampleKey }) > 0;

  const host: ReactNode = (
    <>
      <input
        ref={fileInput}
        type="file"
        accept=".csv,.xlsx"
        multiple
        hidden
        data-testid="data-file-input"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) upload.mutate(files);
        }}
      />
      <ConnectionDialog
        open={connectOpen}
        onClose={() => setConnectOpen(false)}
        sessionId={wid}
        taken={(schema.data?.sources ?? []).map((s) => s.name)}
      />
    </>
  );

  return {
    pickFiles: () => fileInput.current?.click(),
    uploadFiles: (files: File[]) => upload.mutate(files),
    openConnect: () => setConnectOpen(true),
    loadSample: () => sample.mutate(),
    refresh,
    /** The workspace's sources (undefined until loaded). */
    schema: schema.data?.sources,
    uploading,
    loadingSample,
    busy: uploading || loadingSample,
    error: upload.error ?? sample.error,
    warnings,
    host,
  };
}
