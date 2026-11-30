import { lazy, type ComponentType } from "react";
import type { View } from "../state/workspaces";

export type ViewProps = { wid: string; openSettings: () => void };
export type ViewComponents = Record<View, ComponentType<ViewProps>>;

/** Each view loads on first use. Tasks 15–16 swap the remaining v1 stand-ins for the real views. */
export const DEFAULT_VIEWS: ViewComponents = {
  briefing: lazy(() => import("../views/briefing/BriefingView")),
  ask: lazy(() => import("./legacy/AskPlaceholder")),
  board: lazy(() => import("./legacy/BoardPlaceholder")),
};

export const VIEW_ORDER: readonly View[] = ["briefing", "ask", "board"];
export const VIEW_LABEL: Record<View, string> = { briefing: "Briefing", ask: "Ask", board: "Board" };

export const tabId = (v: View) => `view-tab-${v}`;
export const PANEL_ID = "view-panel";
