import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useWorkspaceStoreApi } from "../state/workspaces";
import { SectionHeader, SidebarItem } from "./SidebarItem";

/** Board items by title; choosing one opens the Board scrolled to that card. */
export function PinnedSection({ wid, onNavigate }: { wid: string; onNavigate?: () => void }) {
  const store = useWorkspaceStoreApi();
  const insights = useQuery({ queryKey: ["insights", wid], queryFn: () => api.getInsights(wid) });
  const items = insights.data?.insights ?? [];

  return (
    <section aria-labelledby="sidebar-pinned">
      <SectionHeader id="sidebar-pinned">Pinned</SectionHeader>
      {items.length === 0 ? (
        !insights.isLoading && <p className="px-2.5 py-1 text-[12px] leading-4 text-tertiary">Pinned answers appear here.</p>
      ) : (
        <ul className="mt-0.5">
          {items.map((ins) => (
            <li key={ins.id}>
              <SidebarItem
                title={ins.title}
                onClick={() => {
                  store.dispatch(wid, { type: "view", view: "board" });
                  store.dispatch(wid, { type: "focus", insightId: ins.id });
                  onNavigate?.();
                }}
              >
                {ins.title}
              </SidebarItem>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
