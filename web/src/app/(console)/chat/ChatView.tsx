"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { LogoMark } from "@/components/Logo";
import { Markdown } from "@/docs/markdown";
import { getCreds, type Me, type Project } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { useLastProject } from "@/lib/project";

type Role = "system" | "user" | "assistant";
interface Msg { role: Role; content: string; error?: boolean }
interface Chat { id: string; title: string; model: string; messages: Msg[]; updated: number; projectId?: string }
interface ChatModel {
  id: string; kind: "deployment" | "router"; project: string; name: string; base_model: string;
  fine_tuned: boolean; status: "ready" | "offline" | "provisioning" | "failed"; defaults: Record<string, number>;
}

const STORE = "ancore.chats";
const SETTINGS = "ancore.chat.settings";
const LAST_MODEL = "ancore.chat.model";
const SUGGESTIONS = [
  "Write a short story about a lighthouse keeper who finds a message in a bottle.",
  "A baker makes 24 muffins and sells 17. How many are left?",
  "Explain what fine-tuning a language model means, in two sentences.",
  "Give me three names for a coffee shop run by robots.",
];

function load<T>(key: string, fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try { return JSON.parse(localStorage.getItem(key) ?? "null") ?? fallback; } catch { return fallback; }
}
const newId = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36);

/** Qwen-style models think in <think>…</think> first: keep that apart from the answer. */
function splitThinking(text: string): { thinking: string | null; answer: string; thinkingOpen: boolean } {
  const start = text.indexOf("<think>");
  if (start < 0) return { thinking: null, answer: text, thinkingOpen: false };
  const end = text.indexOf("</think>", start);
  if (end < 0) return { thinking: text.slice(start + 7).trim(), answer: text.slice(0, start), thinkingOpen: true };
  return { thinking: text.slice(start + 7, end).trim(), answer: (text.slice(0, start) + text.slice(end + 8)).trim(), thinkingOpen: false };
}

function friendly(status: number, message: string): string {
  if (status === 503) return "This model isn't being served right now. Start serving on the Inference page, then try again.";
  if (status === 402) return "You're out of credit. Add some on the Credits page to keep chatting.";
  if (status === 404) return "That model doesn't exist any more. Pick another one above.";
  if (status === 429) return "Too many requests for this model right now. Wait a moment and try again.";
  return message || `The request failed (${status}).`;
}

async function stream(model: string, messages: Msg[], opts: { temperature: number; maxTokens: number }, signal: AbortSignal,
  onDelta: (t: string) => void): Promise<void> {
  const { url, key } = getCreds();
  let res: Response;
  try {
    res = await fetch(`${url}/v1/chat/completions`, {
      method: "POST", signal,
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
      body: JSON.stringify({
        model, stream: true, temperature: opts.temperature, max_tokens: opts.maxTokens,
        messages: messages.filter((m) => !m.error).map(({ role, content }) => ({ role, content })),
      }),
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") return;
    throw new Error(`Can't reach the API at ${url}.`);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(friendly(res.status, body?.error?.message ?? body?.detail ?? ""));
  }
  const reader = res.body!.getReader();
  const dec = new TextDecoder();
  let buf = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
        let data: { error?: { message?: string }; choices?: { delta?: { content?: string } }[] };
        try { data = JSON.parse(line.slice(6)); } catch { continue; }
        if (data.error) throw new Error(data.error.message ?? "the model stopped with an error");
        const delta = data.choices?.[0]?.delta?.content;
        if (delta) onDelta(delta);
      }
    }
  } catch (e) {
    if ((e as Error).name !== "AbortError") throw e;
  }
}

const DOT: Record<string, string> = { ready: "bg-green-500", offline: "bg-zinc-400", provisioning: "bg-amber-500", failed: "bg-red-500" };
const LABEL: Record<string, string> = { ready: "ready", offline: "not served right now", provisioning: "loading", failed: "failed" };

function ModelPicker({ models, value, onChange }: { models: ChatModel[]; value: string; onChange: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const current = models.find((m) => m.id === value);
  const groups = useMemo(() => {
    const g: Record<string, ChatModel[]> = {};
    for (const m of models) (g[m.project] ??= []).push(m);
    return Object.entries(g);
  }, [models]);
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className="flex items-center gap-2 rounded-lg px-3 py-1.5 text-[15px] font-medium hover:bg-zinc-100 dark:hover:bg-zinc-800">
        {current ? <><span className={`h-2 w-2 rounded-full ${DOT[current.status]}`} />{current.name}<span className="text-sm font-normal text-zinc-400">{current.project}</span></>
          : <span className="text-zinc-500">{models.length ? "Pick a model" : "No models yet"}</span>}
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden className="text-zinc-400"><path d="M3 4.5 6 7.5 9 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>
      </button>
      {open && (
        <div role="listbox" className="absolute left-0 z-30 mt-1 max-h-[60vh] w-[22rem] overflow-y-auto rounded-xl border border-zinc-200 bg-white p-1.5 shadow-lg dark:border-zinc-700 dark:bg-[#1c1d22]">
          {models.length === 0 && (
            <p className="p-3 text-sm text-zinc-500">No deployments yet. Deploy a trained checkpoint from the <b>Models</b> page, or a base model on <b>Inference</b>.</p>
          )}
          {groups.map(([project, ms]) => (
            <div key={project} className="mb-1">
              <div className="px-2.5 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-zinc-400">{project}</div>
              {ms.map((m) => (
                <button key={m.id} role="option" aria-selected={m.id === value} onClick={() => { onChange(m.id); setOpen(false); }}
                  className={`flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800 ${m.id === value ? "bg-zinc-50 dark:bg-zinc-800" : ""}`}>
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${DOT[m.status]}`} />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium">{m.name}
                      <span className="ml-2 rounded bg-zinc-100 px-1.5 py-0.5 text-[10px] font-medium uppercase text-zinc-500 dark:bg-zinc-800">
                        {m.kind === "router" ? "router" : m.fine_tuned ? "fine-tuned" : "base"}
                      </span>
                    </span>
                    <span className="block truncate text-xs text-zinc-500">{m.base_model || "routes between deployments"} · {LABEL[m.status]}</span>
                  </span>
                  {m.id === value && <span className="text-ember-500">✓</span>}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Message({ m, streaming, onCopy }: { m: Msg; streaming: boolean; onCopy: () => void }) {
  const [showThinking, setShowThinking] = useState(false);
  const [copied, setCopied] = useState(false);
  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-zinc-100 px-4 py-2.5 text-[15px] leading-relaxed dark:bg-zinc-800">{m.content}</div>
      </div>
    );
  }
  const { thinking, answer, thinkingOpen } = splitThinking(m.content);
  return (
    <div className="group flex gap-3">
      <div className="mt-1 shrink-0"><LogoMark size={22} /></div>
      <div className="min-w-0 flex-1">
        {thinking !== null && (
          <div className="mb-2">
            <button onClick={() => setShowThinking((v) => !v)} className="text-xs font-medium text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200">
              {thinkingOpen ? "Thinking…" : "Thought for a moment"} {showThinking ? "▾" : "▸"}
            </button>
            {(showThinking || thinkingOpen) && <div className="mt-1 whitespace-pre-wrap border-l-2 border-zinc-200 pl-3 text-sm text-zinc-500 dark:border-zinc-700">{thinking}</div>}
          </div>
        )}
        {m.error ? <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200">{m.content}</p>
          : answer ? <div className="chat-md text-[15px] leading-relaxed [&_p]:my-2 [&_ul]:my-2 [&_ol]:my-2"><Markdown source={answer} /></div>
            : null}
        {streaming && <span className="inline-block h-4 w-2 animate-pulse rounded-sm bg-zinc-400 align-middle" aria-label="writing" />}
        {!streaming && !m.error && answer && (
          <button onClick={() => { onCopy(); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
            className="mt-1 text-xs text-zinc-400 opacity-0 transition hover:text-zinc-700 group-hover:opacity-100 dark:hover:text-zinc-200">
            {copied ? "Copied" : "Copy"}
          </button>
        )}
      </div>
    </div>
  );
}

export default function ChatView() {
  const { data, reload } = useApi<{ serving: boolean; models: ChatModel[] }>("/v1/chat/models", 15000);
  const { data: me } = useApi<Me>("/v1/me");
  const { data: projects } = useApi<Project[]>("/v1/projects");
  const lastProject = useLastProject();
  // Chat is per project: the chats and models of the project you're in (switch projects in the header)
  const project = projects?.find((p) => p.id === lastProject) ?? projects?.[0] ?? null;
  const pid = project?.id ?? null;
  const allModels = data?.models ?? [];
  const models = project ? allModels.filter((m) => m.project === project.name) : [];
  const storeKey = me ? `${STORE}.${me.user_id}` : null;
  const inferenceHref = pid ? `/projects/${pid}/inference` : "/projects";
  const servingOff = data !== null && data !== undefined && !data.serving;
  const [chats, setChats] = useState<Chat[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [model, setModel] = useState("");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [settings, setSettings] = useState({ system: "", temperature: 0.7, maxTokens: 1024 });
  const [sidebar, setSidebar] = useState(true);
  const [renaming, setRenaming] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  // load this person's saved chats (this browser only), once we know who they are and which projects they see.
  // Chats saved before chats were per person and project are given to the project their model belongs to, and
  // only if this person can see that project.
  const loaded = useRef<string | null>(null);
  useEffect(() => {
    if (!storeKey || !projects || loaded.current === storeKey) return;
    /* eslint-disable react-hooks/set-state-in-effect -- reading localStorage after mount */
    const byName = new Map(projects.map((p) => [p.name, p.id]));
    let saved = load<Chat[] | null>(storeKey, null);
    if (saved === null) {
      saved = load<Chat[]>(STORE, [])
        .map((c) => ({ ...c, projectId: c.projectId ?? byName.get(c.model.split("/")[0]) }))
        .filter((c) => c.projectId && projects.some((p) => p.id === c.projectId));
      localStorage.setItem(storeKey, JSON.stringify(saved));
    }
    setChats(saved);
    setSettings((s) => ({ ...s, ...load(SETTINGS, {}) }));
    setModel(load<string>(LAST_MODEL, ""));
    loaded.current = storeKey;
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [storeKey, projects]);
  useEffect(() => {
    if (!storeKey || loaded.current !== storeKey) return;  // not before this person's chats are read
    localStorage.setItem(storeKey, JSON.stringify(chats.slice(0, 300)));
    localStorage.setItem(SETTINGS, JSON.stringify(settings));
  }, [chats, settings, storeKey]);

  const shown = chats.filter((c) => c.projectId === pid);
  // a chat from another project never stays open: start fresh when you switch projects
  const active = shown.find((c) => c.id === activeId) ?? null;
  const firstReady = models.find((m) => m.status === "ready")?.id ?? models[0]?.id ?? "";
  const chosen = active?.model && models.some((m) => m.id === active.model) ? active.model
    : model && models.some((m) => m.id === model) ? model : firstReady;
  const chosenInfo = models.find((m) => m.id === chosen);
  const messages = active?.messages ?? [];

  useEffect(() => { bottom.current?.scrollIntoView({ block: "end" }); }, [messages.length, messages[messages.length - 1]?.content]);

  function pickModel(id: string) {
    setModel(id);
    localStorage.setItem(LAST_MODEL, JSON.stringify(id));
    if (active) setChats((cs) => cs.map((c) => (c.id === active.id ? { ...c, model: id } : c)));
  }
  function newChat() {
    abort.current?.abort();
    setActiveId(null);
    setInput("");
    box.current?.focus();
  }
  function update(id: string, f: (c: Chat) => Chat) {
    setChats((cs) => {
      const next = cs.map((c) => (c.id === id ? f(c) : c));
      return next.sort((a, b) => b.updated - a.updated);
    });
  }

  async function reply(chatId: string, history: Msg[], useModel: string) {
    setBusy(true);
    const ctl = new AbortController();
    abort.current = ctl;
    const withSystem: Msg[] = [...(settings.system.trim() ? [{ role: "system" as const, content: settings.system.trim() }] : []), ...history];
    update(chatId, (c) => ({ ...c, messages: [...history, { role: "assistant", content: "" }], updated: Date.now() }));
    try {
      await stream(useModel, withSystem, settings, ctl.signal, (delta) =>
        update(chatId, (c) => {
          const ms = c.messages.slice();
          const last = ms[ms.length - 1];
          ms[ms.length - 1] = { ...last, content: last.content + delta };
          return { ...c, messages: ms };
        }));
    } catch (e) {
      update(chatId, (c) => {
        const ms = c.messages.slice();
        const last = ms[ms.length - 1];
        ms[ms.length - 1] = last.content ? last : { role: "assistant", content: (e as Error).message, error: true };
        return { ...c, messages: ms };
      });
      reload();
    } finally {
      update(chatId, (c) => {
        const ms = c.messages.slice();
        if (ms.length && ms[ms.length - 1].role === "assistant" && !ms[ms.length - 1].content) ms.pop();  // stopped before a word
        return { ...c, messages: ms, updated: Date.now() };
      });
      setBusy(false);
      abort.current = null;
    }
  }

  function send(text: string) {
    const t = text.trim();
    if (!t || busy || !chosen || servingOff) return;
    setInput("");
    let id = active?.id;
    const history: Msg[] = [...messages.filter((m) => !m.error), { role: "user", content: t }];
    if (!id) {
      id = newId();
      const chat: Chat = { id, title: t.slice(0, 60), model: chosen, messages: history, updated: Date.now(), projectId: pid ?? undefined };
      setChats((cs) => [chat, ...cs]);
      setActiveId(id);
    } else {
      update(id, (c) => ({ ...c, messages: history, model: chosen }));
    }
    void reply(id, history, chosen);
  }

  function regenerate() {
    if (!active || busy) return;
    const ms = active.messages.slice();
    while (ms.length && ms[ms.length - 1].role === "assistant") ms.pop();
    if (ms.length) void reply(active.id, ms, chosen);
  }

  const offline = chosenInfo && chosenInfo.status !== "ready";
  const lastIsAssistant = messages.length > 0 && messages[messages.length - 1].role === "assistant";

  return (
    <div className="flex h-[calc(100vh-4rem)] min-h-0">
      {sidebar && (
        <aside className="hidden w-64 shrink-0 flex-col border-r border-zinc-200 bg-zinc-50/60 p-3 dark:border-[#25272d] dark:bg-[#16171b] md:flex">
          <button onClick={newChat} className="mb-3 flex items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm font-medium hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800">
            <span className="text-lg leading-none">+</span> New chat
          </button>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {project && <div className="px-2 pb-2 text-[11px] font-semibold uppercase tracking-wide text-zinc-400">Chats in {project.name}</div>}
            {shown.length === 0 && <p className="px-2 text-xs text-zinc-500">No chats in this project yet. They&apos;re kept in this browser, per project.</p>}
            {shown.map((c) => (
              <div key={c.id} className={`group flex items-center rounded-lg ${c.id === activeId ? "bg-zinc-200/70 dark:bg-zinc-800" : "hover:bg-zinc-100 dark:hover:bg-zinc-800/60"}`}>
                {renaming === c.id ? (
                  <input autoFocus defaultValue={c.title} className="m-1 w-full rounded border border-zinc-300 bg-white px-2 py-1 text-sm dark:bg-zinc-900"
                    onBlur={(e) => { update(c.id, (x) => ({ ...x, title: e.target.value.trim() || x.title })); setRenaming(null); }}
                    onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setRenaming(null); }} />
                ) : (
                  <button onClick={() => setActiveId(c.id)} onDoubleClick={() => setRenaming(c.id)} title={c.title}
                    className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm">{c.title}</button>
                )}
                <button aria-label="Rename chat" title="Rename" onClick={() => setRenaming(c.id)}
                  className="px-1 text-xs text-zinc-400 opacity-0 hover:text-zinc-700 group-hover:opacity-100">✎</button>
                <button aria-label="Delete chat" title="Delete" onClick={() => {
                  if (!confirm(`Delete "${c.title}"?`)) return;
                  setChats((cs) => cs.filter((x) => x.id !== c.id));
                  if (activeId === c.id) setActiveId(null);
                }} className="px-2 text-xs text-zinc-400 opacity-0 hover:text-red-600 group-hover:opacity-100">✕</button>
              </div>
            ))}
          </div>
        </aside>
      )}

      <section className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2 border-b border-zinc-200 px-4 py-2 dark:border-[#25272d]">
          <button onClick={() => setSidebar((s) => !s)} aria-label="Toggle chat list" className="hidden rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800 md:block">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></svg>
          </button>
          <ModelPicker models={models} value={chosen} onChange={pickModel} />
          <div className="ml-auto flex items-center gap-1">
            <button onClick={newChat} className="rounded-md px-2.5 py-1.5 text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800 md:hidden">New chat</button>
            <button onClick={() => setShowSettings((v) => !v)} aria-expanded={showSettings}
              className="rounded-md px-2.5 py-1.5 text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800">Settings</button>
          </div>
        </div>
        {showSettings && (
          <div className="grid gap-3 border-b border-zinc-200 bg-zinc-50/60 px-6 py-4 text-sm dark:border-[#25272d] dark:bg-[#16171b] md:grid-cols-[2fr_1fr_1fr]">
            <label className="space-y-1"><span className="font-medium">System prompt</span>
              <textarea rows={2} value={settings.system} onChange={(e) => setSettings({ ...settings, system: e.target.value })}
                placeholder="e.g. You are a friendly storyteller." className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 dark:border-zinc-700 dark:bg-zinc-900" />
            </label>
            <label className="space-y-1"><span className="font-medium">Temperature {settings.temperature.toFixed(1)}</span>
              <input type="range" min={0} max={1.5} step={0.1} value={settings.temperature} onChange={(e) => setSettings({ ...settings, temperature: Number(e.target.value) })} className="w-full accent-[#d9541e]" />
              <span className="block text-xs text-zinc-500">lower is more focused, higher more creative</span>
            </label>
            <label className="space-y-1"><span className="font-medium">Max reply length</span>
              <select value={settings.maxTokens} onChange={(e) => setSettings({ ...settings, maxTokens: Number(e.target.value) })}
                className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 dark:border-zinc-700 dark:bg-zinc-900">
                {[256, 512, 1024, 2048, 4096].map((n) => <option key={n} value={n}>{n} tokens</option>)}
              </select>
            </label>
          </div>
        )}

        {servingOff && (
          <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-200 bg-amber-50 px-6 py-3 text-sm text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
            <span className="h-2 w-2 shrink-0 rounded-full bg-amber-500" />
            <span className="flex-1"><b>Serving is off.</b> Your models can&apos;t answer until you start serving them: open <b>Inference</b> and press <b>Start serving</b>. It takes a minute or two to load, then you can chat here.</span>
            <Link href={inferenceHref} className="rounded-lg bg-amber-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-800 dark:bg-amber-200 dark:text-amber-950">Go to Inference</Link>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto">
          {messages.length === 0 ? (
            <div className="mx-auto flex h-full max-w-2xl flex-col items-center justify-center px-6 text-center">
              <LogoMark size={44} />
              <h1 className="mt-4 font-serif text-[32px] leading-tight">What can I help with?</h1>
              <p className="mt-2 text-sm text-zinc-500">
                {chosenInfo ? <>Chatting with <b>{chosenInfo.name}</b>{chosenInfo.fine_tuned ? `, fine-tuned from ${chosenInfo.base_model}` : ""}.</>
                  : models.length ? "Pick a model above."
                  : <>{project ? <><b>{project.name}</b> has no deployed models yet. </> : null}Deploy one on the{" "}
                    <Link href={pid ? `/projects/${pid}/models` : "/projects"} className="text-ember-500 hover:underline">Models page</Link>, or switch project at the top.</>}
              </p>
              <div className="mt-8 grid w-full gap-2 sm:grid-cols-2">
                {SUGGESTIONS.map((s) => (
                  <button key={s} onClick={() => send(s)} disabled={!chosen || busy || servingOff}
                    className="rounded-xl border border-zinc-200 px-4 py-3 text-left text-sm text-zinc-600 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800">{s}</button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6 px-6 py-8">
              {messages.map((m, i) => (
                <Message key={i} m={m} streaming={busy && i === messages.length - 1 && m.role === "assistant"}
                  onCopy={() => navigator.clipboard.writeText(splitThinking(m.content).answer)} />
              ))}
              {!busy && lastIsAssistant && (
                <div className="pl-9"><button onClick={regenerate} className="text-xs text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200">↻ Regenerate</button></div>
              )}
              <div ref={bottom} />
            </div>
          )}
        </div>

        <div className="mx-auto w-full max-w-3xl px-4 pb-5">
          {offline && !servingOff && (
            <p className="mb-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
              {chosenInfo!.name} is {LABEL[chosenInfo!.status]}. {chosenInfo!.status === "offline" ? <>Start serving on the <Link href={inferenceHref} className="underline">Inference</Link> page first.</> : "Try again in a minute."}
            </p>
          )}
          <form onSubmit={(e) => { e.preventDefault(); send(input); }}
            className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-zinc-400 dark:border-zinc-700 dark:bg-zinc-900">
            <textarea ref={box} value={input} rows={1} autoFocus
              onChange={(e) => { setInput(e.target.value); e.target.style.height = "auto"; e.target.style.height = `${Math.min(e.target.scrollHeight, 200)}px`; }}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(input); } }}
              placeholder={servingOff ? "Start serving on the Inference page to chat" : chosenInfo ? `Message ${chosenInfo.name}` : "Pick a model to start"}
              className="max-h-[200px] min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2 text-[15px] outline-none" />
            {busy ? (
              <button type="button" onClick={() => abort.current?.abort()} aria-label="Stop"
                className="flex h-9 w-9 items-center justify-center rounded-full bg-zinc-900 text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900">
                <span className="h-3 w-3 rounded-sm bg-current" />
              </button>
            ) : (
              <button type="submit" disabled={!input.trim() || !chosen || servingOff} aria-label="Send"
                className="flex h-9 w-9 items-center justify-center rounded-full bg-[#d9541e] text-white hover:bg-[#c04815] disabled:bg-zinc-300 dark:disabled:bg-zinc-700">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden><path d="M12 19V5M5 12l7-7 7 7" /></svg>
              </button>
            )}
          </form>
          <p className="mt-2 text-center text-xs text-zinc-400">
            Replies come from your own model and can be wrong. Chats are saved in this browser, per project; each reply uses credit per token.
          </p>
        </div>
      </section>
    </div>
  );
}
