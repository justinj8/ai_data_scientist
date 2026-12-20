import { useWorkspaceStore, useWorkspaceStoreApi } from "../state/workspaces";
import { DataSection } from "./DataSection";
import { PinnedSection } from "./PinnedSection";
import { SectionHeader, SidebarItem } from "./SidebarItem";
import { WorkspaceMenu } from "./WorkspaceMenu";
import { ApolloSignature } from "../ui/BrandMark";
import { useWorkspaces } from "./workspaceQueries";

/** The floating glass column: switcher, workspaces, data and pinned items. */
export function Sidebar({ onNavigate, className = "" }: { onNavigate?: () => void; className?: string }) {
  const store = useWorkspaceStoreApi();
  const activeId = useWorkspaceStore((s) => s.activeId);
  const workspaces = useWorkspaces();
  const list = workspaces.data ?? [];
  const active = list.find((w) => w.id === activeId);

  return (
    <nav
      aria-label="Sidebar"
      className={`glass flex h-full min-h-0 flex-col gap-5 overflow-y-auto rounded-[var(--r-pane)] px-[10px] py-4 text-[13px] leading-[18px] ${className}`}
    >
      <WorkspaceMenu workspace={active} />

      <section aria-labelledby="sidebar-workspaces">
        <SectionHeader id="sidebar-workspaces">Workspaces</SectionHeader>
        <ul className="mt-0.5">
          {list.map((w) => (
            <li key={w.id}>
              <SidebarItem
                active={w.id === activeId}
                onClick={() => {
                  store.setActive(w.id);
                  onNavigate?.();
                }}
              >
                {w.name}
              </SidebarItem>
            </li>
          ))}
        </ul>
      </section>

      {activeId && <DataSection key={`data-${activeId}`} wid={activeId} onNavigate={onNavigate} />}
      {activeId && <PinnedSection key={`pinned-${activeId}`} wid={activeId} onNavigate={onNavigate} />}

      <ApolloSignature />
    </nav>
  );
}
