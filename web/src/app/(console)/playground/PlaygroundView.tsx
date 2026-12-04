"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button, Card, ErrorNote, inputCls } from "@/components/ui";
import { getCreds } from "@/lib/api";
import { useApi } from "@/lib/hooks";

type Msg = { role: "system" | "user" | "assistant"; content: string };
interface Stats { ms: number; firstMs: number | null; tokensIn: number | null; tokensOut: number; routedTo: string | null; traceId: string | null }
interface Side { model: string; messages: Msg[]; pending: string; busy: boolean; error: string | null; stats: Stats | null }

const blank = (model = ""): Side => ({ model, messages: [], pending: "", busy: false, error: null, stats: null });

/** One call to the Ancore gateway with the browser's API key; streams when asked. */
async function callModel(model: string, messages: Msg[], opts: { temperature: number; maxTokens: number; stream: boolean; repetitionPenalty: number },
  onDelta: (t: string) => void): Promise<Stats> {
  const { url, key } = getCreds();
  const t0 = performance.now();
  const res = await fetch(`${url}/v1/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
    body: JSON.stringify({ model, messages, temperature: opts.temperature, max_tokens: opts.maxTokens, stream: opts.stream,
      repetition_penalty: opts.repetitionPenalty }),
  });
  const base = { routedTo: res.headers.get("x-ancore-routed-to"), traceId: res.headers.get("x-ancore-trace-id") };
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const retry = res.headers.get("retry-after");
    throw new Error(`${res.status}: ${body?.error?.message ?? body?.detail ?? res.statusText}${retry ? ` (retry in ${retry}s)` : ""}`);
  }
  if (!opts.stream) {
    const data = await res.json();
    onDelta(data.choices?.[0]?.message?.content ?? "");
    return { ms: performance.now() - t0, firstMs: null, tokensIn: data.usage?.prompt_tokens ?? null,
      tokensOut: data.usage?.completion_tokens ?? 0, ...base };
  }
  const reader = res.body!.getReader();
  const dec = new TextDecoder();
  let buf = "", firstMs: number | null = null, pieces = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
      const delta = JSON.parse(line.slice(6))?.choices?.[0]?.delta?.content;
      if (delta) {
        firstMs ??= performance.now() - t0;
        pieces += 1;
        onDelta(delta);
      }
    }
  }
  return { ms: performance.now() - t0, firstMs, tokensIn: null, tokensOut: pieces, ...base };
}

export default function PlaygroundView() {
  const params = useSearchParams();
  const { data: models, error } = useApi<{ data: { id: string; owned_by: string }[] }>("/v1/models");
  const [a, setA] = useState<Side>(blank(params.get("model") ?? ""));
  const [b, setB] = useState<Side>(blank());
  const [compare, setCompare] = useState(false);
  const [system, setSystem] = useState("");
  const [input, setInput] = useState("");
  const [temperature, setTemperature] = useState(0.7);
  const [maxTokens, setMaxTokens] = useState(256);
  const [repetition, setRepetition] = useState(1.15);
  const [stream, setStream] = useState(true);
  const [codeTab, setCodeTab] = useState<"curl" | "python">("python");
  const list = models?.data ?? [];
  const sideA = { ...a, model: a.model || list[0]?.id || "" };  // default to the first model

  const history = (s: Side): Msg[] => [...(system ? [{ role: "system" as const, content: system }] : []), ...s.messages];

  async function run(side: Side, set: React.Dispatch<React.SetStateAction<Side>>, text: string) {
    if (!side.model) return;
    const msgs: Msg[] = [...history(side), { role: "user", content: text }];
    set((s) => ({ ...s, messages: [...s.messages, { role: "user", content: text }], pending: "", busy: true, error: null }));
    try {
      let out = "";
      const stats = await callModel(side.model, msgs, { temperature, maxTokens, stream, repetitionPenalty: repetition }, (d) => {
        out += d;
        set((s) => ({ ...s, pending: out }));
      });
      set((s) => ({ ...s, messages: [...s.messages, { role: "assistant", content: out }], pending: "", busy: false, stats }));
    } catch (e) {
      set((s) => ({ ...s, busy: false, pending: "", error: e instanceof Error ? e.message : String(e) }));
    }
  }

  function send(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text) return;
    setInput("");
    if (!a.model) setA((s) => ({ ...s, model: sideA.model }));
    run(sideA, setA, text);
    if (compare) run(b, setB, text);
  }

  const busy = a.busy || (compare && b.busy);
  const lastMsgs = [...history(sideA), ...(input.trim() ? [{ role: "user" as const, content: input.trim() }] : [])];
  return (
    <div className="space-y-6">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold">Playground</h1>
        <span className="text-sm text-zinc-500">Calls the Ancore gateway with your API key, exactly as your apps would.</span>
      </div>
      <ErrorNote error={error} />
      {models && list.length === 0 && (
        <ErrorNote error="No ready deployments or routers. Deploy a checkpoint and keep the serving manager running." />
      )}
      <Card>
        <div className="grid gap-4 sm:grid-cols-4">
          <label className="space-y-1 sm:col-span-2">
            <span className="text-xs uppercase text-zinc-500">{compare ? "Model A" : "Model"}</span>
            <ModelSelect value={sideA.model} list={list} onChange={(m) => setA(blank(m))} />
          </label>
          <label className="space-y-1">
            <span className="text-xs uppercase text-zinc-500">Temperature {temperature.toFixed(1)}</span>
            <input type="range" min={0} max={1.5} step={0.1} value={temperature}
              onChange={(e) => setTemperature(Number(e.target.value))} className="w-full" />
          </label>
          <label className="space-y-1">
            <span className="text-xs uppercase text-zinc-500">Max tokens</span>
            <input type="number" min={1} max={4096} value={maxTokens} className={inputCls}
              onChange={(e) => setMaxTokens(Number(e.target.value) || 1)} />
          </label>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-6 text-sm">
          <label className="flex items-center gap-2" title="1.0 = off. Higher discourages the model from repeating itself.">
            Repetition penalty {repetition.toFixed(2)}
            <input type="range" min={1} max={1.5} step={0.05} value={repetition} onChange={(e) => setRepetition(Number(e.target.value))} />
          </label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} /> Stream</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={compare}
            onChange={(e) => { setCompare(e.target.checked); setB(blank(list.find((m) => m.id !== sideA.model)?.id ?? "")); }} /> Compare with a second model</label>
          {compare && <div className="min-w-64 flex-1"><ModelSelect value={b.model} list={list} onChange={(m) => setB(blank(m))} /></div>}
          <button className="ml-auto text-zinc-500 hover:underline" onClick={() => { setA(blank(sideA.model)); setB(blank(b.model)); }}>Clear chat</button>
        </div>
        <label className="mt-4 block space-y-1">
          <span className="text-xs uppercase text-zinc-500">System prompt (optional)</span>
          <textarea className={`${inputCls} h-16`} value={system} onChange={(e) => setSystem(e.target.value)}
            placeholder="e.g. Solve the math problem. Finish with 'Answer: <number>'." />
        </label>
      </Card>

      <div className={`grid gap-4 ${compare ? "lg:grid-cols-2" : ""}`}>
        <Conversation side={sideA} label={compare ? "A" : null} />
        {compare && <Conversation side={b} label="B" />}
      </div>

      <form onSubmit={send} className="flex gap-3">
        <textarea className={`${inputCls} h-20`} value={input} onChange={(e) => setInput(e.target.value)}
          placeholder="Type a message… (Enter to send, Shift+Enter for a new line)"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(e); } }} />
        <Button type="submit" disabled={busy || !sideA.model || !input.trim()}>{busy ? "Waiting…" : "Send"}</Button>
      </form>

      <Card title="Same request in code" actions={
        <div className="flex gap-1 text-sm">{(["python", "curl"] as const).map((t) => (
          <button key={t} onClick={() => setCodeTab(t)}
            className={`rounded px-2 py-0.5 ${codeTab === t ? "bg-zinc-200 dark:bg-zinc-800" : "text-zinc-500"}`}>{t}</button>))}
        </div>}>
        <CodeBlock text={codeTab === "python" ? pythonSnippet(sideA.model, lastMsgs, temperature, maxTokens, repetition)
          : curlSnippet(sideA.model, lastMsgs, temperature, maxTokens, repetition)} />
        <p className="mt-2 text-xs text-zinc-500">Uses <code>$ANCORE_API_KEY</code> from your environment; the key itself is never put in the snippet.</p>
      </Card>
    </div>
  );
}

function ModelSelect({ value, list, onChange }: { value: string; list: { id: string; owned_by: string }[]; onChange: (m: string) => void }) {
  return (
    <select className={inputCls} value={value} onChange={(e) => onChange(e.target.value)}>
      {!list.length && <option value="">No models</option>}
      {list.map((m) => <option key={m.id} value={m.id}>{m.id}{m.owned_by === "ancore-router" ? " (router)" : ""}</option>)}
    </select>
  );
}

function Conversation({ side, label }: { side: Side; label: string | null }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [side.messages.length, side.pending]);
  const s = side.stats;
  return (
    <Card title={label ? `${label} · ${side.model}` : side.model || "Conversation"}>
      <div className="max-h-[28rem] min-h-40 space-y-3 overflow-auto">
        {side.messages.length === 0 && !side.busy && <p className="py-8 text-center text-sm text-zinc-500">Send a message to start.</p>}
        {side.messages.map((m, i) => <Bubble key={i} m={m} />)}
        {side.busy && <Bubble m={{ role: "assistant", content: side.pending || "…" }} />}
        <div ref={end} />
      </div>
      {side.error && <div className="mt-3"><ErrorNote error={side.error} /></div>}
      {s && (
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-t border-zinc-100 pt-2 font-mono text-xs text-zinc-500 dark:border-zinc-800">
          <span>{(s.ms / 1000).toFixed(2)}s total</span>
          {s.firstMs != null && <span>{(s.firstMs / 1000).toFixed(2)}s to first token</span>}
          {s.tokensIn != null && <span>{s.tokensIn} tokens in</span>}
          <span>{s.tokensOut} {s.tokensIn == null ? "chunks" : "tokens"} out</span>
          {s.routedTo && <span>routed to {s.routedTo}</span>}
          {s.traceId && <span title="X-Ancore-Trace-Id">trace {s.traceId.slice(0, 12)}</span>}
        </div>
      )}
    </Card>
  );
}

function Bubble({ m }: { m: Msg }) {
  const mine = m.role === "user";
  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${mine
        ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "bg-zinc-100 dark:bg-zinc-800"}`}>{m.content}</div>
    </div>
  );
}

function CodeBlock({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative">
      <pre className="overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-xs text-zinc-200">{text}</pre>
      <button className="absolute right-2 top-2 rounded bg-zinc-800 px-2 py-0.5 text-xs text-zinc-200 hover:bg-zinc-700"
        onClick={() => { navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function pythonSnippet(model: string, messages: Msg[], temperature: number, maxTokens: number, rep: number): string {
  const msgs = messages.length ? messages : [{ role: "user", content: "Hello" }];
  return `import os
from openai import OpenAI

client = OpenAI(base_url="${getCreds().url}/v1", api_key=os.environ["ANCORE_API_KEY"])
reply = client.chat.completions.create(
    model=${JSON.stringify(model)},
    messages=${JSON.stringify(msgs, null, 4).replace(/\n/g, "\n    ")},
    temperature=${temperature},
    max_tokens=${maxTokens},
    extra_body={"repetition_penalty": ${rep}},
)
print(reply.choices[0].message.content)`;
}

function curlSnippet(model: string, messages: Msg[], temperature: number, maxTokens: number, rep: number): string {
  const msgs = messages.length ? messages : [{ role: "user", content: "Hello" }];
  const body = JSON.stringify({ model, messages: msgs, temperature, max_tokens: maxTokens, repetition_penalty: rep }).replace(/'/g, "'\\''");
  return `curl ${getCreds().url}/v1/chat/completions \\
  -H "Authorization: Bearer $ANCORE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${body}'`;
}
