import { PanelLeft, Settings } from "lucide-react";
import { useRef, type KeyboardEvent } from "react";
import { ModelPicker } from "../features/chat/ModelPicker";
import type { View } from "../state/workspaces";
import { IconButton } from "../ui/IconButton";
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
    <header className="flex items-center gap-5 px-[26px] py-[14px] text-[13px] text-secondary">
      {narrow && (
        <IconButton label="Show sidebar" onClick={onShowSidebar} className="-ml-2 h-7 w-7">
          <PanelLeft size={17} strokeWidth={1.75} />
        </IconButton>
      )}
      <div role="tablist" aria-label="Views" className="flex items-center gap-[22px]" onKeyDown={move}>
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
              className={`rounded-[6px] py-1 transition-colors duration-150 ${selected ? "font-medium text-label" : "text-secondary hover:text-label"}`}
            >
              {/* The hidden bold copy reserves width so the row never shifts when the weight changes. */}
              <span className="inline-grid">
                <span className="col-start-1 row-start-1">{VIEW_LABEL[v]}</span>
                <span aria-hidden="true" className="invisible col-start-1 row-start-1 font-medium">
                  {VIEW_LABEL[v]}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      <div className="ml-auto flex items-center gap-1">
        <ModelPicker value={model} onChange={setModel} onOpenSettings={onOpenSettings} />
        <IconButton label="Settings" onClick={onOpenSettings} className="h-7 w-7">
          <Settings size={16} strokeWidth={1.75} />
        </IconButton>
      </div>
    </header>
  );
}
