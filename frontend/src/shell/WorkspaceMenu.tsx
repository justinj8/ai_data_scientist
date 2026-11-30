import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Copy, PencilLine, Plus, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../api/client";
import type { Workspace } from "../api/types";
import { useWorkspaceStoreApi } from "../state/workspaces";
import { Button } from "../ui/Button";
import { Menu } from "../ui/Menu";
import { Sheet } from "../ui/Sheet";
import { usePatchWorkspace, WORKSPACES_KEY } from "./workspaceQueries";

const SQUARE = "size-5 shrink-0 rounded-[6px] bg-[linear-gradient(135deg,#0a84ff,#5e5ce6)]";
const ICON = { size: 16, strokeWidth: 1.75 } as const;

export function WorkspaceMenu({ workspace }: { workspace: Workspace | undefined }) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const patch = usePatchWorkspace();
  const [renaming, setRenaming] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set when a menu item moves focus elsewhere, so the closing menu does not pull it back to the trigger.
  const keepFocus = useRef(false);
  const name = workspace?.name ?? "";

  const refreshList = () => qc.invalidateQueries({ queryKey: WORKSPACES_KEY });

  const startRename = () => {
    keepFocus.current = true;
    setRenaming(true);
  };

  const create = async () => {
    try {
      const w = await api.createWorkspace();
      await refreshList();
      store.setActive(w.id);
      startRename();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't create a workspace.");
    }
  };

  const duplicate = async () => {
    if (!workspace) return;
    try {
      const w = await api.duplicateWorkspace(workspace.id);
      await refreshList();
      store.setActive(w.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't duplicate the workspace.");
    }
  };

  const remove = async () => {
    if (!workspace) return;
    const wid = workspace.id;
    setBusy(true);
    setError(null);
    try {
      await api.deleteWorkspace(wid);
      store.remove(wid);
      for (const key of ["schema", "insights", "briefing", "questions", "overview"]) qc.removeQueries({ queryKey: [key, wid] });
      const { workspaces } = await api.listWorkspaces();
      const next = workspaces.find((w) => w.id !== wid) ?? (await api.createWorkspace());
      qc.setQueryData(WORKSPACES_KEY, { workspaces: workspaces.some((w) => w.id === next.id) ? workspaces : [next] });
      store.setActive(next.id);
      setConfirming(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't delete the workspace.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="px-0.5">
      {renaming && workspace ? (
        <div className="flex items-center gap-2 px-2 py-1">
          <span aria-hidden="true" className={SQUARE} />
          <RenameField
            initial={name}
            onDone={(next) => {
              setRenaming(false);
              if (next && next !== name) patch.mutate({ wid: workspace.id, patch: { name: next } });
            }}
          />
        </div>
      ) : (
        <Menu
          align="start"
          onCloseAutoFocus={(e) => {
            if (keepFocus.current) e.preventDefault();
            keepFocus.current = false;
          }}
          items={[
            { label: "New workspace", icon: <Plus {...ICON} />, onSelect: () => void create() },
            { label: "Rename", icon: <PencilLine {...ICON} />, onSelect: startRename, disabled: !workspace },
            { label: "Duplicate", icon: <Copy {...ICON} />, onSelect: () => void duplicate(), disabled: !workspace },
            {
              label: "Delete…",
              icon: <Trash2 {...ICON} />,
              destructive: true,
              disabled: !workspace,
              onSelect: () => {
                setError(null);
                setConfirming(true);
              },
            },
          ]}
        >
          <button
            type="button"
            aria-label={`Workspace menu, ${name}`}
            className="flex w-full min-w-0 items-center gap-2 rounded-[7px] px-2 py-1 text-left font-semibold text-label transition-colors duration-100 hover:bg-black/[0.035] data-[state=open]:bg-black/6 dark:hover:bg-white/[0.06] dark:data-[state=open]:bg-white/10"
          >
            <span aria-hidden="true" className={SQUARE} />
            <span className="min-w-0 flex-1 truncate">{name || " "}</span>
            <ChevronDown size={14} strokeWidth={1.75} className="shrink-0 text-tertiary" />
          </button>
        </Menu>
      )}
      {error && !confirming && (
        <p role="alert" className="px-2.5 pt-1 text-[12px] text-red">
          {error}
        </p>
      )}

      <Sheet
        open={confirming}
        onOpenChange={(o) => !busy && setConfirming(o)}
        title={`Delete “${name}”?`}
        description="Its data connections, questions and board are deleted. This can't be undone."
      >
        {error && (
          <p role="alert" className="t-callout mb-3 text-red">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2 pt-2">
          <Button onClick={() => setConfirming(false)} disabled={busy}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={() => void remove()} disabled={busy}>
            {busy ? "Deleting…" : "Delete"}
          </Button>
        </div>
      </Sheet>
    </div>
  );
}

function RenameField({ initial, onDone }: { initial: string; onDone: (name: string | null) => void }) {
  const [value, setValue] = useState(initial);
  const done = useRef(false);
  const finish = (name: string | null) => {
    if (done.current) return;
    done.current = true;
    onDone(name);
  };
  return (
    <input
      aria-label="Workspace name"
      autoFocus
      value={value}
      maxLength={80}
      onFocus={(e) => e.currentTarget.select()}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish(value.trim() || null);
        if (e.key === "Escape") {
          e.preventDefault();
          finish(null);
        }
      }}
      onBlur={() => finish(value.trim() || null)}
      className="min-w-0 flex-1 rounded-[6px] bg-surface px-1.5 py-0.5 font-semibold text-label shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)] outline-none"
    />
  );
}
