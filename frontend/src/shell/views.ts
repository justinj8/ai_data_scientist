import type { ComponentType } from "react";
import { lazyRetry } from "../ui/lazyRetry";
import type { View } from "../state/workspaces";

export type ViewProps = { wid: string; openSettings: () => void };
export type ViewComponents = Record<View, ComponentType<ViewProps>>;

const VIEW_FAILED = { message: "Couldn't load this view.", reload: true };

/** Each view loads on first use. */
export const DEFAULT_VIEWS: ViewComponents = {
  briefing: lazyRetry(() => import("../views/briefing/BriefingView"), VIEW_FAILED),
  dashboard: lazyRetry(() => import("../views/dashboard/DashboardView"), VIEW_FAILED),
  ask: lazyRetry(() => import("../views/ask/AskView"), VIEW_FAILED),
  board: lazyRetry(() => import("../views/board/BoardView"), VIEW_FAILED),
  data: lazyRetry(() => import("../views/data/DataMapView"), VIEW_FAILED),
  context: lazyRetry(() => import("../views/context/ContextView"), VIEW_FAILED),
};

export const VIEW_ORDER: readonly View[] = ["briefing", "dashboard", "ask", "board", "data", "context"];
export const VIEW_LABEL: Record<View, string> = {
  briefing: "Briefing",
  dashboard: "Dashboard",
  ask: "Ask",
  board: "Board",
  data: "Data",
  context: "Context",
};

export const tabId = (v: View) => `view-tab-${v}`;
export const PANEL_ID = "view-panel";
