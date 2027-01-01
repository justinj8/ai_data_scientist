import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { Command as Cmdk } from "cmdk";
import { Combine, CornerDownLeft, Cpu, Layers, Search, Sparkles, Table2, Zap, type LucideIcon } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { toast } from "sonner";
import { api, type ExportKind } from "../api/client";
import { useTheme } from "../hooks/useTheme";
import { useInvalidateCombined } from "../shell/combinedQueries";
import { openShortcuts } from "../shell/shortcuts";
import { useDataActions } from "../shell/useDataActions";
import { usePatchWorkspace, useWorkspaces, useWorkspaceModel, WORKSPACES_KEY } from "../shell/workspaceQueries";
import { useWorkspaceStoreApi, type InspectTarget } from "../state/workspaces";
import { refreshFailure } from "../views/combine/describe";
import { buildCommands, filterCommands, type Command, type CommandGroup } from "./commands";
import { onOpenPalette } from "./openPalette";

const ICON: Record<CommandGroup, LucideIcon> = { Ask: Sparkles, Actions: Zap, Workspaces: Layers, Tables: Table2, Combined: Combine, Models: Cpu };
const STROKE = { size: 16, strokeWidth: 1.75 } as const;

/** Commands that put focus somewhere themselves: the composer, a sheet, the inspector, a file picker. */
const MOVES_FOCUS = (cmd: Command) =>
  cmd.group === "Ask" || cmd.group === "Tables" || cmd.group === "Combined" || ["settings", "upload", "connect", "combine"].includes(cmd.id);

function download(url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  a.click();
}

/**
 * The command palette: ⌘K / Ctrl+K opens a Spotlight-style sheet with fuzzy search over actions, workspaces,
 * tables and models, plus "Ask: <typed text>" as the last row. It claims the `openPalette()` seam.
 *
 * It composes cmdk's Command inside a Radix dialog (rather than Command.Dialog) so that a command that moves
 * focus (Ask, Open settings) can stop the dialog from handing focus back to where it was.
 */
export function CommandPalette({
  wid,
  onOpenSettings,
  openOnMount = false,
}: {
  wid: string;
  onOpenSettings: () => void;
  /** Set by PaletteHost when the request that loaded this chunk arrived before the palette existed. */
  openOnMount?: boolean;
}) {
  const store = useWorkspaceStoreApi();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const ranCommand = useRef(false);
  /** Where focus was when the palette opened; Escape hands it back (Radix has no trigger to return to). */
  const returnTo = useRef<Element | null>(null);
  const theme = useTheme();
  const data = useDataActions(wid);
  const workspaces = useWorkspaces();
  const models = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 60_000 });
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid) });
  const invalidateCombined = useInvalidateCombined(wid);
  const { model } = useWorkspaceModel(wid);
  const patch = usePatchWorkspace();

  useEffect(() => {
    const show = () => {
      setQuery("");
      ranCommand.current = false;
      returnTo.current = document.activeElement;
      setOpen(true);
    };
    if (openOnMount) show();
    return onOpenPalette(show);
    // openOnMount only matters for the first mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const commands = useMemo(() => {
    // The `combined` source's views are the datasets, listed by their own names below.
    const tables: InspectTarget[] = (data.schema ?? []).flatMap((s) =>
      s.status === "ok" && s.kind !== "combined" ? s.tables.map((t) => ({ source: s.name, table: t.name })) : [],
    );
    const exportAs = (kind: ExportKind) => () => {
      download(api.exportUrl(wid, kind));
      toast(kind === "notebook" ? "Exporting notebook" : "Exporting report");
    };
    return buildCommands({
      workspaces: workspaces.data ?? [],
      activeId: wid,
      tables,
      datasets: datasets.data?.datasets ?? [],
      models: (models.data?.choices ?? []).map((c) => ({ key: c.key, label: c.label, available: c.available })),
      currentModel: model,
      actions: {
        newWorkspace: () => {
          api
            .createWorkspace()
            .then(async (w) => {
              await qc.invalidateQueries({ queryKey: WORKSPACES_KEY });
              store.setActive(w.id);
              toast("Created a new workspace");
            })
            .catch(() => toast.error("Couldn't create a workspace."));
        },
        upload: data.pickFiles,
        connect: data.canConnect ? data.openConnect : undefined,
        sample: data.loadSample,
        regenerate: () => {
          store.dispatch(wid, { type: "view", view: "briefing" });
          api
            .regenerateBriefing(wid)
            .then(() => {
              void qc.invalidateQueries({ queryKey: ["briefing", wid] });
              toast("Regenerating the briefing");
            })
            .catch(() => toast.error("Couldn't regenerate the briefing."));
        },
        exportNotebook: exportAs("notebook"),
        exportReport: exportAs("report"),
        exportReportHtml: exportAs("report-html"),
        toggleTheme: theme.toggle,
        openSettings: onOpenSettings,
        showShortcuts: openShortcuts,
        switchWorkspace: (id) => store.setActive(id),
        openTable: (target) => store.dispatch(wid, { type: "inspect", target }),
        combine: () => data.combine(),
        openDataMap: () => store.dispatch(wid, { type: "view", view: "data" }),
        openContext: () => store.dispatch(wid, { type: "view", view: "context" }),
        openDashboard: () => store.dispatch(wid, { type: "view", view: "dashboard" }),
        refreshSnapshots: () => {
          api
            .refreshSnapshots(wid)
            .then((out) => {
              invalidateCombined();
              const failed = refreshFailure(out.datasets);
              if (failed) toast.error(failed);
              else toast("Refreshed all snapshots");
            })
            .catch((e: Error) => toast.error(`Couldn't refresh: ${e.message}`));
        },
        useModel: (key) => {
          const previous = model;
          const label = models.data?.choices.find((c) => c.key === key)?.label ?? key;
          patch.mutate({ wid, patch: { model_key: key } });
          // Patch directly: a guarded setter from this render would still see the old model and do nothing.
          toast(`Using ${label}`, {
            action: { label: "Undo", onClick: () => patch.mutate({ wid, patch: { model_key: previous } }) },
          });
        },
      },
    });
  }, [data, workspaces.data, models.data, datasets.data, invalidateCombined, model, patch, wid, qc, store, theme.toggle, onOpenSettings]);

  const ask = (question: string) => {
    store.dispatch(wid, { type: "queue-ask", text: question });
    store.dispatch(wid, { type: "view", view: "ask" });
  };
  const results = useMemo(() => filterCommands(commands, query, ask), [commands, query]); // eslint-disable-line react-hooks/exhaustive-deps

  // Close first, so what the command opens (the inspector, a sheet, the composer) is not behind a modal.
  // A command that ran moves focus on its own (the composer, a sheet), so the dialog must not pull it back.
  const run = (cmd: Command) => {
    ranCommand.current = true;
    flushSync(() => setOpen(false));
    cmd.run();
    // The rest leave focus alone: hand it back to where the palette opened, or the active tab if that is gone.
    if (!MOVES_FOCUS(cmd)) {
      setTimeout(() => {
        const origin = returnTo.current;
        const target = origin instanceof HTMLElement && origin.isConnected && origin !== document.body
          ? origin
          : document.querySelector<HTMLElement>("[role='tab'][aria-selected='true']");
        target?.focus();
      }, 0);
    }
  };

  return (
    <>
      {data.host}
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[60] bg-[var(--backdrop)]" style={{ animation: "ui-fade-in 160ms ease-out" }} />
          <Dialog.Content
            aria-describedby={undefined}
            onCloseAutoFocus={(e) => {
              e.preventDefault();
              // After a command, run() decides where focus goes; after Escape it returns to the opener.
              if (!ranCommand.current && returnTo.current instanceof HTMLElement) returnTo.current.focus();
            }}
            className="material hairline shadow-float fixed top-[14vh] left-1/2 z-[61] w-[min(620px,92vw)] -translate-x-1/2 overflow-hidden rounded-[18px] text-label outline-none"
            style={{ animation: "ui-pop-in 160ms cubic-bezier(0.2, 0.9, 0.3, 1)" }}
          >
            <Dialog.Title className="sr-only">Command palette</Dialog.Title>
            <Cmdk label="Search commands" shouldFilter={false} loop>
              <div className="flex items-center gap-3 border-b border-separator px-[18px] py-[14px]">
                <Search {...STROKE} aria-hidden="true" className="shrink-0 text-tertiary" />
                <Cmdk.Input
                  value={query}
                  onValueChange={setQuery}
                  placeholder="Search or ask anything"
                  className="min-w-0 flex-1 bg-transparent text-[17px] leading-[24px] text-label outline-none placeholder:text-tertiary"
                />
              </div>
              <Cmdk.List className="max-h-[min(380px,52vh)] overflow-y-auto p-2" aria-label="Commands">
                {results.length === 0 && <p className="px-3 py-6 text-center text-[14px] text-tertiary">Nothing to run yet. Type a question to ask it.</p>}
                {results.map((cmd, i) => {
                  const Icon = ICON[cmd.group];
                  const heading = i === 0 || results[i - 1].group !== cmd.group;
                  return (
                    <Fragment key={cmd.id}>
                      {heading && (
                        <div role="presentation" className="px-3 pt-2 pb-1 text-[12px] leading-4 font-medium text-tertiary">
                          {cmd.group}
                        </div>
                      )}
                      <Cmdk.Item
                        value={cmd.id}
                        onSelect={() => run(cmd)}
                        className="group flex cursor-default items-center gap-3 rounded-[10px] px-3 py-2 text-[15px] leading-[22px] select-none data-[selected=true]:bg-accent data-[selected=true]:text-white"
                      >
                        <Icon {...STROKE} aria-hidden="true" className="shrink-0 text-tertiary group-data-[selected=true]:text-white/80" />
                        <span className="min-w-0 flex-1 truncate">
                          {cmd.title}
                          {cmd.subtitle && " "}
                          {cmd.subtitle && (
                            <span className="ml-1 text-[13px] text-tertiary group-data-[selected=true]:text-white/80">{cmd.subtitle}</span>
                          )}
                        </span>
                        <CornerDownLeft size={14} strokeWidth={1.75} aria-hidden="true" className="hidden shrink-0 text-white/80 group-data-[selected=true]:block" />
                      </Cmdk.Item>
                    </Fragment>
                  );
                })}
              </Cmdk.List>
            </Cmdk>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
