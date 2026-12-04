"use client";

import { useSyncExternalStore } from "react";

// The console remembers the project you were last in (and the sidebar state), so pages without a
// project in the URL (a run page, the playground) still show the right sidebar.
const KEY = "ancore.project";
const EVENT = "ancore-local";

export function setLocal(key: string, value: string) {
  if (typeof window === "undefined" || localStorage.getItem(key) === value) return;
  localStorage.setItem(key, value);
  window.dispatchEvent(new Event(EVENT));
}

export function rememberProject(id: string) {
  setLocal(KEY, id);
}

function subscribe(cb: () => void) {
  window.addEventListener(EVENT, cb);
  window.addEventListener("storage", cb);
  return () => { window.removeEventListener(EVENT, cb); window.removeEventListener("storage", cb); };
}

/** A localStorage value that re-renders when it changes (null on the server). */
export function useLocal(key: string): string | null {
  return useSyncExternalStore(subscribe, () => localStorage.getItem(key), () => null);
}

export const useLastProject = () => useLocal(KEY);
