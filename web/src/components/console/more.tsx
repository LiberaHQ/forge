"use client";

// Console pages and pieces for workflows, collections, code versions, billing, org secrets,
// deployment versions, run tags and "train more".

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { GpuPicker } from "./gpupicker";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote, ago, inputCls } from "@/components/ui";
import { api, del, getCreds, post, type Checkpoint, type Deployment, type Run, type Workflow } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { DropZone } from "@/components/DropZone";
import { pickCode } from "@/lib/match";
import { PageHeader } from "./pages";

function msg(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

// --- run tags and "train more" ------------------------------------------------------------

export function RunTags({ run, onChange }: { run: Run; onChange: () => void }) {
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function change(add: string[], remove: string[]) {
    try { await post(`/v1/runs/${run.id}/tags`, { add, remove }); setText(""); onChange(); }
    catch (e) { setErr(msg(e)); }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      {(run.tags ?? []).map((t) => (
        <span key={t} className="flex items-center gap-1 rounded-full bg-zinc-100 px-2.5 py-0.5 text-zinc-700">
          {t}<button className="text-zinc-400 hover:text-zinc-700" title="Remove tag" onClick={() => change([], [t])}>×</button>
        </span>
      ))}
      <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) change([text.trim()], []); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="+ tag"
          className="w-24 rounded-full border border-dashed border-zinc-300 bg-transparent px-2.5 py-0.5 text-sm outline-none focus:border-ember-500" />
      </form>
      <ErrorNote error={err} />
    </div>
  );
}

export function ContinueTraining({ run }: { run: Run }) {
  const router = useRouter();
  const [steps, setSteps] = useState(50);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Card title="Train more">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="text-zinc-600">Continue from the final checkpoint for</span>
        <input type="number" min={1} value={steps} onChange={(e) => setSteps(Number(e.target.value))} className={`${inputCls} w-24!`} />
        <span className="text-zinc-600">more steps, same settings.</span>
        <Button onClick={async () => {
          try { const r = await post<Run>(`/v1/runs/${run.id}/continue`, { steps }); router.push(`/runs/${r.id}`); }
          catch (e) { setErr(msg(e)); }
        }}>Queue run</Button>
      </div>
      <ErrorNote error={err} />
    </Card>
  );
}

// --- workflows ------------------------------------------------------------------------------

const MARK: Record<string, string> = { succeeded: "✓", failed: "✗", running: "…", waiting: "?" };
export function WorkflowsPage() {
  const pid = useParams<{ id: string }>().id;
  const { data, error, reload } = useApi<Workflow[]>(`/v1/projects/${pid}/workflows`, 5000);
  const [open, setOpen] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);
  return (
    <>
      <PageHeader title="Workflows" sub="Steps that run in order: train, evaluate, check a gate, ask you, promote, deploy."
        actions={<Button onClick={() => setShowNew((v) => !v)}>{showNew ? "Close" : "New workflow"}</Button>} />
      <div className="space-y-6">
        {showNew && <NewWorkflow pid={pid} onDone={() => { setShowNew(false); reload(); }} />}
        <ErrorNote error={error} />
        <Card title="Workflows">
          {!data ? <Empty>Loading…</Empty> : data.length === 0 ? (
            <Empty title="No workflows yet" action={<>
              <Button onClick={() => setShowNew(true)}>New workflow</Button>
              <ActionLink variant="ghost" href="/docs/workflows" external>How workflows work</ActionLink>
            </>}>
              A workflow chains steps for you: train, evaluate, and deploy only if the score is good enough. Pick a
              template to start, or run <code>ancore workflow run workflow.yaml</code> from the CLI.
            </Empty>
          ) : (
            <div className="divide-y divide-zinc-100">
              {data.map((w) => (
                <div key={w.id} className="py-3">
                  <button className="flex w-full items-center gap-3 text-left" onClick={() => setOpen(open === w.id ? null : w.id)}>
                    <span className="font-medium">{w.name}</span>
                    <Badge status={w.status === "waiting" ? "pending" : w.status} />
                    <span className="text-sm text-zinc-500">
                      {w.steps.map((s) => `${MARK[w.state[s.name]?.status ?? ""] ?? "○"} ${s.name}`).join("  ")}
                    </span>
                    <span className="ml-auto text-sm text-zinc-400">{ago(w.created_at)}</span>
                  </button>
                  {(open === w.id || w.status === "waiting") && <WorkflowDetail w={w} onChange={reload} />}
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

function WorkflowDetail({ w, onChange }: { w: Workflow; onChange: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState("");
  async function act(path: string, body?: unknown) {
    try { await post(`/v1/workflows/${w.id}/${path}`, body); onChange(); } catch (e) { setErr(msg(e)); }
  }
  const current = w.steps[w.step_index];
  return (
    <div className="mt-3 space-y-3 rounded-lg bg-zinc-50 p-4 text-sm">
      <ol className="space-y-1.5">
        {w.steps.map((s, i) => {
          const st = w.state[s.name] ?? {};
          return (
            <li key={s.name} className="flex flex-wrap items-baseline gap-2">
              <span className="w-5 text-center">{MARK[st.status ?? ""] ?? "○"}</span>
              <span className={`font-medium ${i === w.step_index && w.status !== "succeeded" ? "text-ember-500" : ""}`}>{s.name}</span>
              <span className="text-zinc-400">{s.type}</span>
              {st.run_id && <Link className="font-mono text-xs text-ember-500 hover:underline" href={`/runs/${st.run_id}`}>run {st.run_id.slice(0, 8)}</Link>}
              {st.message && <span className="text-zinc-600">{st.message}</span>}
            </li>
          );
        })}
      </ol>
      {w.error && <ErrorNote error={w.error} />}
      {w.status === "waiting" && current?.type === "approval" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3">
          <span className="font-medium text-amber-900">{current.message ?? "Waiting for your approval"}</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="note (optional)" className={`${inputCls} w-56!`} />
          <Button onClick={() => act("approve", { note })}>Approve</Button>
          <Button variant="danger" onClick={() => act("reject", { note })}>Reject</Button>
        </div>
      )}
      <div className="flex gap-2">
        {(w.status === "running" || w.status === "waiting") && <Button variant="danger" onClick={() => act("cancel")}>Cancel workflow</Button>}
        {(w.status === "failed" || w.status === "cancelled" || w.status === "succeeded") && (
          <Button variant="ghost" onClick={() => act("retry")}>Run again (reuse finished steps)</Button>
        )}
      </div>
      <ErrorNote error={err} />
    </div>
  );
}

interface WfTemplate { label: string; yaml: (c: WfCtx) => string }
interface WfCtx { train: string; tasks: string; agent: string; env: string; grader: string; model: string; project: string }

const WF_TEMPLATES: WfTemplate[] = [
  {
    label: "Train, evaluate, ask me, then deploy",
    yaml: (c) => `name: train-and-ship
steps:
  - name: train
    type: sft
    spec: {model: ${c.model}, dataset: ${c.train}, max_steps: 100}
  - name: eval
    type: eval
    spec: {agent: ${c.agent}, env: ${c.env}, grader: ${c.grader}, dataset: ${c.tasks},
           checkpoint_id: "{{steps.train.checkpoint_id}}"}
    gate: {metric: mean_score, min: 0.8}        # stop here unless the score is at least 0.8
  - name: ship-it
    type: approval
    message: "Eval passed. Deploy the new model?"
  - name: promote
    type: promote
    checkpoint_id: "{{steps.train.checkpoint_id}}"
  - name: deploy
    type: deploy
    deployment: ${c.project}-model                # an existing name gets a new version, no downtime
    checkpoint_id: "{{steps.train.checkpoint_id}}"
`,
  },
  {
    label: "Does training beat the base model?",
    yaml: (c) => `name: beat-the-base
steps:
  - name: baseline
    type: eval
    spec: {agent: ${c.agent}, env: ${c.env}, grader: ${c.grader}, dataset: ${c.tasks}, model: ${c.model}}
  - name: train
    type: sft
    spec: {model: ${c.model}, dataset: ${c.train}, max_steps: 100}
  - name: trained
    type: eval
    spec: {agent: ${c.agent}, env: ${c.env}, grader: ${c.grader}, dataset: ${c.tasks},
           checkpoint_id: "{{steps.train.checkpoint_id}}"}
`,
  },
  {
    label: "Reinforcement learning with my grader (GRPO), then evaluate",
    yaml: (c) => `name: grpo-then-eval
steps:
  - name: grpo
    type: grpo
    spec: {model: ${c.model}, dataset: ${c.train}, env: ${c.env}, grader: ${c.grader}, max_steps: 50}
  - name: eval
    type: eval
    spec: {agent: ${c.agent}, env: ${c.env}, grader: ${c.grader}, dataset: ${c.tasks},
           checkpoint_id: "{{steps.grpo.checkpoint_id}}"}
`,
  },
  { label: "Blank", yaml: () => "name: my-workflow\nsteps:\n  - name: train\n    type: sft\n    spec: {model: Qwen/Qwen3-0.6B, dataset: my-data, max_steps: 50}\n" },
];

function NewWorkflow({ pid, onDone }: { pid: string; onDone: () => void }) {
  const { data: versions } = useApi<Version[]>(`/v1/projects/${pid}/versions`);
  const { data: datasets } = useApi<{ name: string; kind: string; status: string }[]>(`/v1/projects/${pid}/datasets`);
  const { data: projects } = useApi<{ id: string; name: string }[]>("/v1/projects");
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const pick = pickCode(versions?.[0]?.components, datasets);
  const ctx: WfCtx = {
    train: pick.train || "my-train-data", tasks: pick.tasks || "my-eval-tasks",
    agent: pick.agent || "my-agent", env: pick.env || "my-env", grader: pick.grader || "my-grader",
    model: "Qwen/Qwen3-0.6B", project: (projects ?? []).find((p) => p.id === pid)?.name ?? "my",
  };
  const value = text ?? WF_TEMPLATES[0].yaml(ctx);

  async function call(path: string) {
    setErr(null); setOk(null);
    try {
      const r = await post<{ steps?: string[] }>(`/v1/projects/${pid}/workflows${path}`, { yaml: value });
      if (path) setOk(`Looks good: ${(r.steps ?? []).join(" → ")}`); else onDone();
    } catch (e) { setErr(msg(e)); }
  }
  return (
    <Card title="New workflow">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        <span className="text-zinc-500">Start from</span>
        <select className={`${inputCls} w-96!`} defaultValue="0" onChange={(e) => { setText(WF_TEMPLATES[Number(e.target.value)].yaml(ctx)); setOk(null); setErr(null); }}>
          {WF_TEMPLATES.map((t, i) => <option key={t.label} value={i}>{t.label}</option>)}
        </select>
      </div>
      <p className="mb-2 text-sm text-zinc-500">
        Steps run top to bottom. Steps that run your code (eval, GRPO, pipelines) use your latest pushed code
        {versions?.[0] ? ` (v${versions[0].version})` : ""}; <code>{"{{steps.train.checkpoint_id}}"}</code> passes one step&apos;s result to the next.
        {versions && versions.length === 0 && <span className="text-amber-700"> Push code on the Code page before using eval or GRPO steps.</span>}
        {" "}<Link href="/docs/workflows" className="text-ember-500 hover:underline">All step types</Link>
      </p>
      <p className="mb-2 rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-sm text-zinc-700 dark:border-[#2c2e35] dark:bg-[#1c1d22] dark:text-zinc-300">
        Cost: each step that uses the GPU (training, eval, promotion) is charged like the same run started by hand, for
        the real time it takes. Make sure your credit covers the whole chain; a step that can&apos;t be paid for stops
        the workflow there. <Link href="/credits" className="text-ember-500 hover:underline">Check your credit</Link>
      </p>
      <textarea value={value} onChange={(e) => { setText(e.target.value); setOk(null); }} rows={18} spellCheck={false} className={`${inputCls} font-mono text-xs`} />
      <div className="mt-3 flex items-center gap-2">
        <Button variant="ghost" onClick={() => call("/validate")}>Check</Button>
        <Button onClick={() => call("")}>Start</Button>
        {ok && <span className="text-sm text-green-700">{ok}</span>}
      </div>
      <ErrorNote error={err} />
    </Card>
  );
}

// --- collections ------------------------------------------------------------------------------

interface CollectionRow {
  id: string; name: string; description: string; created_at: string;
  items: { kind: string; id: string; note: string; label: string; status: string | null; result?: Record<string, unknown> | null }[];
}

export function CollectionsPage() {
  const pid = useParams<{ id: string }>().id;
  const { data, error, reload } = useApi<CollectionRow[]>(`/v1/projects/${pid}/collections`);
  const { data: runs } = useApi<Run[]>(`/v1/projects/${pid}/runs`);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Collections" sub="Group the runs, deployments and datasets of one experiment or release." />
      <div className="space-y-6">
        <Card title="New collection">
          <form className="flex gap-2" onSubmit={async (e) => {
            e.preventDefault();
            try { await post(`/v1/projects/${pid}/collections`, { name }); setName(""); reload(); } catch (x) { setErr(msg(x)); }
          }}>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. story-v3" className={`${inputCls} max-w-xs!`} />
            <Button type="submit" disabled={!name}>Create</Button>
          </form>
          <ErrorNote error={err ?? error} />
        </Card>
        {(data ?? []).map((c) => (
          <Card key={c.id} title={c.name} actions={
            <div className="flex items-center gap-2">
              <select className={`${inputCls} w-64!`} defaultValue="" onChange={async (e) => {
                if (!e.target.value) return;
                try { await post(`/v1/collections/${c.id}/items`, { kind: "run", id: e.target.value }); reload(); } catch (x) { setErr(msg(x)); }
                e.target.value = "";
              }}>
                <option value="">Add a run…</option>
                {(runs ?? []).map((r) => <option key={r.id} value={r.id}>{r.kind} {r.id.slice(0, 8)} ({r.status})</option>)}
              </select>
              <Button variant="danger" onClick={async () => { if (confirm(`Delete collection ${c.name}?`)) { await del(`/v1/collections/${c.id}`); reload(); } }}>Delete</Button>
            </div>
          }>
            {c.items.length === 0 ? <Empty>Empty.</Empty> : (
              <table className="w-full text-sm">
                <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Kind</th><th>Item</th><th>Status</th><th>Score</th><th /></tr></thead>
                <tbody className="divide-y divide-zinc-100">
                  {c.items.map((it) => (
                    <tr key={`${it.kind}-${it.id}`}>
                      <td className="py-2 text-zinc-500">{it.kind}</td>
                      <td>{it.kind === "run" ? <Link className="text-ember-500 hover:underline" href={`/runs/${it.id}`}>{it.label}</Link> : it.label}</td>
                      <td>{it.status && <Badge status={it.status} />}</td>
                      <td className="font-mono">{typeof it.result?.mean_score === "number" ? (it.result.mean_score as number).toFixed(3) : ""}</td>
                      <td className="text-right"><button className="text-xs text-zinc-400 hover:underline" onClick={async () => {
                        await del(`/v1/collections/${c.id}/items/${it.kind}/${it.id}`); reload();
                      }}>remove</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        ))}
      </div>
    </>
  );
}

// --- code versions ------------------------------------------------------------------------------

interface Version { version: number; sha256: string; message: string; components: Record<string, string[]>; created_by: string; created_at: string }

function PushCode({ pid, onDone }: { pid: string; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  async function push(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true); setErr(null); setOk(null);
    try {
      const v = await api<{ version: number; components: Record<string, string[]>; skipped: string[] }>(
        `/v1/projects/${pid}/versions/upload?message=${encodeURIComponent(message)}`,
        { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } });
      const parts = Object.entries(v.components).map(([k, n]) => `${n.length} ${k}`).join(", ");
      setOk(`Saved as v${v.version}${parts ? `: ${parts}` : ""}` + (v.skipped.length ? `. Left out (over 20 MB): ${v.skipped.join(", ")}` : ""));
      setFile(null); setMessage(""); onDone();
    } catch (x) { setErr(msg(x)); } finally { setBusy(false); }
  }
  return (
    <Card title="Push code">
      <form onSubmit={push} className="space-y-3">
        <DropZone accept=".zip,.tgz,.tar.gz,application/zip,application/gzip" file={file} onFile={setFile}
          hint="a .zip (or .tar.gz) of the folder that holds ancore.yaml, up to 50 MB" />
        <div className="flex gap-2">
          <input value={message} onChange={(e) => setMessage(e.target.value)} placeholder="What changed? (optional)" className={`${inputCls} max-w-md!`} />
          <Button type="submit" disabled={!file || busy}>{busy ? "Pushing…" : "Push"}</Button>
        </div>
        {ok && <p className="text-sm text-green-700">{ok}</p>}
        <ErrorNote error={err} />
      </form>
    </Card>
  );
}

export function CodePage() {
  const pid = useParams<{ id: string }>().id;
  const { data, error, reload } = useApi<Version[]>(`/v1/projects/${pid}/versions`);
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <PageHeader title="Code" sub="Versions of your project code (agents, environments, graders, pipelines). Push here, or with ancore project push." />
      <ErrorNote error={error} />
      <div className="mb-6"><PushCode pid={pid} onDone={reload} /></div>
      <Card title="Versions">
        {!data ? <Empty>Loading…</Empty> : data.length === 0 ? <Empty title="No code yet" action={<ActionLink variant="ghost" href="/docs/projects" external>What goes in a project</ActionLink>}>
          Your code is the agent, environment and grader that evals and GRPO training run. Upload a zip of the folder
          with ancore.yaml above, or run <code>ancore project push</code> in it.
        </Empty> : (
          <div className="divide-y divide-zinc-100">
            {data.map((v) => (
              <div key={v.version} className="py-3 text-sm">
                <button className="flex w-full items-center gap-4 text-left" onClick={() => setOpen(open === v.version ? null : v.version)}>
                  <span className="font-semibold">v{v.version}</span>
                  <span className="font-mono text-xs text-zinc-500">{v.sha256.slice(0, 12)}</span>
                  <span>{v.message}</span>
                  <span className="ml-auto text-zinc-400">{v.created_by} · {ago(v.created_at)}</span>
                </button>
                {open === v.version && <VersionDetail pid={pid} v={v} />}
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  );
}

function VersionDetail({ pid, v }: { pid: string; v: Version }) {
  const { data } = useApi<{ download_url: string; runs: { id: string; kind: string; status: string }[] }>(`/v1/projects/${pid}/versions/${v.version}`);
  return (
    <div className="mt-3 space-y-2 rounded-lg bg-zinc-50 p-4">
      {Object.entries(v.components).map(([k, names]) => (
        <div key={k}><span className="font-medium">{k}:</span> <span className="font-mono text-xs">{names.join(", ")}</span></div>
      ))}
      {data && (
        <>
          <div>
            <span className="font-medium">Runs using it:</span>{" "}
            {data.runs.length === 0 ? "none" : data.runs.map((r) => (
              <Link key={r.id} href={`/runs/${r.id}`} className="mr-2 font-mono text-xs text-ember-500 hover:underline">{r.kind} {r.id.slice(0, 8)}</Link>
            ))}
          </div>
          <a className="text-ember-500 hover:underline" href={data.download_url}>Download code (.tgz)</a>
        </>
      )}
    </div>
  );
}

// --- billing ------------------------------------------------------------------------------------

interface Billing {
  days: number;
  runs: { total_usd: number; by_project: Record<string, number>; by_kind: Record<string, number>; by_day: Record<string, number>; gpu_minutes: number; count: number };
  inference: { model: string; requests: number; prompt_tokens: number; completion_tokens: number; errors: number }[];
  month: { spent_usd: number; budget_usd: number; left_usd: number | null };
  credits?: {
    enabled: boolean;
    exempt: boolean;
    balance_usd: number;
    spent_usd: number;
    month_spent_usd: number;
    purchased_usd: number;
    by_kind: Record<string, number>;
    by_day: Record<string, number>;
    entries: { id: number; usd: number; kind: string; note: string; run_id: string | null; created_at: string }[];
  };
}

export function BillingPage() {
  const [days, setDays] = useState(30);
  const { data, error } = useApi<Billing>(`/v1/billing?days=${days}`);
  const useCredits = Boolean(data?.credits?.enabled && !data.credits.exempt);
  const byDay = (useCredits ? data?.credits?.by_day : data?.runs.by_day) ?? {};
  const maxDay = Math.max(0.0001, ...Object.values(byDay));
  return (
    <>
      <PageHeader title="Usage & billing"
        sub={useCredits ? "Your credit spend, balance, and GPU / inference usage." : "GPU cost estimates of your runs (at your machine's hourly price) and hosted-inference usage."}
        actions={<select className={`${inputCls} w-36!`} value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[7, 30, 90, 365].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </select>} />
      <ErrorNote error={error} />
      {data && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-4">
            {(useCredits && data.credits ? [
              ["Credit spent", `$${data.credits.spent_usd.toFixed(2)}`],
              ["Credit balance", `$${data.credits.balance_usd.toFixed(2)}`],
              ["This month", `$${data.credits.month_spent_usd.toFixed(2)}`],
              ["Runs / GPU min", `${data.runs.count} · ${data.runs.gpu_minutes.toFixed(0)}m`],
            ] : [
              ["GPU spend", `$${data.runs.total_usd.toFixed(2)}`],
              ["GPU minutes", data.runs.gpu_minutes.toFixed(0)],
              ["Runs", String(data.runs.count)],
              ["This month", data.month.budget_usd ? `$${data.month.spent_usd.toFixed(2)} / $${data.month.budget_usd}` : `$${data.month.spent_usd.toFixed(2)}`],
            ]).map(([k, v]) => (
              <div key={k} className="rounded-xl border border-zinc-200 bg-white p-4">
                <div className="text-xs uppercase text-zinc-500">{k}</div>
                <div className={`mt-1 text-2xl font-semibold tabular-nums ${k === "Credit balance" && (data.credits?.balance_usd ?? 1) <= 0 ? "text-red-500" : ""}`}>{v}</div>
              </div>
            ))}
          </div>
          <Card title="Spend per day">
            {Object.keys(byDay).length === 0 ? <Empty>No spend in this period.</Empty> : (
              <div className="flex h-32 items-end gap-1">
                {Object.entries(byDay).map(([d, v]) => (
                  <div key={d} title={`${d}: $${v.toFixed(useCredits ? 2 : 3)}`} className="flex-1 rounded-t bg-ember-500/80" style={{ height: `${(v / maxDay) * 100}%`, minHeight: 2 }} />
                ))}
              </div>
            )}
          </Card>
          {useCredits && data.credits && (
            <div className="grid gap-6 md:grid-cols-2">
              <Card title="Credit spend by category" actions={<Link href="/credits" className="text-xs text-ember-500 hover:underline">Manage credits →</Link>}>
                {Object.keys(data.credits.by_kind).length === 0 ? <Empty>No credit charges in this period.</Empty> :
                  Object.entries(data.credits.by_kind).map(([k, v]) => <Row key={k} k={k} v={`$${v.toFixed(2)}`} />)}
              </Card>
              <Card title="Credit history">
                {data.credits.entries.length === 0 ? <Empty>No credit activity in this period.</Empty> : (
                  <div className="max-h-64 overflow-y-auto">
                    <table className="w-full text-sm">
                      <tbody className="divide-y divide-zinc-100">
                        {data.credits.entries.map((e) => (
                          <tr key={e.id}>
                            <td className="py-1.5 text-xs text-zinc-500">{ago(e.created_at)}</td>
                            <td className="px-2">{e.kind}</td>
                            <td className="truncate max-w-[180px] text-xs">{e.run_id ? <Link href={`/runs/${e.run_id}`} className="text-ember-500 hover:underline">{e.note}</Link> : e.note}</td>
                            <td className={`text-right font-mono ${e.usd >= 0 ? "text-green-600 dark:text-green-400" : "text-red-500"}`}>{e.usd >= 0 ? `+$${e.usd.toFixed(2)}` : `-$${Math.abs(e.usd).toFixed(2)}`}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            </div>
          )}
          <div className="grid gap-6 md:grid-cols-2">
            <Card title="GPU estimates by project">{Object.keys(data.runs.by_project).length === 0 ? <Empty>No runs in this period.</Empty> : Object.entries(data.runs.by_project).map(([k, v]) => <Row key={k} k={k} v={`$${v.toFixed(3)}`} />)}</Card>
            <Card title="GPU estimates by run type">{Object.keys(data.runs.by_kind).length === 0 ? <Empty>No runs in this period.</Empty> : Object.entries(data.runs.by_kind).map(([k, v]) => <Row key={k} k={k} v={`$${v.toFixed(3)}`} />)}</Card>
          </div>
          <Statements />
          <Card title="Inference">
            {data.inference.length === 0 ? <Empty>No inference traffic in this period.</Empty> : (
              <table className="w-full text-sm">
                <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Model</th><th>Requests</th><th>Tokens in</th><th>Tokens out</th><th>Errors</th></tr></thead>
                <tbody className="divide-y divide-zinc-100">
                  {data.inference.map((u) => (
                    <tr key={u.model}><td className="py-2 font-mono">{u.model}</td><td>{u.requests}</td><td>{u.prompt_tokens}</td><td>{u.completion_tokens}</td><td>{u.errors}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      )}
    </>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between border-b border-zinc-100 py-1.5 text-sm last:border-0"><span>{k}</span><span className="font-mono">{v}</span></div>;
}

// --- org secrets --------------------------------------------------------------------------------

export function OrgSecrets() {
  const { data, error, reload } = useApi<{ key: string; updated_at: string }[]>("/v1/org/secrets");
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <Card title="Org secrets (every project)">
      <p className="mb-3 text-sm text-zinc-500">Shared by all projects in your org. A project secret with the same name wins.</p>
      <form className="mb-4 flex gap-2" onSubmit={async (e) => {
        e.preventDefault();
        try { await api(`/v1/org/secrets/${key}`, { method: "PUT", body: JSON.stringify({ value }) }); setKey(""); setValue(""); reload(); }
        catch (x) { setErr(msg(x)); }
      }}>
        <input value={key} onChange={(e) => setKey(e.target.value)} placeholder="NAME" className={`${inputCls} max-w-48! font-mono`} />
        <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="value" type="password" className={`${inputCls} max-w-xs!`} />
        <Button type="submit" disabled={!key || !value}>Save</Button>
      </form>
      <ErrorNote error={err ?? error} />
      {(data ?? []).length === 0 ? <Empty>No org secrets.</Empty> : (data ?? []).map((s) => (
        <div key={s.key} className="flex items-center justify-between border-b border-zinc-100 py-2 text-sm last:border-0">
          <span className="font-mono">{s.key}</span>
          <span className="flex items-center gap-3 text-zinc-400">{ago(s.updated_at)}
            <button className="text-red-600 hover:underline" onClick={async () => { if (confirm(`Delete ${s.key}?`)) { await del(`/v1/org/secrets/${s.key}`); reload(); } }}>Delete</button>
          </span>
        </div>
      ))}
    </Card>
  );
}

// --- deployment versions ----------------------------------------------------------------------

interface DepVersion { version: number; checkpoint_id: string | null; note: string; created_at: string; live: boolean; current: boolean }

export function DeploymentVersions({ d, onChange }: { d: Deployment; onChange: () => void }) {
  const { data, reload } = useApi<DepVersion[]>(`/v1/deployments/${d.id}/versions`, 10000);
  const { data: runs } = useApi<Run[]>(`/v1/projects/${d.project_id}/runs`);
  const [ckpts, setCkpts] = useState<Checkpoint[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function loadCkpts() {
    const out: Checkpoint[] = [];
    for (const r of (runs ?? []).filter((x) => x.status === "succeeded" && x.spec.model === d.base_model).slice(0, 15)) {
      const cs = await api<Checkpoint[]>(`/v1/runs/${r.id}/checkpoints`);
      out.push(...cs.filter((c) => c.promotion_status === "available"));
    }
    setCkpts(out);
  }
  async function swap(body: object) {
    try { await post(`/v1/deployments/${d.id}/versions`, body); reload(); onChange(); } catch (e) { setErr(msg(e)); }
  }
  return (
    <div className="mb-3 rounded-md border border-zinc-200 p-3 text-sm">
      <div className="mb-2 flex items-center gap-3">
        <span className="font-medium">Versions</span>
        <span className="text-zinc-500">a new checkpoint loads next to the live one; traffic moves when it&apos;s loaded</span>
        {ckpts === null ? <button className="ml-auto text-ember-500 hover:underline" onClick={loadCkpts}>Update checkpoint…</button> : (
          <select className={`${inputCls} ml-auto w-72`} defaultValue="" onChange={(e) => e.target.value && swap({ checkpoint_id: e.target.value })}>
            <option value="">{ckpts.length ? "Serve another promoted checkpoint…" : "No other promoted checkpoints"}</option>
            {ckpts.filter((c) => c.id !== d.checkpoint_id).map((c) => <option key={c.id} value={c.id}>run {c.run_id.slice(0, 8)} · step {c.step}</option>)}
          </select>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {(data ?? []).map((v) => (
          <span key={v.version} className={`rounded-md border px-2 py-1 text-xs ${v.live ? "border-green-300 bg-green-50" : v.current ? "border-amber-300 bg-amber-50" : "border-zinc-200"}`}
            title={`${v.checkpoint_id ? `checkpoint ${v.checkpoint_id.slice(0, 8)}` : "base model"} ${v.note}`}>
            v{v.version}{v.live ? " · live" : v.current ? " · loading" : ""}
            {!v.live && !v.current && <button className="ml-2 text-ember-500 hover:underline" onClick={() => swap({ rollback_to: v.version })}>roll back</button>}
          </span>
        ))}
      </div>
      <ErrorNote error={err} />
    </div>
  );
}

// --- deploy a base model -----------------------------------------------------------------------

export function DeployBaseModel() {
  const pid = useParams<{ id: string }>().id;
  const [name, setName] = useState("");
  const [model, setModel] = useState("Qwen/Qwen3-0.6B");
  const [gpu, setGpu] = useState("");
  const [note, setNote] = useState<string | null>(null);
  return (
    <Card title="Deploy a base model">
      <form className="flex flex-wrap items-center gap-2" onSubmit={async (e) => {
        e.preventDefault();
        try {
          const d = await post<Deployment>(`/v1/projects/${pid}/deployments`, { name, model, gpu: gpu || null });
          setNote(`Deployed as ${d.model}. It turns ready when the serving machine runs ${model}; reload to see it below.`);
          setName("");
        } catch (x) { setNote(msg(x)); }
      }}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="name, e.g. base" className={`${inputCls} w-48!`} />
        <input value={model} onChange={(e) => setModel(e.target.value)} className={`${inputCls} w-64! font-mono`} />
        <GpuPicker value={gpu} onChange={setGpu} what="deployment" />
        <Button type="submit" disabled={!name || !model}>Deploy</Button>
        <span className="text-sm text-zinc-500">No training needed: useful as a baseline in routers and the Playground.</span>
      </form>
      {note && <p className="mt-2 text-sm text-zinc-600">{note}</p>}
    </Card>
  );
}

// --- organization: members, invites, roles, settings, personal keys -----------------------------

interface Member { id: string; email: string; name: string; role: string; active: boolean; created_at: string }
interface KeyRow { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null; expires_at: string | null; scope?: string }

export function OrgPage() {
  const { data: settings, reload: reloadSettings } = useApi<{ name: string; zdr_default: boolean; your_role: string; limited?: boolean }>("/v1/org/settings");
  const { data: members, reload } = useApi<Member[]>("/v1/org/members");
  const { data: invites, reload: reloadInvites } = useApi<{ email: string; role: string; invited_by: string }[]>("/v1/org/invites");
  const { data: keys, reload: reloadKeys } = useApi<KeyRow[]>("/v1/keys");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const [keyName, setKeyName] = useState("");
  const [keyAll, setKeyAll] = useState(false);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const limited = Boolean(settings?.limited);
  const admin = !limited && (settings?.your_role === "owner" || settings?.your_role === "admin");
  async function act(f: () => Promise<unknown>) { try { setErr(null); await f(); } catch (e) { setErr(msg(e)); } }
  if (!settings) return <Empty>Loading…</Empty>;  // don't flash org-wide sections before we know what this key may see
  return (
    <>
      <PageHeader title={limited ? "Your key" : "Organization"} sub={limited
        ? "This key only sees the projects created with it. Members, invites and org settings are only visible to full keys."
        : `${settings?.name ?? ""} · you are ${settings?.your_role ?? "…"}. Owners and admins manage members; viewers can look but not change anything.`} />
      <div className="space-y-6">
        <ErrorNote error={err} />
        {!limited && <Card title="Members">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Email</th><th>Role</th><th>Status</th><th>Joined</th><th /></tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {(members ?? []).map((m) => (
                <tr key={m.id}>
                  <td className="py-2">{m.email}</td>
                  <td>{admin ? (
                    <select value={m.role} className="w-20 rounded-md border border-zinc-300 bg-white px-2 py-0.5 text-xs text-zinc-900 outline-none focus:border-ember-500 dark:border-[#34373f] dark:bg-[#22242a] dark:text-[#eceef2]" onChange={(e) => act(async () => { await api(`/v1/org/members/${m.id}`, { method: "PATCH", body: JSON.stringify({ role: e.target.value }) }); reload(); })}>
                      {["owner", "admin", "member", "viewer"].map((r) => <option key={r}>{r}</option>)}
                    </select>) : m.role}</td>
                  <td>{m.active ? "active" : <span className="text-zinc-400">deactivated</span>}</td>
                  <td className="text-zinc-500">{ago(m.created_at)}</td>
                  <td className="text-right">{admin && (
                    <button className="text-xs text-zinc-500 hover:underline" onClick={() => act(async () => {
                      await api(`/v1/org/members/${m.id}`, { method: "PATCH", body: JSON.stringify({ active: !m.active }) }); reload();
                    })}>{m.active ? "Deactivate" : "Reactivate"}</button>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>}
        {admin && <AdminKeys />}
        {admin && <AdminCredits />}
        {admin && (
          <Card title="Invite someone">
            <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); act(async () => { await post("/v1/org/invites", { email, role }); setEmail(""); reloadInvites(); }); }}>
              <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com" className={`${inputCls} max-w-xs!`} />
              <select value={role} onChange={(e) => setRole(e.target.value)} className={`${inputCls} w-32!`}>{["admin", "member", "viewer"].map((r) => <option key={r}>{r}</option>)}</select>
              <Button type="submit" disabled={!email}>Invite</Button>
            </form>
            <p className="mt-2 text-sm text-zinc-500">They sign in with Google or SSO and land in this org with that role.</p>
            {(invites ?? []).map((i) => (
              <div key={i.email} className="mt-2 flex items-center justify-between border-t border-zinc-100 pt-2 text-sm">
                <span>{i.email} · {i.role} <span className="text-zinc-400">(invited by {i.invited_by})</span></span>
                <button className="text-xs text-red-600 hover:underline" onClick={() => act(async () => { await del(`/v1/org/invites/${encodeURIComponent(i.email)}`); reloadInvites(); })}>Cancel</button>
              </div>
            ))}
          </Card>
        )}
        {!limited && <Card title="Settings">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" disabled={!admin} checked={Boolean(settings?.zdr_default)} onChange={(e) => act(async () => {
              await api("/v1/org/settings", { method: "PATCH", body: JSON.stringify({ zdr_default: e.target.checked }) }); reloadSettings();
            })} />
            New deployments start with zero data retention (only timing and token counts are kept)
          </label>
        </Card>}
        {!limited && <ComputeCard admin={admin} />}
        <Card title="Your API keys">
          <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); act(async () => {
            const k = await post<{ key: string }>("/v1/keys", { name: keyName, scope: keyAll ? "all" : "own" }); setNewKey(k.key); setKeyName(""); reloadKeys();
          }); }}>
            <input value={keyName} onChange={(e) => setKeyName(e.target.value)} placeholder="key name, e.g. laptop" className={`${inputCls} max-w-xs!`} />
            {!limited && (
              <label className="flex items-center gap-2 text-sm text-zinc-600">
                <input type="checkbox" checked={keyAll} onChange={(e) => setKeyAll(e.target.checked)} />
                Can see all my projects (otherwise only projects created with this key)
              </label>
            )}
            <Button type="submit" disabled={!keyName}>Create key</Button>
          </form>
          {newKey && <p className="mb-3 rounded-md bg-amber-50 p-2 text-sm">Copy it now, it won&apos;t be shown again: <code className="break-all">{newKey}</code></p>}
          {(keys ?? []).map((k) => (
            <div key={k.id} className="flex items-center justify-between border-t border-zinc-100 py-2 text-sm">
              <span><span className="font-mono">{k.prefix}…</span> {k.name}{" "}
                <span className="rounded bg-zinc-100 px-1.5 text-xs text-zinc-600">{k.scope === "own" ? "own projects only" : "all projects"}</span>{" "}
                <span className="text-zinc-400">· used {ago(k.last_used_at)}{k.expires_at ? ` · expires ${new Date(k.expires_at).toLocaleDateString()}` : ""}</span></span>
              <button className="text-xs text-red-600 hover:underline" onClick={() => act(async () => { await del(`/v1/keys/${k.id}`); reloadKeys(); })}>Revoke</button>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}

interface Statement { month: string; status: string; gpu_usd: number; inference_usd: number; total_usd: number; lines: number; note: string }

function Statements() {
  const { data } = useApi<Statement[]>("/v1/billing/statements?months=6");
  async function download(month: string) {
    const { url, key } = { url: getCreds().url, key: getCreds().key };
    const r = await fetch(`${url}/v1/billing/statements/${month}?format=csv`, { headers: { Authorization: `Bearer ${key}` } });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = `ancore-statement-${month}.csv`;
    a.click();
  }
  return (
    <Card title="Monthly statements">
      {!data ? <Empty>Loading…</Empty> : (
        <>
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Month</th><th>GPU</th><th>Inference</th><th>Total</th><th>Lines</th><th /></tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {data.map((s) => (
                <tr key={s.month}>
                  <td className="py-2">{s.month} <span className="text-xs text-zinc-400">{s.status}</span></td>
                  <td className="font-mono">${s.gpu_usd.toFixed(2)}</td><td className="font-mono">${s.inference_usd.toFixed(2)}</td>
                  <td className="font-mono font-semibold">${s.total_usd.toFixed(2)}</td><td>{s.lines}</td>
                  <td className="text-right"><button className="text-ember-500 hover:underline" onClick={() => download(s.month)}>CSV</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-zinc-500">{data[0]?.note} Token prices: ANCORE_PRICE_INPUT_PER_MTOK_USD / ANCORE_PRICE_OUTPUT_PER_MTOK_USD.</p>
        </>
      )}
    </Card>
  );
}

interface MachineState { healthy: boolean; detected_gpu: string; problem: string | null; busy_run_id: string | null; serving: boolean }
interface ComputeList {
  default: string; pool: string; default_machine: MachineState & { name: string }; storage: { backend: string; where: string };
  targets: ({ id: string; name: string; ssh: string; gpu: string; hourly_usd: number; worker_online: boolean; start_worker: string } & MachineState)[];
}

function MachineBadge({ m }: { m?: MachineState }) {
  if (!m) return null;
  if (!m.healthy) return <span className="text-xs text-red-600" title={m.problem ?? ""}>down{m.problem ? `: ${m.problem.slice(0, 60)}` : ""}</span>;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <Badge status="ready" />
      {m.serving && <span className="rounded-full bg-blue-100 px-2 py-0.5 text-xs text-blue-800 dark:bg-[#17283d] dark:text-blue-300">serving</span>}
      {m.busy_run_id ? <Link href={`/runs/${m.busy_run_id}`} className="text-xs text-ember-500 hover:underline">running {m.busy_run_id.slice(0, 8)}</Link>
        : !m.serving && <span className="text-xs text-zinc-500">idle</span>}
    </span>
  );
}

function ComputeCard({ admin }: { admin: boolean }) {
  const { data, reload } = useApi<ComputeList>("/v1/org/compute");
  const [f, setF] = useState({ name: "", ssh: "", gpu: "", hourly: "0" });
  const [err, setErr] = useState<string | null>(null);
  return (
    <Card title="Where things run">
      <div className="space-y-1 text-sm">
        <div className="flex flex-wrap items-center gap-2"><span className="font-medium">Default GPU machine:</span> {data?.default}
          {data?.default_machine.detected_gpu && <span className="text-zinc-500">({data.default_machine.detected_gpu})</span>}
          <MachineBadge m={data?.default_machine} /></div>
        {data?.pool && <div className="text-zinc-500">Auto switching: {data.pool}.</div>}
        <div><span className="font-medium">Data:</span> {data?.storage.backend} storage at <span className="font-mono">{data?.storage.where}</span></div>
      </div>
      <table className="mt-3 w-full text-sm">
        <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Machine</th><th>SSH</th><th>GPU</th><th>$/hour</th><th>Status</th></tr></thead>
        <tbody className="divide-y divide-zinc-100">
          {(data?.targets ?? []).map((c) => (
            <tr key={c.id} title={c.start_worker}>
              <td className="py-2 font-medium">{c.name}</td><td className="font-mono text-xs">{c.ssh}</td><td>{c.gpu || c.detected_gpu}</td><td>{c.hourly_usd}</td>
              <td>{c.worker_online || c.healthy ? <MachineBadge m={c} /> : <span className="text-xs text-zinc-500">no worker yet (the main worker starts one within a minute)</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {admin && (
        <form className="mt-3 flex flex-wrap gap-2" onSubmit={async (e) => {
          e.preventDefault();
          const [user, rest] = f.ssh.includes("@") ? f.ssh.split("@") : ["root", f.ssh];
          const [host, port] = rest.split(":");
          try {
            await post("/v1/org/compute", { name: f.name, ssh_host: host, ssh_port: Number(port || 22), ssh_user: user, gpu: f.gpu, hourly_usd: Number(f.hourly) });
            setF({ name: "", ssh: "", gpu: "", hourly: "0" }); reload();
          } catch (x) { setErr(msg(x)); }
        }}>
          <input placeholder="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className={`${inputCls} w-32!`} />
          <input placeholder="root@host:port" value={f.ssh} onChange={(e) => setF({ ...f, ssh: e.target.value })} className={`${inputCls} w-56! font-mono`} />
          <input placeholder="GPU label" value={f.gpu} onChange={(e) => setF({ ...f, gpu: e.target.value })} className={`${inputCls} w-40!`} />
          <input placeholder="$/hour" value={f.hourly} onChange={(e) => setF({ ...f, hourly: e.target.value })} className={`${inputCls} w-24!`} />
          <Button type="submit" disabled={!f.name || !f.ssh}>Add machine</Button>
        </form>
      )}
      <ErrorNote error={err} />
      <p className="mt-2 text-xs text-zinc-500">Send a project&apos;s runs to a machine with <code>ancore project settings --compute NAME</code> (or <code>&quot;compute&quot;</code> in a run spec).</p>
    </Card>
  );
}

interface AccessReq { id: string; email: string; name: string; reason: string; status: string; created_at: string; decided_by: string | null; claimed: boolean; workspace: string | null; role: string | null }

function AccessRequests({ onChange }: { onChange?: () => void }) {
  const [show, setShow] = useState("pending");
  const { data, error, reload } = useApi<AccessReq[]>(`/v1/org/access-requests?status=${show}`, 15000);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const [handover, setHandover] = useState<Record<string, boolean>>({});
  const [issued, setIssued] = useState<{ email: string; key: string } | null>(null);
  async function decide(r: AccessReq, verdict: "approve" | "reject") {
    const c = choice[r.id] ?? "own";
    const body = { ...(c === "own" ? { workspace: "own" } : { workspace: "join", role: c }), issue_key: Boolean(handover[r.id]) };
    try {
      const out = await post<{ key?: string }>(`/v1/org/access-requests/${r.id}/${verdict}`, verdict === "approve" ? body : {});
      if (out?.key) setIssued({ email: r.email, key: out.key });
      reload(); onChange?.();
    } catch (e) { setErr(msg(e)); }
  }
  if (error?.includes("main org")) return null;  // only the main org reviews requests
  return (
    <Card title="Requests" actions={
      <select value={show} onChange={(e) => setShow(e.target.value)} className={`${inputCls} w-32!`}>
        <option value="pending">Pending</option><option value="approved">Approved</option><option value="rejected">Rejected</option>
      </select>
    }>
      <ErrorNote error={err} />
      {issued && <NewKeyNote email={issued.email} k={issued.key} onClose={() => setIssued(null)} />}
      {!data ? <Empty>Loading…</Empty> : data.length === 0 ? <Empty>No {show} requests. People ask for keys from the sign-in page.</Empty> : (
        <div className="divide-y divide-zinc-100">
          {data.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-3 py-3 text-sm">
              <div className="min-w-0 flex-1">
                <div className="font-medium">{r.name || r.email} <span className="font-normal text-zinc-500">{r.name && r.email}</span></div>
                {r.reason && <div className="text-zinc-600">{r.reason}</div>}
                <div className="text-xs text-zinc-400">asked {ago(r.created_at)}{r.decided_by && ` · ${r.status} by ${r.decided_by}`}
                  {r.status === "approved" && (r.workspace === "own" ? " · own workspace" : ` · joined as ${r.role}`)}
                  {r.status === "approved" && (r.claimed ? " · key collected" : " · key not collected yet")}</div>
              </div>
              {r.status === "pending" && (
                <>
                  <select value={choice[r.id] ?? "own"} onChange={(e) => setChoice({ ...choice, [r.id]: e.target.value })} className={`${inputCls} w-52!`}>
                    <option value="own">Their own workspace</option>
                    <option value="member">Join this org as member</option>
                    <option value="viewer">Join this org as viewer</option>
                    <option value="admin">Join this org as admin</option>
                  </select>
                  <label className="flex items-center gap-1.5 text-xs text-zinc-600" title="Otherwise they collect it on the sign-in page">
                    <input type="checkbox" checked={Boolean(handover[r.id])} onChange={(e) => setHandover({ ...handover, [r.id]: e.target.checked })} />
                    give me the key to send
                  </label>
                  <Button onClick={() => decide(r, "approve")}>Approve</Button>
                  <Button variant="danger" onClick={() => decide(r, "reject")}>Reject</Button>
                </>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function NewKeyNote({ email, k, onClose }: { email: string; k: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="mb-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
      <div className="mb-1 font-medium">Key for {email}. Copy it now, it won&apos;t be shown again:</div>
      <div className="flex items-center gap-2">
        <code className="flex-1 break-all rounded bg-white px-2 py-1">{k}</code>
        <Button variant="ghost" onClick={() => { navigator.clipboard.writeText(k); setCopied(true); }}>{copied ? "Copied" : "Copy"}</Button>
        <Button variant="ghost" onClick={onClose}>Done</Button>
      </div>
    </div>
  );
}

interface OrgKey {
  id: string; prefix: string; name: string; scope: string; status: string; user_id: string; email: string; user_name: string;
  role: string; workspace: string; created_at: string; last_used_at: string | null; expires_at: string | null;
}

export function AdminKeys() {
  const [tab, setTab] = useState<"requests" | "keys" | "new">("requests");
  const [showRevoked, setShowRevoked] = useState(false);
  const { data: keys, error, reload } = useApi<OrgKey[]>(`/v1/org/keys${showRevoked ? "?revoked=true" : ""}`, 30000);
  const [editing, setEditing] = useState<string | null>(null);
  const [edit, setEdit] = useState({ name: "", scope: "own", expiry: "keep" });
  const [issued, setIssued] = useState<{ email: string; key: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const people = Array.from(new Map((keys ?? []).map((k) => [k.user_id, k])).values());
  const [f, setF] = useState({ who: "new", email: "", person_name: "", workspace: "own", role: "member", name: "api key", scope: "own", days: "" });

  async function generate(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    const body: Record<string, unknown> = { name: f.name, scope: f.scope, ...(f.days ? { days: Number(f.days) } : {}) };
    if (f.who === "new") Object.assign(body, { email: f.email, person_name: f.person_name, workspace: f.workspace, role: f.role });
    else body.user_id = f.who;
    try {
      const k = await post<OrgKey & { key: string }>("/v1/org/keys", body);
      setIssued({ email: k.email, key: k.key }); setF({ ...f, email: "", person_name: "" }); reload(); setTab("keys");
    } catch (x) { setErr(msg(x)); }
  }
  async function save(k: OrgKey) {
    const body: Record<string, unknown> = { name: edit.name, scope: edit.scope };
    if (edit.expiry === "never") body.no_expiry = true;
    else if (edit.expiry !== "keep") body.days = Number(edit.expiry);
    try { await api(`/v1/org/keys/${k.id}`, { method: "PATCH", body: JSON.stringify(body) }); setEditing(null); reload(); }
    catch (x) { setErr(msg(x)); }
  }
  async function remove(k: OrgKey) {
    if (!confirm(`Remove ${k.prefix}… (${k.name}) from ${k.email}? Anything using it stops working.`)) return;
    try { await del(`/v1/org/keys/${k.id}`); reload(); } catch (x) { setErr(msg(x)); }
  }

  const tabBtn = (t: typeof tab, label: string) => (
    <button onClick={() => setTab(t)} className={`rounded-lg px-3 py-1.5 text-sm ${tab === t ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-[#26282f] dark:hover:text-zinc-200"}`}>{label}</button>
  );
  if (error?.includes("main org")) return null;
  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-[17px] font-semibold">API keys</h2>
        <div className="flex gap-1">{tabBtn("requests", "Requests")}{tabBtn("keys", "All keys")}{tabBtn("new", "Generate key")}</div>
      </div>
      <ErrorNote error={err} />
      {issued && <NewKeyNote email={issued.email} k={issued.key} onClose={() => setIssued(null)} />}
      {tab === "requests" && <AccessRequests onChange={reload} />}
      {tab === "keys" && (
        <Card title="All keys" actions={
          <label className="flex items-center gap-2 text-sm text-zinc-600">
            <input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} /> show removed
          </label>
        }>
          {!keys ? <Empty>Loading…</Empty> : keys.length === 0 ? <Empty>No keys yet.</Empty> : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-zinc-500">
                <tr><th className="pb-2">Person</th><th>Key</th><th>Sees</th><th>Last used</th><th>Expires</th><th /></tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {keys.map((k) => editing === k.id ? (
                  <tr key={k.id}>
                    <td className="py-2">{k.email}</td>
                    <td><input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} className={`${inputCls} w-40!`} /></td>
                    <td><select value={edit.scope} onChange={(e) => setEdit({ ...edit, scope: e.target.value })} className={`${inputCls} w-36!`}>
                      <option value="own">own projects</option><option value="all">all projects</option></select></td>
                    <td colSpan={2}><select value={edit.expiry} onChange={(e) => setEdit({ ...edit, expiry: e.target.value })} className={`${inputCls} w-44!`}>
                      <option value="keep">keep expiry</option><option value="never">never expires</option>
                      <option value="30">30 days from now</option><option value="90">90 days from now</option><option value="365">1 year from now</option></select></td>
                    <td className="space-x-2 text-right whitespace-nowrap"><Button onClick={() => save(k)}>Save</Button><Button variant="ghost" onClick={() => setEditing(null)}>Cancel</Button></td>
                  </tr>
                ) : (
                  <tr key={k.id} className={k.status !== "active" ? "text-zinc-400" : ""}>
                    <td className="py-2"><div>{k.user_name || k.email}</div><div className="text-xs text-zinc-400">{k.user_name && `${k.email} · `}{k.workspace} · {k.role}</div></td>
                    <td><span className="font-mono">{k.prefix}…</span> {k.name}{k.status !== "active" && <span className="ml-1 text-xs">({k.status})</span>}</td>
                    <td><span className="rounded bg-zinc-100 px-1.5 text-xs text-zinc-600">{k.scope === "own" ? "own projects" : "all projects"}</span></td>
                    <td className="text-zinc-500">{ago(k.last_used_at)}</td>
                    <td className="text-zinc-500">{k.expires_at ? new Date(k.expires_at).toLocaleDateString() : "never"}</td>
                    <td className="space-x-3 text-right whitespace-nowrap">
                      {k.status === "active" && <>
                        <button className="text-xs text-zinc-600 hover:underline" onClick={() => { setEditing(k.id); setEdit({ name: k.name, scope: k.scope, expiry: "keep" }); }}>Edit</button>
                        <button className="text-xs text-zinc-600 hover:underline" onClick={() => { setF({ ...f, who: k.user_id, name: "api key" }); setTab("new"); }}>New key</button>
                        <button className="text-xs text-red-600 hover:underline" onClick={() => remove(k)}>Remove</button>
                      </>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
      {tab === "new" && (
        <Card title="Generate a key">
          <form onSubmit={generate} className="grid max-w-xl gap-3 text-sm">
            <label className="grid gap-1"><span className="font-medium">For</span>
              <select value={f.who} onChange={(e) => setF({ ...f, who: e.target.value })} className={inputCls}>
                <option value="new">A new person…</option>
                {people.map((p) => <option key={p.user_id} value={p.user_id}>{p.email} ({p.workspace})</option>)}
              </select>
            </label>
            {f.who === "new" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <input required type="email" placeholder="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} className={inputCls} />
                  <input placeholder="name" value={f.person_name} onChange={(e) => setF({ ...f, person_name: e.target.value })} className={inputCls} />
                </div>
                <select value={f.workspace === "own" ? "own" : f.role} onChange={(e) => setF({ ...f, workspace: e.target.value === "own" ? "own" : "join", role: e.target.value === "own" ? f.role : e.target.value })} className={inputCls}>
                  <option value="own">Their own workspace</option>
                  <option value="member">Join this org as member</option>
                  <option value="viewer">Join this org as viewer</option>
                  <option value="admin">Join this org as admin</option>
                </select>
              </>
            )}
            <div className="grid grid-cols-3 gap-3">
              <input required placeholder="key name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className={inputCls} />
              <select value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })} className={inputCls}>
                <option value="own">Sees its own projects</option><option value="all">Sees all their projects</option>
              </select>
              <select value={f.days} onChange={(e) => setF({ ...f, days: e.target.value })} className={inputCls}>
                <option value="">Never expires</option><option value="30">30 days</option><option value="90">90 days</option><option value="365">1 year</option>
              </select>
            </div>
            <div><Button type="submit">Generate key</Button></div>
            <p className="text-xs text-zinc-500">The key is shown once. Send it to the person yourself; Ancore doesn&apos;t email it.</p>
          </form>
        </Card>
      )}
    </section>
  );
}

// --- credits -----------------------------------------------------------------------------------

interface Dep {
  id: string; tx_hash: string; from: string; usdc: number; amount: number; symbol: string; chain: string; chain_name: string;
  status: string; created_at: string; url: string; email?: string | null;
}
interface ChainInfo {
  key: string; kind: "evm" | "solana"; name: string; symbol: string; token: string; decimals: number; chain_id: number | null;
  deposit_address: string; confirmations: number | null; explorer: string; cluster: string | null; public_rpc: string;
}
interface CreditInfo {
  enabled: boolean; exempt: boolean; balance_usd: number; markup: number; min_start_usd: number; min_deposit_usd: number;
  charged_kinds: string[]; wallets: { address: string; kind: "evm" | "solana" }[]; deposits: Dep[];
  prices: { training: string; platform_fee_pct: number; gpu_hourly_usd: number[]; min_run_usd: number; deploy_usd: number; per_mtok_usd: number; serving_hour_usd: number };
  network: string; default_chain: string | null; chains: ChainInfo[];
  entries: { id: number; usd: number; kind: string; note: string; run_id: string | null; status: string | null; live: boolean; created_at: string }[];
}

type Eth = { request: (a: { method: string; params?: unknown[] }) => Promise<unknown> };
const eth = (): Eth | null => (typeof window !== "undefined" ? ((window as unknown as { ethereum?: Eth }).ethereum ?? null) : null);
type Sol = { connect: () => Promise<{ publicKey: { toString(): string } }>; signMessage: (m: Uint8Array, enc: string) => Promise<{ signature: Uint8Array }> };
const sol = (): Sol | null => (typeof window !== "undefined" ? ((window as unknown as { solana?: Sol }).solana ?? null) : null);

async function switchChain(c: ChainInfo) {
  const e = eth()!;
  const hex = "0x" + (c.chain_id ?? 1).toString(16);
  try {
    await e.request({ method: "wallet_switchEthereumChain", params: [{ chainId: hex }] });
  } catch {
    await e.request({ method: "wallet_addEthereumChain", params: [{
      chainId: hex, chainName: c.name, nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
      rpcUrls: [c.public_rpc], blockExplorerUrls: [c.explorer],
    }] });
  }
}

const B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
function toB58(bytes: Uint8Array): string {
  let n = BigInt("0x" + (Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("") || "0"));
  let out = "";
  while (n > BigInt(0)) { out = B58[Number(n % BigInt(58))] + out; n /= BigInt(58); }
  for (const b of bytes) { if (b === 0) out = "1" + out; else break; }
  return out;
}

const DEP_BADGE: Record<string, string> = { credited: "succeeded", pending: "pending", unmatched: "failed", too_small: "failed" };

const CHAIN_DOT: Record<string, string> = { robinhood: "#CCFF00", ethereum: "#627EEA", base: "#0052FF", solana: "#9945FF" };

export function CreditsPage() {
  const { data, reload } = useApi<CreditInfo>("/v1/credits", 5000);
  const [picked, setPicked] = useState<string | null>(null);
  const [amount, setAmount] = useState("20");
  const [tx, setTx] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  if (!data) return <Empty>Loading…</Empty>;
  const c = data.chains.find((x) => x.key === (picked ?? data.default_chain)) ?? data.chains[0];
  const mine = (data.wallets ?? []).filter((w) => !c || w.kind === c.kind);
  const hasWallet = c?.kind === "solana" ? Boolean(sol()) : Boolean(eth());
  const symbols = [...new Set(data.chains.map((x) => x.symbol))].join(" or ");

  async function run(label: string, f: () => Promise<void>) {
    setBusy(label); setErr(null); setNote(null);
    try { await f(); } catch (e) { setErr(msg(e)); } finally { setBusy(null); reload(); }
  }
  async function linkEvm() {
    const accounts = (await eth()!.request({ method: "eth_requestAccounts" })) as string[];
    const address = accounts[0];
    const ch = await post<{ message: string; token: string }>("/v1/credits/wallets/challenge", { address, kind: "evm" });
    const signature = (await eth()!.request({ method: "personal_sign", params: [ch.message, address] })) as string;
    const r = await post<{ earlier_deposits_found: number }>("/v1/credits/wallets", { token: ch.token, message: ch.message, signature });
    setNote(`Linked ${address.slice(0, 6)}…${address.slice(-4)} for Robinhood Chain, Ethereum and Base` + (r.earlier_deposits_found ? `; found ${r.earlier_deposits_found} earlier deposit(s)` : ""));
  }
  async function linkSolana() {
    const { publicKey } = await sol()!.connect();
    const address = publicKey.toString();
    const ch = await post<{ message: string; token: string }>("/v1/credits/wallets/challenge", { address, kind: "solana" });
    const { signature } = await sol()!.signMessage(new TextEncoder().encode(ch.message), "utf8");
    const r = await post<{ earlier_deposits_found: number }>("/v1/credits/wallets", { token: ch.token, message: ch.message, signature: toB58(signature) });
    setNote(`Linked ${address.slice(0, 4)}…${address.slice(-4)} for Solana` + (r.earlier_deposits_found ? `; found ${r.earlier_deposits_found} earlier deposit(s)` : ""));
  }
  async function sendEvm() {
    const accounts = (await eth()!.request({ method: "eth_requestAccounts" })) as string[];
    const from = accounts[0].toLowerCase();
    if (!mine.some((w) => w.address === from)) throw new Error("link this wallet first (so the payment counts for you)");
    await switchChain(c);
    const units = BigInt(Math.round(Number(amount) * 10 ** c.decimals));
    const dataHex = "0xa9059cbb" + c.deposit_address.slice(2).padStart(64, "0") + units.toString(16).padStart(64, "0");  // transfer(to, amount)
    const hash = (await eth()!.request({ method: "eth_sendTransaction", params: [{ from, to: c.token, data: dataHex }] })) as string;
    setTx(hash);
    setNote(`Sent. The credit appears here once ${c.name} has confirmed it.`);
    for (let i = 0; i < 30; i++) {
      await new Promise((r) => setTimeout(r, 4000));
      try { await post("/v1/credits/deposits", { tx_hash: hash, chain: c.key }); break; } catch { /* not mined yet */ }
    }
  }
  const solanaPay = c?.kind === "solana"
    ? `solana:${c.deposit_address}?amount=${Number(amount) || 0}&spl-token=${c.token}&label=Ancore&message=${encodeURIComponent("Ancore credit")}`
    : "";

  return (
    <>
      <PageHeader title="Credits" sub={data.enabled
        ? `Training, deployments and serving use credit. 1 ${symbols} = $1 of credit.`
        : "Credits are off on this server: runs aren't charged."} />
      <div className="space-y-6">
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="rounded-xl border border-zinc-200 bg-white p-5">
            <div className="text-xs uppercase text-zinc-500">Balance</div>
            <div className={`mt-1 text-3xl font-semibold tabular-nums ${data.balance_usd <= 0 && !data.exempt ? "text-red-600" : ""}`}>${data.balance_usd.toFixed(2)}</div>
            {data.exempt && <div className="mt-1 text-xs text-zinc-500">You aren&apos;t charged (owner/admin)</div>}
            {data.enabled && (
              <table className="mt-4 w-full text-sm">
                <tbody className="divide-y divide-zinc-100">
                  <tr><td className="py-1.5 align-top text-zinc-500">Training, evals, promotions</td><td className="text-right">
                    <span className="font-medium">GPU cost per hour</span> + {data.prices.platform_fee_pct}% platform fee
                    <div className="text-xs text-zinc-400">
                      {data.prices.gpu_hourly_usd.length > 0 && <>GPU pool: {data.prices.gpu_hourly_usd.length > 1
                        ? `$${data.prices.gpu_hourly_usd[0]}–$${data.prices.gpu_hourly_usd[data.prices.gpu_hourly_usd.length - 1]}`
                        : `$${data.prices.gpu_hourly_usd[0]}`} per hour · </>}
                      at least ${data.prices.min_run_usd.toFixed(2)} a run · ${data.min_start_usd.toFixed(2)} needed to start
                    </div></td></tr>
                  <tr><td className="py-1.5 text-zinc-500">New deployment</td><td className="text-right">${data.prices.deploy_usd.toFixed(2)} once</td></tr>
                  <tr><td className="py-1.5 text-zinc-500">Requests</td><td className="text-right">${data.prices.per_mtok_usd.toFixed(2)} / 1M tokens</td></tr>
                  <tr><td className="py-1.5 text-zinc-500">Serving machine</td><td className="text-right">${data.prices.serving_hour_usd.toFixed(2)} / hour<div className="text-xs text-zinc-400">paid by whoever starts it</div></td></tr>
                </tbody>
              </table>
            )}
          </div>
          <div className="rounded-xl border border-zinc-200 bg-white p-5 lg:col-span-2">
            <div className="mb-3 text-sm font-medium">Add credit</div>
            {!c ? <p className="text-sm text-zinc-500">Deposits aren&apos;t set up on this server yet.</p> : (
              <div className="space-y-4 text-sm">
                <div className="flex flex-wrap gap-2" role="tablist">
                  {data.chains.map((x) => (
                    <button key={x.key} role="tab" aria-selected={x.key === c.key}
                      onClick={() => { setPicked(x.key); setTx(""); setNote(null); setErr(null); setCopied(false); }}
                      className={`flex items-center gap-2 rounded-lg border px-3 py-1.5 transition ${x.key === c.key
                        ? "border-ember-500 bg-ember-50 font-medium text-zinc-900 dark:bg-ember-500/10 dark:text-zinc-100"
                        : "border-zinc-200 text-zinc-600 hover:border-zinc-300"}`}>
                      <span className="h-2.5 w-2.5 rounded-full" style={{ background: CHAIN_DOT[x.key] ?? "#999" }} />
                      {x.name.replace(/ \(testnet\)$/, "")} <span className="text-xs text-zinc-500">{x.symbol}</span>
                      {x.key === data.default_chain && <span className="rounded bg-zinc-100 px-1 text-[10px] uppercase text-zinc-500 dark:bg-zinc-800">default</span>}
                    </button>
                  ))}
                </div>
                <ol className="list-decimal space-y-3 pl-5">
                  <li>
                    <b>Link your {c.kind === "solana" ? "Solana" : "EVM"} wallet</b> (one time): sign a message to prove it&apos;s yours. Only {c.symbol} from linked wallets is credited to you.
                    {c.kind === "evm" && <span className="text-zinc-500"> One EVM wallet counts on Robinhood Chain, Ethereum and Base.</span>}
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      {mine.map((w) => (
                        <span key={w.address} className="rounded-full bg-zinc-100 px-2.5 py-0.5 font-mono text-xs dark:bg-zinc-800">{w.address.slice(0, 6)}…{w.address.slice(-4)}
                          <button className="ml-1.5 text-zinc-400 hover:text-zinc-700" title="Unlink" onClick={() => run("unlink", async () => { await del(`/v1/credits/wallets/${w.address}`); })}>×</button>
                        </span>
                      ))}
                      {hasWallet ? <Button variant="ghost" onClick={() => run("link", c.kind === "solana" ? linkSolana : linkEvm)} disabled={!!busy}>{busy === "link" ? "Check your wallet…" : "Connect & link wallet"}</Button>
                        : <span className="text-xs text-zinc-500">{c.kind === "solana" ? "Install Phantom, Solflare or Backpack in this browser to link a Solana wallet." : "Install MetaMask, Coinbase Wallet or Rabby in this browser to link it."}</span>}
                    </div>
                  </li>
                  <li>
                    <b>Send {c.symbol} on {c.name}</b> (minimum ${data.min_deposit_usd}) to:
                    <div className="mt-1 flex flex-wrap items-center gap-2">
                      <code className="break-all rounded bg-zinc-100 px-2 py-1 text-xs dark:bg-zinc-800">{c.deposit_address}</code>
                      <button className="text-xs text-ember-500 hover:underline" onClick={() => { navigator.clipboard.writeText(c.deposit_address); setCopied(true); }}>{copied ? "Copied" : "Copy"}</button>
                    </div>
                    {mine.length > 0 && (
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <span className="text-zinc-500">or {c.kind === "solana" ? "pay with your Solana wallet" : "send from your wallet"}: $</span>
                        <input type="number" min={data.min_deposit_usd} value={amount} onChange={(e) => setAmount(e.target.value)} className={`${inputCls} w-24!`} />
                        {[10, 20, 50].map((v) => <button key={v} onClick={() => setAmount(String(v))} className="rounded-lg border border-zinc-200 px-2 py-0.5 text-xs">${v}</button>)}
                        {c.kind === "solana"
                          ? <a href={solanaPay} className="rounded-lg bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-700">Pay {Number(amount || 0)} {c.symbol}</a>
                          : hasWallet && <Button onClick={() => run("send", sendEvm)} disabled={!!busy}>{busy === "send" ? "Sending…" : `Send ${Number(amount || 0)} ${c.symbol}`}</Button>}
                      </div>
                    )}
                    <p className="mt-1 text-xs text-zinc-500">
                      Only {c.symbol} on {c.name} (token <span className="font-mono">{c.token.slice(0, 10)}…</span>). Other tokens or networks can&apos;t be credited.
                      {c.kind === "evm" && " You pay the network fee in ETH."}
                      {c.kind === "solana" && " The Pay button opens your Solana wallet (Solana Pay)."}
                    </p>
                  </li>
                  <li>
                    <b>Credit arrives by itself</b> {c.kind === "solana" ? "once the transfer is finalized (about 15 seconds)" : `after ${c.confirmations} confirmations`}. In a hurry? Paste your transaction {c.kind === "solana" ? "signature" : "hash"}:
                    <div className="mt-2 flex gap-2">
                      <input value={tx} onChange={(e) => setTx(e.target.value.trim())} placeholder={c.kind === "solana" ? "5xYz…" : "0x…"} className={`${inputCls} max-w-md! font-mono text-xs`} />
                      <Button variant="ghost" disabled={!tx || !!busy} onClick={() => run("claim", async () => {
                        const r = await post<Dep[]>("/v1/credits/deposits", { tx_hash: tx, chain: c.key });
                        setNote(r.map((d) => `${d.amount} ${d.symbol}: ${d.status === "pending" ? "waiting for confirmations" : d.status}`).join("; "));
                      })}>Check</Button>
                    </div>
                  </li>
                </ol>
                {note && <p className="rounded-lg bg-green-50 p-2 text-green-800">{note}</p>}
                <ErrorNote error={err} />
              </div>
            )}
          </div>
        </div>
        <Card title="Deposits">
          {data.deposits.length === 0 ? <Empty>No deposits yet.</Empty> : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">When</th><th>Amount</th><th>Chain</th><th>From</th><th>Status</th><th /></tr></thead>
              <tbody className="divide-y divide-zinc-100">
                {data.deposits.map((d) => (
                  <tr key={d.id}>
                    <td className="py-2 text-zinc-500">{ago(d.created_at)}</td><td className="font-mono">{d.amount} {d.symbol}</td>
                    <td className="text-zinc-600">{d.chain_name}</td>
                    <td className="font-mono text-xs">{d.from.slice(0, 6)}…{d.from.slice(-4)}</td>
                    <td><Badge status={DEP_BADGE[d.status] ?? d.status} /> <span className="text-xs text-zinc-500">{d.status === "too_small" ? "below the minimum" : d.status}</span></td>
                    <td className="text-right"><a href={d.url} target="_blank" rel="noreferrer" className="text-xs text-ember-500 hover:underline">View on explorer</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title="History">
          {data.entries.length === 0 ? <Empty>No credit changes yet.</Empty> : (
            <table className="w-full text-sm">
              <tbody className="divide-y divide-zinc-100">
                {data.entries.map((e) => (
                  <tr key={e.id} className={e.live ? "bg-amber-50/60 dark:bg-amber-500/5" : ""}>
                    <td className="py-2 text-zinc-500">{ago(e.created_at)}</td>
                    <td>{e.kind}</td>
                    <td>{e.run_id ? <Link className="text-ember-500 hover:underline" href={`/runs/${e.run_id}`}>{e.note}</Link> : e.note}</td>
                    <td className="whitespace-nowrap">
                      {e.live ? (
                        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-300">
                          <span className="relative flex h-2 w-2"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-75" />
                            <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-500" /></span>
                          {e.status === "running" || e.status === "provisioning" ? "running, still counting" : "today, still counting"}
                        </span>
                      ) : e.status ? <Badge status={e.status} /> : null}
                    </td>
                    <td className={`text-right font-mono ${e.usd < 0 ? "text-red-600" : "text-green-700"}`}>{e.usd < 0 ? "-" : "+"}${Math.abs(e.usd).toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    </>
  );
}

export function AdminCredits() {
  const { data, error, reload } = useApi<{ people: { user_id: string; email: string; workspace: string; exempt: boolean; balance_usd: number }[];
    deposits: Dep[] }>("/v1/org/credits", 30000);
  const [grantTo, setGrantTo] = useState<string | null>(null);
  const [usd, setUsd] = useState("10");
  const [note, setNote] = useState("");
  const [assign, setAssign] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  if (error) return null;
  return (
    <Card title="Credits">
      <ErrorNote error={err} />
      {!data ? <Empty>Loading…</Empty> : (
        <>
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Person</th><th>Balance</th><th /></tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {data.people.map((p) => (
                <tr key={p.user_id}>
                  <td className="py-2">{p.email} <span className="text-xs text-zinc-400">{p.workspace}</span></td>
                  <td className="font-mono">${p.balance_usd.toFixed(2)}{p.exempt && <span className="ml-1 font-sans text-xs text-zinc-400">not charged</span>}</td>
                  <td className="text-right">
                    {grantTo === p.user_id ? (
                      <span className="flex items-center justify-end gap-2">
                        <input value={usd} onChange={(e) => setUsd(e.target.value)} className={`${inputCls} w-20!`} title="negative takes credit away" />
                        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="note" className={`${inputCls} w-40!`} />
                        <Button onClick={async () => {
                          try { await post("/v1/org/credits/grant", { user_id: p.user_id, usd: Number(usd), note }); setGrantTo(null); setNote(""); reload(); }
                          catch (x) { setErr(msg(x)); }
                        }}>Save</Button>
                        <Button variant="ghost" onClick={() => setGrantTo(null)}>Cancel</Button>
                      </span>
                    ) : <button className="text-xs text-ember-500 hover:underline" onClick={() => setGrantTo(p.user_id)}>Add / remove credit</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {data.deposits.length > 0 && (
            <div className="mt-5 text-sm">
              <div className="mb-1 font-medium">Deposits</div>
              {data.deposits.slice(0, 20).map((d) => (
                <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-100 py-1.5">
                  <span><span className="font-mono">{d.amount} {d.symbol}</span> on {d.chain_name} from <span className="font-mono text-xs">{d.from.slice(0, 8)}…</span> · {d.email ?? "unknown wallet"} · {ago(d.created_at)}
                    {" "}<a href={d.url} target="_blank" rel="noreferrer" className="text-xs text-ember-500 hover:underline">tx</a></span>
                  {d.status === "unmatched" ? (
                    <span className="flex items-center gap-2">
                      <select value={assign[d.id] ?? ""} onChange={(e) => setAssign({ ...assign, [d.id]: e.target.value })} className={`${inputCls} w-56!`}>
                        <option value="">Credit it to…</option>
                        {data.people.map((p) => <option key={p.user_id} value={p.user_id}>{p.email}</option>)}
                      </select>
                      <Button disabled={!assign[d.id]} onClick={async () => {
                        try { await post(`/v1/org/credits/deposits/${d.id}/assign`, { user_id: assign[d.id] }); reload(); } catch (x) { setErr(msg(x)); }
                      }}>Assign</Button>
                    </span>
                  ) : <Badge status={DEP_BADGE[d.status] ?? d.status} />}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Card>
  );
}
