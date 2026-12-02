"use client";

// Cmd+K (Ctrl+K): type to jump to any page, project, run or deployment.

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Deployment, type Project, type Run } from "@/lib/api";

export interface PaletteEntry { label: string; hint: string; href: string; group: string }

export function CommandPalette({ pages, projects, pid }: { pages: PaletteEntry[]; projects: Project[]; pid: string | null }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const [extra, setExtra] = useState<PaletteEntry[]>([]);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); }
      if (e.key === "Escape") setOpen(false);
    };
    const o = () => setOpen(true);
    window.addEventListener("keydown", h);
    window.addEventListener("ancore-palette", o);
    return () => { window.removeEventListener("keydown", h); window.removeEventListener("ancore-palette", o); };
  }, []);

  useEffect(() => {
    if (!open) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset on open
    setQ(""); setSel(0);
    setTimeout(() => input.current?.focus(), 0);
    if (!pid) return;
    Promise.all([
      api<Run[]>(`/v1/projects/${pid}/runs`).catch(() => [] as Run[]),
      api<Deployment[]>(`/v1/projects/${pid}/deployments`).catch(() => [] as Deployment[]),
    ]).then(([runs, deps]) => setExtra([
      ...runs.slice(0, 40).map((r) => ({ label: `${r.kind} run ${r.id.slice(0, 8)}`, hint: `${r.status} · ${String(r.spec.model ?? r.spec.checkpoint_id ?? "")}`, href: `/runs/${r.id}`, group: "Runs" })),
      ...deps.map((d) => ({ label: d.model, hint: `deployment · ${d.status}`, href: `/projects/${pid}/inference`, group: "Deployments" })),
    ]));
  }, [open, pid]);

  const all = useMemo(() => [
    ...pages,
    ...projects.map((p) => ({ label: p.name, hint: "project", href: `/projects/${p.id}`, group: "Projects" })),
    ...extra,
  ], [pages, projects, extra]);
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = all.filter((e) => words.every((w) => `${e.label} ${e.hint} ${e.group}`.toLowerCase().includes(w))).slice(0, 30);

  function go(e: PaletteEntry | undefined) {
    if (!e) return;
    setOpen(false);
    if (e.href.startsWith("/docs")) window.open(e.href, "_blank");
    else router.push(e.href);
  }

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 px-4 pt-[12vh]" onMouseDown={() => setOpen(false)}>
      <div role="dialog" aria-label="Go to" onMouseDown={(e) => e.stopPropagation()}
        className="w-full max-w-xl overflow-hidden rounded-xl border border-zinc-200 bg-white shadow-2xl dark:border-[#34373f] dark:bg-[#1c1d22]">
        <input ref={input} value={q} placeholder="Go to a page, project, run or model…"
          onChange={(e) => { setQ(e.target.value); setSel(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, shown.length - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
            if (e.key === "Enter") go(shown[sel]);
          }}
          className="w-full border-b border-zinc-200 bg-transparent px-4 py-3.5 text-[15px] outline-none dark:border-[#34373f]" />
        <ul className="max-h-[50vh] overflow-y-auto py-1">
          {shown.length === 0 && <li className="px-4 py-6 text-center text-sm text-zinc-500">Nothing matches. Try a page name like &quot;training&quot; or a run id.</li>}
          {shown.map((e, i) => (
            <li key={`${e.group}:${e.href}:${e.label}`}>
              <button onMouseEnter={() => setSel(i)} onClick={() => go(e)}
                className={`flex w-full items-center gap-3 px-4 py-2 text-left text-sm ${i === sel ? "bg-ember-50 dark:bg-ember-500/10" : ""}`}>
                <span className="w-24 shrink-0 text-xs text-zinc-400">{e.group}</span>
                <span className="min-w-0 flex-1 truncate font-medium">{e.label}</span>
                <span className="max-w-[45%] truncate text-xs text-zinc-500">{e.hint}</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="border-t border-zinc-200 px-4 py-2 text-xs text-zinc-500 dark:border-[#34373f]">↑ ↓ to move · Enter to open · Esc to close</div>
      </div>
    </div>
  );
}
