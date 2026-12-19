import { PanelLeft, Settings } from "lucide-react";
import { LayoutGroup, motion } from "motion/react";
import { useId, useRef, type KeyboardEvent } from "react";
import { ModelPicker } from "../features/chat/ModelPicker";
import type { View } from "../state/workspaces";
import { IconButton } from "../ui/IconButton";
import { useReducedMotionSafe } from "../ui/motion";
import { PANEL_ID, tabId, VIEW_LABEL, VIEW_ORDER } from "./views";
import { useWorkspaceModel } from "./workspaceQueries";

export function Toolbar({
  wid,
  view,
  onView,
  shortcutKey,
  narrow,
  onShowSidebar,
  onOpenSettings,
}: {
  wid: string | null;
  view: View;
  onView: (v: View) => void;
  /** "Meta" on Mac, "Control" elsewhere; announced through aria-keyshortcuts. */
  shortcutKey: "Meta" | "Control";
  narrow: boolean;
  onShowSidebar: () => void;
  onOpenSettings: () => void;
}) {
  const tabs = useRef<Partial<Record<View, HTMLButtonElement | null>>>({});
  const { model, setModel } = useWorkspaceModel(wid);
  const { transition } = useReducedMotionSafe();
  const group = useId();

  const move = (e: KeyboardEvent) => {
    const i = VIEW_ORDER.indexOf(view);
    const n = VIEW_ORDER.length;
    const next =
      e.key === "ArrowRight" ? VIEW_ORDER[(i + 1) % n]
      : e.key === "ArrowLeft" ? VIEW_ORDER[(i - 1 + n) % n]
      : e.key === "Home" ? VIEW_ORDER[0]
      : e.key === "End" ? VIEW_ORDER[n - 1]
      : null;
    if (!next) return;
    e.preventDefault();
    onView(next);
    tabs.current[next]?.focus();
  };

  return (
    <header className="flex min-w-0 items-center gap-4 px-[22px] pt-3 pb-2 text-[13px] text-secondary max-[560px]:gap-2 max-[560px]:px-3">
      {narrow && (
        <IconButton label="Show sidebar" onClick={onShowSidebar} className="glass -ml-1 h-8 w-8 shrink-0 rounded-full">
          <PanelLeft size={17} strokeWidth={1.75} />
        </IconButton>
      )}
      <LayoutGroup id={group}>
      <div
        role="tablist"
        aria-label="Views"
        // On a narrow screen the pill scrolls sideways inside itself rather than widening the page.
        className="glass flex min-w-0 items-center gap-0.5 overflow-x-auto rounded-full p-[3px] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        onKeyDown={move}
      >
        {VIEW_ORDER.map((v, i) => {
          const selected = v === view;
          return (
            <button
              key={v}
              ref={(el) => {
                tabs.current[v] = el;
              }}
              type="button"
              role="tab"
              id={tabId(v)}
              aria-selected={selected}
              aria-controls={PANEL_ID}
              aria-keyshortcuts={`${shortcutKey}+${i + 1}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onView(v)}
              className={`relative shrink-0 rounded-full px-3.5 py-[5px] transition-colors max-[560px]:px-2.5 duration-150 ${selected ? "font-medium text-label" : "text-secondary hover:text-label"}`}
            >
              {/* The selection is one pill that glides to the tab you pick. */}
              {selected && (
                <motion.span
                  layoutId="view-tab"
                  transition={transition}
                  aria-hidden="true"
                  className="absolute inset-0 rounded-full bg-white/85 shadow-[0_0_0_0.5px_rgba(255,255,255,0.6),0_1px_4px_rgba(14,36,66,0.16)] dark:bg-white/[0.16] dark:shadow-[inset_0_0.5px_0_rgba(255,255,255,0.2),0_1px_4px_rgba(0,0,0,0.45)]"
                />
              )}
              {/* The hidden bold copy reserves width so the row never shifts when the weight changes. */}
              <span className="relative inline-grid">
                <span className="col-start-1 row-start-1">{VIEW_LABEL[v]}</span>
                <span aria-hidden="true" className="invisible col-start-1 row-start-1 font-medium">
                  {VIEW_LABEL[v]}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      </LayoutGroup>
      <div className="glass ml-auto flex shrink-0 items-center gap-0.5 rounded-full py-[3px] pr-[3px] pl-2">
        <ModelPicker value={model} onChange={setModel} onOpenSettings={onOpenSettings} />
        <IconButton label="Settings" onClick={onOpenSettings} className="h-7 w-7 rounded-full">
          <Settings size={16} strokeWidth={1.75} />
        </IconButton>
      </div>
    </header>
  );
}
