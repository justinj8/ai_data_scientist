import { useQuery } from "@tanstack/react-query";
import { useMemo, useSyncExternalStore } from "react";
import { api } from "./client";
import type { ModelChoice, Provider } from "./types";

/** `{public: true}` on the hosted demo. Fetched once, before the shell renders; a failed fetch shows the load error with Retry. */
export function useAppConfig() {
  return useQuery({ queryKey: ["config"], queryFn: () => api.getConfig(), staleTime: Infinity });
}

export function useIsPublic(): boolean {
  return useAppConfig().data?.public === true;
}

/** True where the server runs the built-in, read-only sample database (the hosted demo). */
export function useHasSampleDatabase(): boolean {
  return useAppConfig().data?.demo_db === true;
}

const KEY = "adsci.modelKey";
const listeners = new Set<() => void>();

export type StoredModelKey = { provider: Provider; key: string; models: ModelChoice[] };

function readRaw(): string | null {
  try {
    return sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

function parse(raw: string | null): StoredModelKey | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    if (typeof v?.provider !== "string" || typeof v?.key !== "string") return null;
    return { provider: v.provider, key: v.key, models: Array.isArray(v.models) ? v.models : [] };
  } catch {
    return null;
  }
}

/** The visitor's own key lives in this tab's sessionStorage only, with the models it unlocked (so no re-check on load). */
export function getModelKey(): StoredModelKey | null {
  return parse(readRaw());
}

export function setModelKey(provider: Provider, key: string, models: ModelChoice[] = []): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ provider, key, models }));
  } catch {
    /* storage blocked: the key just isn't kept */
  }
  listeners.forEach((fn) => fn());
}

export function clearModelKey(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    /* nothing to clear */
  }
  listeners.forEach((fn) => fn());
}

const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => void listeners.delete(fn);
};

/** The stored key, re-rendering when it is set or cleared. */
export function useModelKey(): StoredModelKey | null {
  const raw = useSyncExternalStore(subscribe, readRaw, () => null);
  return useMemo(() => parse(raw), [raw]);
}
