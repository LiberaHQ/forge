"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

export function CodeBlock({ code, lang }: { code: string; lang: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="group relative my-5 overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950">
      <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-1.5 text-xs text-zinc-400">
        <span className="font-mono">{lang || "text"}</span>
        <button onClick={() => { navigator.clipboard.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
          className="rounded px-2 py-0.5 hover:bg-zinc-800 hover:text-zinc-100">{copied ? "Copied" : "Copy"}</button>
      </div>
      <pre className="overflow-x-auto p-4 font-mono text-[13px] leading-6 text-zinc-100"><code>{code}</code></pre>
    </div>
  );
}

export function Toc({ items }: { items: { level: number; text: string; id: string }[] }) {
  const [active, setActive] = useState<string | null>(items[0]?.id ?? null);
  useEffect(() => {
    const obs = new IntersectionObserver((entries) => {
      const vis = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (vis[0]) setActive(vis[0].target.id);
    }, { rootMargin: "-80px 0px -70% 0px" });
    items.forEach((it) => { const el = document.getElementById(it.id); if (el) obs.observe(el); });
    return () => obs.disconnect();
  }, [items]);
  if (items.length === 0) return null;
  return (
    <nav className="text-[13px]">
      <div className="mb-3 font-semibold text-zinc-900">On this page</div>
      <ul className="space-y-2 border-l border-zinc-200">
        {items.map((it) => (
          <li key={it.id} style={{ paddingLeft: it.level === 3 ? 24 : 12 }}>
            <a href={`#${it.id}`} className={`-ml-px block border-l pl-3 transition ${active === it.id
              ? "border-ember-500 font-medium text-ember-600" : "border-transparent text-zinc-500 hover:text-zinc-900"}`}
              style={{ marginLeft: it.level === 3 ? -24 : -12 }}>{it.text}</a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export interface SearchItem { slug: string; title: string; group: string; text: string }

export function Search({ items }: { items: SearchItem[] }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen(true); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => { if (open) setTimeout(() => input.current?.focus(), 0); }, [open]);
  const hits = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return items.slice(0, 8).map((it) => ({ it, snippet: "" }));
    return items
      .map((it) => {
        const hay = `${it.title} ${it.text}`.toLowerCase();
        const score = words.reduce((a, w) => a + (it.title.toLowerCase().includes(w) ? 5 : 0) + (hay.includes(w) ? 1 : -100), 0);
        const at = hay.indexOf(words[0]);
        const snippet = at >= 0 ? it.text.slice(Math.max(0, at - 40), at + 90).replace(/[#`*|>]/g, "") : "";
        return { it, score, snippet };
      })
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 10);
  }, [q, items]);
  return (
    <>
      <button onClick={() => setOpen(true)}
        className="flex w-full max-w-sm items-center gap-2 rounded-xl border border-zinc-200 bg-white px-3 py-1.5 text-left text-sm text-zinc-400 hover:border-zinc-300">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" /></svg>
        <span className="flex-1">Search docs…</span>
        <kbd className="rounded border border-zinc-200 px-1.5 font-mono text-[11px]">⌘K</kbd>
      </button>
      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center bg-zinc-900/30 px-4 pt-24 backdrop-blur-sm" onClick={() => setOpen(false)}>
          <div className="w-full max-w-xl overflow-hidden rounded-2xl border border-zinc-200 bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the docs"
              className="w-full border-b border-zinc-200 px-5 py-4 text-[15px] outline-none" />
            <ul className="max-h-96 overflow-y-auto p-2">
              {hits.length === 0 && <li className="px-3 py-6 text-center text-sm text-zinc-500">No results for “{q}”</li>}
              {hits.map(({ it, snippet }) => (
                <li key={it.slug}>
                  <Link href={`/docs/${it.slug}`} onClick={() => setOpen(false)} className="block rounded-lg px-3 py-2 hover:bg-zinc-50">
                    <div className="text-[11px] uppercase tracking-wide text-zinc-400">{it.group}</div>
                    <div className="font-medium text-zinc-900">{it.title}</div>
                    {snippet && <div className="truncate text-sm text-zinc-500">…{snippet}…</div>}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </>
  );
}
