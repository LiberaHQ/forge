"use client";

// One poll of /v1/activity shared by the header tray, the toasts and the overview: what's running across your
// projects, and a heads-up the moment something finishes or fails, whichever page you're on.

import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api, getCreds } from "@/lib/api";
import { ago } from "@/components/ui";
import { useLocal } from "@/lib/project";

export interface ActivityItem {
  id: string; type: "run" | "workflow" | "deployment" | "serving" | "deposit"; title: string; detail: string;
  status: string; active: boolean; project_id: string | null; project: string | null; href: string;
  started_at: string | null; finished_at: string | null; error: string | null;
}
interface Activity { items: ActivityItem[]; active: number; serving: string }

let state: Activity = { items: [], active: 0, serving: "off" };
let started = false;
const subs = new Set<() => void>();
const changes = new Set<(before: Activity, after: Activity) => void>();

async function poll() {
  if (!getCreds().key) return;
  try {
    const next = await api<Activity>("/v1/activity");
    const before = state;
    state = next;
    changes.forEach((f) => f(before, next));
    subs.forEach((f) => f());
  } catch { /* the page's own requests report connection problems */ }
}

function subscribe(f: () => void) {
  subs.add(f);
  if (!started) {
    started = true;
    poll();
    setInterval(() => { if (document.visibilityState === "visible") poll(); }, 8000);
  }
  return () => { subs.delete(f); };
}

const EMPTY: Activity = { items: [], active: 0, serving: "off" };
export function useActivity(): Activity {
  return useSyncExternalStore(subscribe, () => state, () => EMPTY);
}

/** The header button: a count of what's running, and the list. */
export function ActivityTray() {
  const a = useActivity();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const failed = a.items.filter((i) => i.status === "failed").length;
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} title="Activity: what's running and what just finished"
        className="flex h-9 items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 text-sm hover:bg-zinc-50 dark:border-[#34373f] dark:bg-[#22242a] dark:hover:bg-[#2a2d35]">
        {a.active > 0
          ? <span className="h-2 w-2 animate-pulse rounded-full bg-blue-500" />
          : <span className={`h-2 w-2 rounded-full ${failed ? "bg-red-500" : "bg-zinc-300 dark:bg-zinc-600"}`} />}
        <span className="hidden sm:inline">{a.active > 0 ? `${a.active} running` : "Activity"}</span>
        {a.active > 0 && <span className="sm:hidden">{a.active}</span>}
      </button>
      {open && (
        <div className="absolute right-0 top-11 z-30 w-96 max-w-[90vw] rounded-xl border border-zinc-200 bg-white p-2 shadow-lg dark:border-[#34373f] dark:bg-[#1c1d22]">
          <div className="px-2 pb-1 pt-1 text-xs font-semibold uppercase text-zinc-500">Activity</div>
          {a.items.length === 0 ? (
            <p className="px-2 py-4 text-sm text-zinc-500">Nothing running. Training, evals, deploys, serving and deposits show here while they work, and for 2 hours after.</p>
          ) : (
            <ul className="max-h-[60vh] divide-y divide-zinc-100 overflow-y-auto px-2 dark:divide-zinc-800">
              {a.items.map((i) => <ActivityRow key={i.id} item={i} onClick={() => setOpen(false)} />)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

interface Toast { id: string; text: string; tone: "ok" | "bad"; href: string; error: string | null }

const DONE: Record<string, { text: (i: ActivityItem) => string; tone: "ok" | "bad" }> = {
  succeeded: { text: (i) => `${i.title} finished`, tone: "ok" },
  ready: { text: (i) => `${i.title} is ready`, tone: "ok" },
  failed: { text: (i) => `${i.title} failed`, tone: "bad" },
  cancelled: { text: (i) => `${i.title} was stopped`, tone: "bad" },
};

/** A heads-up in the corner when something you were waiting on finishes, fails, or serving comes up. */
export function Toasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  useEffect(() => {
    const f = (before: Activity, after: Activity) => {
      const was = new Map(before.items.map((i) => [i.id, i]));
      const out: Toast[] = [];
      for (const i of after.items) {
        const prev = was.get(i.id);
        if (prev?.active && !i.active && DONE[i.status]) {
          const d = DONE[i.status];
          out.push({ id: `${i.id}:${i.status}`, text: d.text(i), tone: d.tone, href: i.href, error: i.error });
        }
      }
      // items that disappeared: a deployment that finished loading, serving that came up
      for (const prev of before.items) {
        if (!prev.active || after.items.some((i) => i.id === prev.id)) continue;
        // gone from the list only means "ready" while serving is on; when you stop or cancel serving, models
        // leave the list too, and you did that yourself, so there's nothing to tell you
        const up = after.serving === "serving";
        if (prev.type === "deployment" && up) out.push({ id: `${prev.id}:ready`, text: `${prev.title} is ready`, tone: "ok", href: prev.href, error: null });
        if (prev.type === "serving" && up) out.push({ id: "serving:on", text: "Serving is on: your models can answer", tone: "ok", href: prev.href, error: null });
        if (prev.type === "deposit") out.push({ id: `${prev.id}:done`, text: "Your deposit was confirmed", tone: "ok", href: "/credits", error: null });
      }
      if (out.length) setToasts((t) => [...t.filter((x) => !out.some((o) => o.id === x.id)), ...out].slice(-4));
    };
    changes.add(f);
    return () => { changes.delete(f); };
  }, []);
  useEffect(() => {
    if (!toasts.length) return;
    const t = setTimeout(() => setToasts((x) => x.slice(1)), 12000);
    return () => clearTimeout(t);
  }, [toasts]);
  if (!toasts.length) return null;
  const remembered = typeof window !== "undefined" ? localStorage.getItem("ancore.project") : null;
  return (
    <div className="fixed bottom-5 right-5 z-50 flex w-80 flex-col gap-2" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`rounded-xl border px-4 py-3 text-sm shadow-lg ${t.tone === "ok"
          ? "border-green-200 bg-white text-zinc-900 dark:border-green-500/30 dark:bg-[#1c1d22] dark:text-zinc-100"
          : "border-red-200 bg-white text-zinc-900 dark:border-red-500/30 dark:bg-[#1c1d22] dark:text-zinc-100"}`}>
          <div className="flex items-start gap-2">
            <span className={t.tone === "ok" ? "text-green-600" : "text-red-600"}>{t.tone === "ok" ? "✓" : "✕"}</span>
            <div className="min-w-0 flex-1">
              <div className="font-medium">{t.text}</div>
              {t.error && <div className="mt-0.5 line-clamp-2 text-xs text-zinc-500">{t.error}</div>}
              <Link href={t.href === "inference" ? (remembered ? `/projects/${remembered}/inference` : "/projects") : t.href}
                className="mt-1 inline-block text-xs font-medium text-ember-500 hover:underline"
                onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}>
                {t.tone === "bad" ? "See what happened" : "Open"}
              </Link>
            </div>
            <button aria-label="Dismiss" className="text-zinc-400 hover:text-zinc-700" onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}>✕</button>
          </div>
        </div>
      ))}
    </div>
  );
}

const DOT: Record<string, string> = {
  running: "bg-blue-500 animate-pulse", provisioning: "bg-amber-500 animate-pulse", queued: "bg-zinc-400",
  starting: "bg-amber-500 animate-pulse", stopping: "bg-zinc-400 animate-pulse", waiting: "bg-amber-500", pending: "bg-amber-500 animate-pulse",
  succeeded: "bg-green-600", ready: "bg-green-600", failed: "bg-red-600", cancelled: "bg-zinc-400",
};

export function ActivityRow({ item, onClick }: { item: ActivityItem; onClick?: () => void }) {
  const remembered = useLocal("ancore.project");
  const href = item.href === "inference" ? (remembered ? `/projects/${remembered}/inference` : "/projects") : item.href;
  return (
    <li>
      <Link href={href} onClick={onClick} className="flex items-start gap-3 py-2.5 hover:opacity-80">
        <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${DOT[item.status] ?? "bg-zinc-400"}`} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium">{item.title}</span>
          <span className="block truncate text-xs text-zinc-500">
            {item.status}{item.project ? ` · ${item.project}` : ""}{item.detail ? ` · ${item.detail}` : ""}
            {!item.active && item.finished_at ? ` · ${ago(item.finished_at)}` : ""}
          </span>
          {item.status === "failed" && item.error && <span className="block truncate text-xs text-red-600">{item.error}</span>}
        </span>
      </Link>
    </li>
  );
}
