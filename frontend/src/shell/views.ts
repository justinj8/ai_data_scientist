import { lazy, type ComponentType } from "react";
import type { View } from "../state/workspaces";

export type ViewProps = { wid: string; openSettings: () => void };
export type ViewComponents = Record<View, ComponentType<ViewProps>>;

/** Each view loads on first use. */
export const DEFAULT_VIEWS: ViewComponents = {
  briefing: lazy(() => import("../views/briefing/BriefingView")),
  ask: lazy(() => import("../views/ask/AskView")),
  board: lazy(() => import("../views/board/BoardView")),
};

export const VIEW_ORDER: readonly View[] = ["briefing", "ask", "board"];
export const VIEW_LABEL: Record<View, string> = { briefing: "Briefing", ask: "Ask", board: "Board" };

export const tabId = (v: View) => `view-tab-${v}`;
export const PANEL_ID = "view-panel";
