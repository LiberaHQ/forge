"use client";

import Link from "next/link";
import { GpuPicker } from "./gpupicker";
import { useEffect, useState } from "react";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote, ago, duration, inputCls } from "@/components/ui";
import { api, del, evalResult, getCreds, post, put, type Deployment, type Usage, type Dataset, type Run, type Secret } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { DropZone } from "@/components/DropZone";
import { pickCode } from "@/lib/match";
import MetricChart from "./MetricChart";
import { DeploymentVersions } from "./more";

const EXAMPLE_SPEC = {
  model: "Qwen/Qwen3-0.6B",
  dataset: "wp",
  load_in_4bit: false,
  precision: "fp16",
  lora_r: 16,
  lora_alpha: 32,
  learning_rate: 0.0002,
  epochs: 1,
  per_device_batch_size: 4,
  grad_accum_steps: 4,
  max_seq_length: 512,
};

interface Estimate {
  estimate: { steps: number | null; seconds: number; gpu_usd: number; credit_usd: number; basis: string } | null;
  charged: boolean; balance_usd: number; blocked: string | null;
}

/** "About 6 min of GPU = $0.01 of credit (you have $4.20)", before anything that uses the GPU starts. Says so plainly
 * when the credit won't cover it. */
export function CostLine({ projectId, kind, spec, what = "this" }: {
  projectId: string; kind: Run["kind"]; spec: Record<string, unknown> | null; what?: string;
}) {
  const [est, setEst] = useState<Estimate | null>(null);
  const key = JSON.stringify(spec);
  useEffect(() => {
    if (!spec) return;
    const t = setTimeout(async () => {
      try { setEst(await post<Estimate>(`/v1/projects/${projectId}/runs/estimate`, { kind, spec })); } catch { setEst(null); }
    }, 400);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, kind, key]);
  if (!spec || !est?.estimate) return null;
  const e = est.estimate;
  const mins = Math.max(1, Math.round(e.seconds / 60));
  return (
    <div className={`rounded-lg border px-3 py-2 text-sm ${est.blocked ? "border-red-200 bg-red-50 text-red-800 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200" : "border-zinc-200 bg-zinc-50 text-zinc-700 dark:border-[#2c2e35] dark:bg-[#1c1d22] dark:text-zinc-300"}`}>
      Before you start: {what} takes about <b>{mins} min</b> of GPU
      {e.steps ? <> ({e.steps} steps)</> : null}
      {est.charged ? <> and costs about <b>${e.credit_usd.toFixed(2)}</b> of credit. You have ${est.balance_usd.toFixed(2)}.</>
        : e.gpu_usd > 0 ? <> (about ${e.gpu_usd.toFixed(3)} of GPU time).</> : "."}
      <div className="text-xs text-zinc-500">Estimate: {e.basis}. You&apos;re charged for the real time used.</div>
      {est.blocked && <div className="mt-1 font-medium">Not enough credit: <Link href="/credits" className="underline">add credit</Link> first.</div>}
    </div>
  );
}

export function Runs({ projectId, kinds, title }: { projectId: string; kinds: Run["kind"][]; title: string }) {
  const { data: all, error, reload } = useApi<Run[]>(`/v1/projects/${projectId}/runs`, 5000);
  const runs = all ? all.filter((r) => kinds.includes(r.kind)) : null;
  const anyQueued = (runs ?? []).some((r) => r.status === "queued");
  const { data: queue } = useApi<QueueInfo>(anyQueued ? `/v1/projects/${projectId}/queue` : null, 5000);
  const isEval = kinds.includes("eval");
  const canTrain = kinds.includes("sft");  // the New run form makes training runs only
  // eval and regrade ("grade") runs share the Evals page
  const [showNew, setShowNew] = useState(false);
  const [kind, setKind] = useState<Run["kind"]>("sft");
  const [spec, setSpec] = useState(JSON.stringify(EXAMPLE_SPEC, null, 2));
  const [formError, setFormError] = useState<string | null>(null);
  const [est, setEst] = useState<Estimate | null>(null);
  const [grpoSpec, setGrpoSpec] = useState<Record<string, unknown> | null>(null);
  const [gpu, setGpu] = useState("");

  useEffect(() => {
    if (!showNew) return;
    const t = setTimeout(async () => {
      try {
        const body = kind === "grpo" ? grpoSpec : JSON.parse(spec);
        setEst(body ? await post<Estimate>(`/v1/projects/${projectId}/runs/estimate`, { kind, spec: body }) : null);
      } catch { setEst(null); }
    }, 500);
    return () => clearTimeout(t);
  }, [showNew, kind, spec, grpoSpec, projectId]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    let parsed: unknown;
    if (kind === "grpo") {
      if (!grpoSpec) { setFormError("Pick a dataset, environment and grader first."); return; }
      parsed = grpoSpec;
    } else {
      try {
        parsed = JSON.parse(spec);
      } catch {
        setFormError("The spec isn't valid JSON.");
        return;
      }
    }
    try {
      await post(`/v1/projects/${projectId}/runs`, { kind, spec: gpu ? { ...(parsed as object), gpu } : parsed });
      setFormError(null);
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <ErrorNote error={error} />
      <Card title={title} actions={
        <div className="flex items-center gap-4 text-sm">
          {isEval && <Link href={`/compare?project=${projectId}`} className="hover:underline">Compare evals</Link>}
          {(canTrain || isEval) && <Button variant="ghost" onClick={() => setShowNew((v) => !v)}>{showNew ? "Close" : isEval ? "New eval" : "New run"}</Button>}
        </div>}>
        {runs === null ? <Empty>Loading…</Empty> : runs.length === 0 ? (isEval ? (
          <Empty title="No evals yet" action={<>
            <Button onClick={() => setShowNew(true)}>New eval</Button>
            <ActionLink variant="ghost" href={`/projects/${projectId}/code`}>Upload your code</ActionLink>
            <ActionLink variant="ghost" href="/docs/evals" external>How evals work</ActionLink>
          </>}>
            An eval scores a model on your own tasks, so you know whether training helped. It runs your project&apos;s
            code (agent, environment and grader), so upload that first if you haven&apos;t.
          </Empty>
        ) : canTrain ? (
          <Empty title="No training runs yet" action={<>
            <Button onClick={() => setShowNew(true)}>New run</Button>
            <ActionLink variant="ghost" href={`/projects/${projectId}/datasets`}>Upload a dataset</ActionLink>
            <ActionLink variant="ghost" href="/docs/training" external>How training works</ActionLink>
          </>}>
            Training teaches a base model from your examples. Upload a dataset, then start a run: you&apos;ll see how
            long it takes and what it costs before it starts.
          </Empty>
        ) : (
          <Empty title="No pipeline runs yet" action={<ActionLink variant="ghost" href="/docs/pipelines" external>How pipelines work</ActionLink>}>
            Pipelines build datasets with your own code. Start one from the CLI with <code>ancore pipelines run</code>.
          </Empty>
        )) : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500">
              <tr><th className="pb-2">Run</th><th>Kind</th><th>Model</th><th>Status</th>{isEval && <th>Score</th>}<th>Duration</th><th>Created</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {runs.map((r) => (
                <tr key={r.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                  <td className="py-2 font-mono">
                    <Link href={`/runs/${r.id}`} className="text-ember-500 underline-offset-2 hover:underline">{r.id.slice(0, 8)}</Link>
                  </td>
                  <td>{r.kind}</td>
                  <td className="text-zinc-600 dark:text-zinc-400">
                    {r.spec.checkpoint_id ? `ckpt ${String(r.spec.checkpoint_id).slice(0, 8)}` : String(r.spec.model ?? "—")}
                  </td>
                  <td><Badge status={r.status} />{r.status === "queued" && <QueueNote q={queue} id={r.id} />}</td>
                  {isEval && <td className="font-mono">{evalResult(r)?.mean_score.toFixed(3) ?? "—"}</td>}
                  <td>{duration(r.started_at, r.finished_at)}</td>
                  <td className="text-zinc-500">{ago(r.created_at)}</td>
                  <td className="text-right">
                    {["queued", "provisioning", "running"].includes(r.status) && (
                      <button className="rounded-md border border-red-200 px-2 py-0.5 text-xs font-medium text-red-700 hover:bg-red-50"
                        onClick={async () => {
                          if (!confirm(`Stop ${r.kind} run ${r.id.slice(0, 8)}? The worker stops it on the GPU; progress since the last checkpoint is lost.`)) return;
                          try { await post(`/v1/runs/${r.id}/cancel`); reload(); }
                          catch (err) { alert(err instanceof Error ? err.message : String(err)); }
                        }}>
                        Stop
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {showNew && isEval && <NewEval projectId={projectId} runs={all ?? []} onDone={() => { setShowNew(false); reload(); }} />}
      {showNew && canTrain && <Card title="New training run">
        <form onSubmit={create} className="space-y-3">
          <p className="text-sm text-zinc-500">
            The run is queued; the worker (uv run python -m ancore_worker) starts it on your GPU machine.
          </p>
          <select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value as Run["kind"])}>
            <option value="sft">SFT (supervised fine-tuning)</option>
            <option value="grpo">GRPO (reinforcement learning: your grader&apos;s score is the reward)</option>
            <option value="distill">Distill (needs teacher: base_url, model, api_key_secret in the spec)</option>
          </select>
          <GpuPicker value={gpu} onChange={setGpu} what="training run" />
          {kind === "grpo" ? <GrpoFields projectId={projectId} onSpec={setGrpoSpec} /> : (
          <textarea className={`${inputCls} h-64 font-mono text-xs`} value={spec}
            onChange={(e) => setSpec(e.target.value)} spellCheck={false} />)}
          {est?.estimate && (
            <div className={`rounded-lg border px-3 py-2 text-sm ${est.blocked ? "border-red-200 bg-red-50 text-red-800" : "border-zinc-200 bg-zinc-50 text-zinc-700"}`}>
              Estimated: <b>{est.estimate.steps} steps</b>, about <b>{Math.max(1, Math.round(est.estimate.seconds / 60))} min</b> of GPU
              {est.charged ? <> = <b>${est.estimate.credit_usd.toFixed(2)}</b> of credit (you have ${est.balance_usd.toFixed(2)})</>
                : est.estimate.gpu_usd > 0 ? <> (${est.estimate.gpu_usd.toFixed(3)} GPU cost)</> : null}
              <div className="text-xs text-zinc-500">{est.estimate.basis}</div>
              {est.blocked && <div className="mt-1">{est.blocked}</div>}
            </div>
          )}
          <ErrorNote error={formError} />
          <Button type="submit" disabled={Boolean(est?.blocked)}>Queue run</Button>
        </form>
      </Card>}
    </div>
  );
}

export function Datasets({ projectId }: { projectId: string }) {
  const { data: datasets, error, reload } = useApi<Dataset[]>(`/v1/projects/${projectId}/datasets`);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Dataset["kind"]>("train");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ name: string; rows: unknown[] } | null>(null);

  async function upload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    if (!file) return;
    setFormError(null);
    try {
      setBusy("Registering…");
      const existing = datasets?.find((d) => d.name === name.trim());
      const d = existing ?? (await post<Dataset>(`/v1/projects/${projectId}/datasets`, { name: name.trim(), kind }));
      setBusy("Uploading…");
      const link = await post<{ url: string }>(`/v1/datasets/${d.id}/upload`);
      const res = await fetch(link.url, { method: "PUT", body: file }); // the signed link is the permission
      if (!res.ok) throw new Error(`upload failed (HTTP ${res.status})`);
      setBusy("Checking every line…");
      const done = await post<Dataset>(`/v1/datasets/${d.id}/finalize`);
      if (done.status !== "ready") setFormError(done.error ?? "the server rejected the file");
      setName("");
      setFile(null);
      form.reset();
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function showPreview(d: Dataset) {
    if (preview?.name === d.name) return setPreview(null);
    try {
      setPreview({ name: d.name, rows: await api<unknown[]>(`/v1/datasets/${d.id}/preview?limit=20`) });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <ErrorNote error={error} />
      <Card title="Datasets">
        {datasets === null ? <Empty>Loading…</Empty> : datasets.length === 0 ? (
          <Empty title="No datasets yet" action={<>
            <ActionLink href="#upload">Upload a dataset</ActionLink>
            <a href="/samples/chat-sample.jsonl" download className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium hover:bg-zinc-100 dark:border-[#34373f] dark:hover:bg-[#2a2d35]">Download a sample file</a>
          </>}>
            A dataset is the examples your model learns from (or is tested on): a .jsonl file with one chat per line.
            Download the sample to see the format.
          </Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500">
              <tr><th className="pb-2">Name</th><th>Kind</th><th>Status</th><th>Rows</th><th>Created</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {datasets.map((d) => (
                <tr key={d.id} className="align-top">
                  <td className="py-2 font-medium">{d.name}</td>
                  <td>{d.kind}</td>
                  <td>
                    <Badge status={d.status} />
                    {d.error && <div className="mt-2 max-w-md"><ErrorNote error={d.error} pid={projectId} /></div>}
                  </td>
                  <td>{d.row_count?.toLocaleString() ?? "—"}</td>
                  <td className="text-zinc-500">{ago(d.created_at)}</td>
                  <td className="space-x-3 text-right">
                    {d.status === "ready" && (
                      <button className="text-xs hover:underline" onClick={() => showPreview(d)}>
                        {preview?.name === d.name ? "Hide" : "Preview"}
                      </button>
                    )}
                    <button className="text-xs text-red-600 hover:underline"
                      onClick={async () => { if (confirm(`Delete dataset ${d.name}?`)) { await del(`/v1/datasets/${d.id}`); reload(); } }}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {preview && (
          <div className="mt-4">
            <div className="mb-2 text-xs uppercase text-zinc-500">First {preview.rows.length} rows of {preview.name}</div>
            <pre className="max-h-96 overflow-auto rounded-md bg-zinc-100 p-3 font-mono text-xs dark:bg-zinc-950">
              {preview.rows.map((r) => JSON.stringify(r)).join("\n")}
            </pre>
          </div>
        )}
      </Card>
      <div id="upload" className="scroll-mt-24" />
      <Card title="Upload a dataset">
        <form onSubmit={upload} className="space-y-3">
          <p className="text-sm text-zinc-500">
            A JSONL file: one <code>{"{\"messages\": [...]}"}</code> chat or <code>{"{\"prompt\", \"completion\"}"}</code> per line.
            Using an existing name replaces that dataset.
          </p>
          <div className="flex gap-3">
            <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)}
              placeholder="name, e.g. wp" required />
            <select className={`${inputCls} w-32!`} value={kind} onChange={(e) => setKind(e.target.value as Dataset["kind"])}>
              <option value="train">train</option>
              <option value="eval">eval</option>
            </select>
          </div>
          <DropZone accept=".jsonl,.json,application/x-ndjson" file={file} hint=".jsonl: one JSON object per line"
            onFile={(f) => { setFile(f); if (f && !name.trim()) setName(f.name.replace(/\.(jsonl|json)$/i, "").replace(/[^a-zA-Z0-9_-]+/g, "-")); }} />
          <ErrorNote error={formError} />
          <Button type="submit" disabled={!!busy || !file}>{busy ?? "Upload"}</Button>
        </form>
      </Card>
    </div>
  );
}

export function Secrets({ projectId }: { projectId: string }) {
  const { data: secrets, error, reload } = useApi<Secret[]>(`/v1/projects/${projectId}/secrets`);
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      await put(`/v1/projects/${projectId}/secrets/${encodeURIComponent(key.trim())}`, { value });
      setKey("");
      setValue("");
      setFormError(null);
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <ErrorNote error={error} />
      <Card title="Secrets">
        <p className="mb-3 text-sm text-zinc-500">
          Stored encrypted. Values are never shown again, only names. Runs get the secrets they need as environment variables.
        </p>
        {secrets === null ? <Empty>Loading…</Empty> : secrets.length === 0 ? (
          <Empty title="No secrets yet">
            Secrets hold API keys your code needs while it runs, such as a judge model&apos;s key. They&apos;re encrypted
            and never shown again. Add one below; most projects don&apos;t need any.
          </Empty>
        ) : (
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {secrets.map((s) => (
              <li key={s.key} className="flex items-center justify-between py-2 text-sm">
                <span className="font-mono">{s.key}</span>
                <span className="flex items-center gap-4 text-zinc-500">
                  updated {ago(s.updated_at)}
                  <button className="text-xs text-red-600 hover:underline"
                    onClick={async () => { if (confirm(`Delete secret ${s.key}?`)) { await del(`/v1/projects/${projectId}/secrets/${encodeURIComponent(s.key)}`); reload(); } }}>
                    Delete
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Add or replace a secret">
        <form onSubmit={save} className="space-y-3">
          <div className="flex gap-3">
            <input className={`${inputCls} font-mono`} value={key} onChange={(e) => setKey(e.target.value)}
              placeholder="HF_TOKEN" required pattern="[A-Za-z_][A-Za-z0-9_]*" title="Letters, numbers and underscores" />
            <input type="password" className={inputCls} value={value} onChange={(e) => setValue(e.target.value)}
              placeholder="value" required autoComplete="off" />
            <Button type="submit">Save</Button>
          </div>
          <ErrorNote error={formError} />
        </form>
      </Card>
    </div>
  );
}

const SAMPLING: { key: string; label: string; hint: string; step: string }[] = [
  { key: "repetition_penalty", label: "Repetition penalty", hint: "1.0 = off, 1.1 to 1.3 stops loops", step: "0.05" },
  { key: "temperature", label: "Temperature", hint: "0 = always the same answer", step: "0.1" },
  { key: "top_p", label: "Top p", hint: "0 to 1", step: "0.05" },
  { key: "max_tokens", label: "Max tokens", hint: "answer length cap", step: "1" },
];

function SamplingDefaults({ d, onSaved }: { d: Deployment; onSaved: () => void }) {
  const saved = JSON.stringify(d.defaults ?? {});
  const [vals, setVals] = useState<Record<string, string>>(() =>
    Object.fromEntries(SAMPLING.map((s) => [s.key, d.defaults?.[s.key] != null ? String(d.defaults[s.key]) : ""])));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = Object.fromEntries(Object.entries(vals).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]));
  const changed = JSON.stringify(next) !== saved;

  async function save() {
    setBusy(true); setErr(null);
    try {
      await api(`/v1/deployments/${d.id}`, { method: "PATCH", body: JSON.stringify({ defaults: next }) });
      onSaved();
    } catch (e) { setErr(String(e instanceof Error ? e.message : e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="mb-3 rounded-md border border-zinc-200 p-3">
      <p className="mb-2 text-sm font-medium">Sampling defaults
        <span className="ml-2 font-normal text-zinc-500">used when a request doesn&apos;t set them</span></p>
      <div className="flex flex-wrap items-end gap-3">
        {SAMPLING.map((s) => (
          <label key={s.key} className="text-xs text-zinc-500" title={s.hint}>
            {s.label}
            <input type="number" step={s.step} placeholder="server default" value={vals[s.key]}
              onChange={(e) => setVals({ ...vals, [s.key]: e.target.value })}
              className="mt-1 block w-32 rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm text-zinc-900" />
          </label>
        ))}
        <Button onClick={save} disabled={!changed || busy}>{busy ? "Saving…" : "Save"}</Button>
      </div>
      {err && <div className="mt-2"><ErrorNote error={err} /></div>}
    </div>
  );
}

export function Deployments({ projectId }: { projectId: string }) {
  const { data: deps, error, reload } = useApi<Deployment[]>(`/v1/projects/${projectId}/deployments`, 5000);
  const [copied, setCopied] = useState<string | null>(null);
  const url = getCreds().url;

  function curl(d: Deployment) {
    return `curl ${url}/v1/chat/completions \\\n  -H "Authorization: Bearer $ANCORE_API_KEY" -H "Content-Type: application/json" \\\n` +
      `  -d '{"model": "${d.model}", "messages": [{"role": "user", "content": "Hello"}]}'`;
  }

  return (
    <div className="space-y-6">
      <ErrorNote error={error} />
      {deps === null ? <Empty>Loading…</Empty> : deps.length === 0 ? (
        <Card title="Deployments">
          <Empty title="No deployments yet" action={<>
            <ActionLink href={`/projects/${projectId}/models`}>Deploy a trained model</ActionLink>
            <ActionLink variant="ghost" href={`/projects/${projectId}/training`}>Train one first</ActionLink>
          </>}>
            A deployment puts a model behind the API so your apps and Chat can use it. Promote a finished run&apos;s
            checkpoint on the Models page and deploy it, or deploy a base model above to try serving right away.
          </Empty>
        </Card>
      ) : deps.map((d) => (
        <Card key={d.id} title={<span className="font-mono normal-case text-zinc-900 dark:text-zinc-100">{d.model}</span>}
          actions={<div className="flex items-center gap-3"><Badge status={d.status} />
            {d.status === "ready" && <Link href={`/playground?model=${encodeURIComponent(d.model)}`} className="text-sm font-medium hover:underline">Try it</Link>}
            <Button variant="danger" onClick={async () => { if (confirm(`Take ${d.model} down?`)) { await del(`/v1/deployments/${d.id}`); reload(); } }}>
              Delete</Button></div>}>
          {d.error && <ErrorNote error={d.error} pid={projectId} />}
          <p className="mb-3 text-sm text-zinc-500">
            {d.checkpoint_id ? <>Checkpoint <span className="font-mono">{d.checkpoint_id.slice(0, 8)}</span> on {d.base_model}</>
              : <>Base model <span className="font-mono">{d.base_model}</span></>} · created {ago(d.created_at)}
            {d.status === "provisioning" && " · waiting for the serving manager to load it"}
            {d.serving_enabled === false
              ? <> · this model is disabled for serving; turn it on from Inference</>
              : d.status === "offline" && <> · the serving machine is off, so requests get 503 until you start serving (top of this page)</>}
          </p>
          <div className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
            <label className="flex items-center gap-2" title="Keep only timing and token counts, never the text of requests or answers">
              <input type="checkbox" checked={d.zdr} onChange={async (e) => {
                await api(`/v1/deployments/${d.id}`, { method: "PATCH", body: JSON.stringify({ zdr: e.target.checked }) }); reload();
              }} />
              Zero data retention
            </label>
            <span className="text-zinc-500">
              Online eval: {d.online_eval
                ? <span className="font-mono text-zinc-700">{String(d.online_eval.grader)} on {Math.round(Number(d.online_eval.sample_rate) * 100)}% of requests</span>
                : <span>off (turn on with <code className="text-xs">ancore inference online-eval {d.name} --grader …</code>)</span>}
            </span>
            <Link href={`/projects/${projectId}/conversations`} className="text-ember-500 hover:underline">Conversations →</Link>
          </div>
          <ServedOn d={d} onChange={reload} />
          {d.checkpoint_id && <DeploymentVersions d={d} onChange={reload} />}
          <SamplingDefaults d={d} onSaved={reload} />
          <div className="relative">
            <pre className="overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-xs text-zinc-200">{curl(d)}</pre>
            <button className="absolute right-2 top-2 rounded bg-zinc-800 px-2 py-0.5 text-xs text-zinc-200 hover:bg-zinc-700"
              onClick={() => { navigator.clipboard.writeText(curl(d)); setCopied(d.id); setTimeout(() => setCopied(null), 1500); }}>
              {copied === d.id ? "Copied" : "Copy"}
            </button>
          </div>
          <DeploymentMetrics id={d.id} />
          <UsageTable id={d.id} />
        </Card>
      ))}
    </div>
  );
}

/** Which GPU serves this deployment; changing it loads it there. Hidden without GPUs of your own. */
function ServedOn({ d, onChange }: { d: Deployment; onChange: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="mb-3 space-y-1">
      <GpuPicker value={d.gpu ?? ""} what="deployment" onChange={async (v) => {
        setErr(null);
        try { await post(`/v1/deployments/${d.id}/gpu`, { gpu: v || null }); onChange(); }
        catch (x) { setErr(x instanceof Error ? x.message : String(x)); }
      }} />
      {d.served_on && d.gpu && d.gpu !== d.served_on && d.gpu !== "shared" && (
        <p className="text-xs text-zinc-500">That GPU isn&apos;t ready yet, so it&apos;s served on your default GPU meanwhile.</p>
      )}
      <ErrorNote error={err} />
    </div>
  );
}

function UsageTable({ id }: { id: string }) {
  const { data } = useApi<Usage[]>(`/v1/deployments/${id}/usage`, 10000);
  if (!data?.length) return <p className="mt-3 text-xs text-zinc-500">No requests yet.</p>;
  return (
    <table className="mt-3 w-full text-sm">
      <thead className="text-left text-xs uppercase text-zinc-500">
        <tr><th className="pb-1">Day</th><th>Requests</th><th>Tokens in</th><th>Tokens out</th><th>Errors</th></tr>
      </thead>
      <tbody>{data.map((u) => (
        <tr key={u.day} className="font-mono tabular-nums"><td>{u.day}</td><td>{u.requests}</td>
          <td>{u.prompt_tokens.toLocaleString()}</td><td>{u.completion_tokens.toLocaleString()}</td><td>{u.errors}</td></tr>
      ))}</tbody>
    </table>
  );
}

interface Metrics {
  total: { requests: number; errors: number; p50_ms: number | null; p95_ms: number | null; ttft_p50_ms: number | null };
  buckets: { t: string; requests: number; errors: number; p50_ms: number | null; p95_ms: number | null; ttft_p50_ms: number | null }[];
}

function DeploymentMetrics({ id }: { id: string }) {
  const { data: m } = useApi<Metrics>(`/v1/deployments/${id}/metrics?minutes=60`, 15000);
  if (!m || m.total.requests === 0) return <p className="mb-3 text-xs text-zinc-500">No requests in the last hour.</p>;
  const now = Math.max(...m.buckets.map((b) => new Date(b.t).getTime()));  // newest minute = 0
  const pts = (k: "p50_ms" | "p95_ms") => m.buckets.filter((b) => b[k] != null)
    .map((b) => ({ x: Math.round((new Date(b.t).getTime() - now) / 60000), y: b[k] as number }));
  const ms = (v: number | null) => (v == null ? "—" : `${v} ms`);
  return (
    <div className="mb-4 space-y-3">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {[["Requests (1h)", String(m.total.requests)], ["Errors", String(m.total.errors)], ["Latency p50", ms(m.total.p50_ms)],
          ["Latency p95", ms(m.total.p95_ms)], ["First token p50", ms(m.total.ttft_p50_ms)]].map(([l, v]) => (
          <div key={l} className="rounded-lg border border-zinc-200 px-3 py-2">
            <div className="text-[11px] uppercase text-zinc-500">{l}</div><div className="font-mono text-sm">{v}</div>
          </div>
        ))}
      </div>
      {m.buckets.length > 1 && (
        <MetricChart title="Latency by minute (ms)" xLabel="minutes before the latest" format={(v) => v.toFixed(0)}
          series={[{ name: "p50", color: "#d9541e", points: pts("p50_ms") }, { name: "p95", color: "#2a5fd8", points: pts("p95_ms") }]} />
      )}
    </div>
  );
}

interface CodeVersion { version: number; message: string; components: Record<string, string[]>; created_at: string }

const TRAINED: Run["kind"][] = ["sft", "grpo", "distill", "opsd", "decision"];

/** Start an eval from pushed code: pick what to test, the tasks, and the agent / environment / grader by name. */
function NewEval({ projectId, runs, onDone }: { projectId: string; runs: Run[]; onDone: () => void }) {
  const { data: versions } = useApi<CodeVersion[]>(`/v1/projects/${projectId}/versions`);
  const { data: datasets } = useApi<Dataset[]>(`/v1/projects/${projectId}/datasets`);
  const { data: secrets } = useApi<Secret[]>(`/v1/projects/${projectId}/secrets`);
  const trained = runs.filter((r) => TRAINED.includes(r.kind) && r.status === "succeeded");
  const [f, setF] = useState({
    version: "latest", target: "run", run: "", model: "Qwen/Qwen3-0.6B", dataset: "", agent: "", env: "", grader: "",
    limit: "", samples: "1", secrets: [] as string[],
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [gpu, setGpu] = useState("");
  const set = (k: keyof typeof f, v: string | string[]) => setF((x) => ({ ...x, [k]: v }));

  const v = versions && versions.length ? (f.version === "latest" ? versions[0] : versions.find((x) => String(x.version) === f.version)) : undefined;
  const names = (k: string) => v?.components?.[k] ?? [];
  const run = f.run || trained[0]?.id || "";
  const best = pickCode(v?.components, datasets);
  const ds = f.dataset || best.tasks || (datasets ?? []).find((d) => d.status === "ready")?.name || "";
  const pick = (k: "agent" | "env" | "grader", kind: string) => f[k] || best[k] || names(kind)[0] || "";

  if (versions && versions.length === 0) {
    return (
      <Card title="New eval">
        <p className="text-sm text-zinc-600">
          Evals score answers with your own code (an agent, an environment and a grader). Push it first from the folder
          with ancore.yaml: <code className="rounded bg-zinc-100 px-1.5 py-0.5 text-xs dark:bg-zinc-800">ancore project push -m &quot;first version&quot;</code>,
          then come back here. See the <Link href="/docs/evals" className="text-ember-500 hover:underline">evals docs</Link>.
        </p>
      </Card>
    );
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    const spec: Record<string, unknown> = {
      bundle: `version:${f.version}`, dataset: ds,
      agent: pick("agent", "agents"), env: pick("env", "environments"), grader: pick("grader", "graders"),
      num_samples: Number(f.samples) || 1, secrets: f.secrets,
    };
    if (f.target === "run") spec.run_id = run; else spec.model = f.model.trim();
    if (f.limit) spec.limit = Number(f.limit);
    if (gpu) spec.gpu = gpu;
    try { await post(`/v1/projects/${projectId}/runs`, { kind: "eval", spec }); onDone(); }
    catch (x) { setErr(x instanceof Error ? x.message : String(x)); }
    finally { setBusy(false); }
  }

  const label = "space-y-1 text-sm";
  const sel = (k: "agent" | "env" | "grader", kind: string, title: string, hint: string) => (
    <label className={label}>
      <span className="font-medium">{title}</span> <span className="text-xs text-zinc-500">{hint}</span>
      <select className={inputCls} value={pick(k, kind)} onChange={(e) => set(k, e.target.value)}>
        {names(kind).map((n) => <option key={n}>{n}</option>)}
      </select>
    </label>
  );
  return (
    <Card title="New eval">
      <form onSubmit={submit} className="space-y-4">
        <p className="text-sm text-zinc-500">The model answers every task in the dataset; your grader scores each answer from 0 to 1.</p>
        <GpuPicker value={gpu} onChange={setGpu} what="eval" />
        <div className="grid gap-4 md:grid-cols-2">
          <div className={label}>
            <span className="font-medium">What to test</span>
            <div className="flex gap-4 text-sm">
              <label className="flex items-center gap-1.5"><input type="radio" checked={f.target === "run"} onChange={() => set("target", "run")} /> A trained model</label>
              <label className="flex items-center gap-1.5"><input type="radio" checked={f.target === "model"} onChange={() => set("target", "model")} /> A base model</label>
            </div>
            {f.target === "run" ? (
              trained.length === 0 ? <p className="text-xs text-zinc-500">No finished training runs yet.</p> : (
                <select className={inputCls} value={run} onChange={(e) => set("run", e.target.value)}>
                  {trained.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id.slice(0, 8)} · {r.kind} · {String(r.spec.model ?? "")} · {String(r.spec.dataset ?? "")}
                    </option>
                  ))}
                </select>
              )
            ) : <input className={inputCls} value={f.model} onChange={(e) => set("model", e.target.value)} placeholder="Qwen/Qwen3-0.6B" />}
          </div>
          <label className={label}>
            <span className="font-medium">Tasks</span> <span className="text-xs text-zinc-500">an eval dataset</span>
            <select className={inputCls} value={ds} onChange={(e) => set("dataset", e.target.value)}>
              {(datasets ?? []).filter((d) => d.status === "ready").map((d) => (
                <option key={d.id} value={d.name}>{d.name} ({d.kind}, {d.row_count ?? "?"} rows)</option>
              ))}
            </select>
          </label>
          <label className={label}>
            <span className="font-medium">Code version</span>
            <select className={inputCls} value={f.version} onChange={(e) => setF((x) => ({ ...x, version: e.target.value, agent: "", env: "", grader: "" }))}>
              <option value="latest">latest{versions?.[0] ? ` (v${versions[0].version})` : ""}</option>
              {(versions ?? []).map((x) => <option key={x.version} value={String(x.version)}>v{x.version}{x.message ? ` · ${x.message.slice(0, 50)}` : ""}</option>)}
            </select>
          </label>
          {sel("grader", "graders", "Grader", "how answers are scored")}
          {sel("env", "environments", "Environment", "how tasks are given")}
          {sel("agent", "agents", "Agent", "how the model is asked")}
          <label className={label}>
            <span className="font-medium">Only the first</span> <span className="text-xs text-zinc-500">tasks (empty = all)</span>
            <input type="number" min={1} className={inputCls} value={f.limit} onChange={(e) => set("limit", e.target.value)} />
          </label>
          <label className={label}>
            <span className="font-medium">Answers per task</span> <span className="text-xs text-zinc-500">more than 1 reports pass@k</span>
            <input type="number" min={1} max={64} className={inputCls} value={f.samples} onChange={(e) => set("samples", e.target.value)} />
          </label>
        </div>
        {(secrets ?? []).length > 0 && (
          <div className="text-sm">
            <span className="font-medium">Secrets your code may read</span> <span className="text-xs text-zinc-500">e.g. the AI judge&apos;s key</span>
            <div className="mt-1 flex flex-wrap gap-3">
              {(secrets ?? []).map((sc) => (
                <label key={sc.key} className="flex items-center gap-1.5">
                  <input type="checkbox" checked={f.secrets.includes(sc.key)}
                    onChange={(e) => set("secrets", e.target.checked ? [...f.secrets, sc.key] : f.secrets.filter((n) => n !== sc.key))} />
                  <span className="font-mono text-xs">{sc.key}</span>
                </label>
              ))}
            </div>
          </div>
        )}
        <CostLine projectId={projectId} kind="eval" spec={{ model: f.model, dataset: ds }} what="this eval" />
        <ErrorNote error={err} />
        <Button type="submit" disabled={busy || !ds || (f.target === "run" ? !run : !f.model.trim())}>{busy ? "Queuing…" : "Run eval"}</Button>
      </form>
    </Card>
  );
}

export interface QueueInfo { machines_up: number; running: number; runs: Record<string, { position: number; ahead: number; wait_seconds: number | null }> }

function waitText(sec: number): string {
  if (sec < 45) return "starting now";
  const m = Math.round(sec / 60);
  return m < 60 ? `about ${m} min` : `about ${Math.floor(m / 60)} h ${m % 60} min`;
}

const ORD = (n: number) => `${n}${["th", "st", "nd", "rd"][((n % 100) - 20) % 10] || ["th", "st", "nd", "rd"][n % 100] || "th"}`;

/** "2nd in line · about 6 min" under a queued run's status. */
export function QueueNote({ q, id }: { q: QueueInfo | null; id: string }) {
  const me = q?.runs[id];
  if (!q || !me) return null;
  return (
    <div className="mt-0.5 text-xs text-zinc-500">
      {q.machines_up === 0 ? "waiting for a GPU machine to come up"
        : <>{ORD(me.position)} in line · {me.wait_seconds === null ? "no estimate" : waitText(me.wait_seconds)}</>}
    </div>
  );
}

/** GRPO from pushed code: the grader's score is the reward. */
function GrpoFields({ projectId, onSpec }: { projectId: string; onSpec: (s: Record<string, unknown> | null) => void }) {
  const { data: versions } = useApi<CodeVersion[]>(`/v1/projects/${projectId}/versions`);
  const { data: datasets } = useApi<Dataset[]>(`/v1/projects/${projectId}/datasets`);
  const { data: secrets } = useApi<Secret[]>(`/v1/projects/${projectId}/secrets`);
  const [f, setF] = useState({ model: "Qwen/Qwen3-0.6B", dataset: "", version: "latest", env: "", grader: "", steps: "50", gens: "4", lr: "0.00001", secrets: [] as string[] });
  const v = versions && versions.length ? (f.version === "latest" ? versions[0] : versions.find((x) => String(x.version) === f.version)) : undefined;
  const names = (k: string) => v?.components?.[k] ?? [];
  const best = pickCode(v?.components, datasets);
  const env = f.env || best.env;
  const grader = f.grader || (f.env ? (names("graders").includes(f.env) ? f.env : names("graders")[0] ?? "") : best.grader);
  const ds = f.dataset || (f.env ? pickCode({ ...v?.components, environments: [env] }, datasets).train : best.train)
    || (datasets ?? []).find((d) => d.status === "ready")?.name || "";

  useEffect(() => {
    if (!v || !ds || !env || !grader || !f.model.trim()) { onSpec(null); return; }
    onSpec({
      model: f.model.trim(), dataset: ds, env, grader, bundle: `version:${f.version}`,
      max_steps: Number(f.steps) || 50, num_generations: Number(f.gens) || 4, learning_rate: Number(f.lr) || 1e-5,
      secrets: f.secrets,
    });
  }, [v, ds, env, grader, f, onSpec]);

  if (versions && versions.length === 0) {
    return <p className="rounded-lg bg-zinc-50 p-3 text-sm text-zinc-600 dark:bg-zinc-800/50">GRPO rewards the model with your grader&apos;s score, so it needs your code. Push it first: on the <Link href={`/projects/${projectId}/code`} className="text-ember-500 hover:underline">Code</Link> page, or with ancore project push.</p>;
  }
  const set = (k: keyof typeof f, val: string | string[]) => setF((x) => ({ ...x, [k]: val }));
  const label = "space-y-1 text-sm";
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <label className={label}><span className="font-medium">Base model</span>
        <input className={inputCls} value={f.model} onChange={(e) => set("model", e.target.value)} /></label>
      <label className={label}><span className="font-medium">Prompts</span> <span className="text-xs text-zinc-500">a dataset of tasks</span>
        <select className={inputCls} value={ds} onChange={(e) => set("dataset", e.target.value)}>
          {(datasets ?? []).filter((d) => d.status === "ready").map((d) => <option key={d.id} value={d.name}>{d.name} ({d.kind}, {d.row_count ?? "?"} rows)</option>)}
        </select></label>
      <label className={label}><span className="font-medium">Code version</span>
        <select className={inputCls} value={f.version} onChange={(e) => setF((x) => ({ ...x, version: e.target.value, env: "", grader: "" }))}>
          <option value="latest">latest{versions?.[0] ? ` (v${versions[0].version})` : ""}</option>
          {(versions ?? []).map((x) => <option key={x.version} value={String(x.version)}>v{x.version}{x.message ? ` · ${x.message.slice(0, 50)}` : ""}</option>)}
        </select></label>
      <label className={label}><span className="font-medium">Reward</span> <span className="text-xs text-zinc-500">the grader that scores each answer</span>
        <select className={inputCls} value={grader} onChange={(e) => set("grader", e.target.value)}>
          {names("graders").map((n) => <option key={n}>{n}</option>)}
        </select></label>
      <label className={label}><span className="font-medium">Environment</span> <span className="text-xs text-zinc-500">how tasks are given</span>
        <select className={inputCls} value={env} onChange={(e) => set("env", e.target.value)}>
          {names("environments").map((n) => <option key={n}>{n}</option>)}
        </select></label>
      <div className="grid grid-cols-3 gap-2">
        <label className={label}><span className="font-medium">Steps</span><input type="number" min={1} className={inputCls} value={f.steps} onChange={(e) => set("steps", e.target.value)} /></label>
        <label className={label}><span className="font-medium" title="answers per prompt, compared with each other">Answers</span><input type="number" min={2} className={inputCls} value={f.gens} onChange={(e) => set("gens", e.target.value)} /></label>
        <label className={label}><span className="font-medium">Learning rate</span><input className={inputCls} value={f.lr} onChange={(e) => set("lr", e.target.value)} /></label>
      </div>
      {(secrets ?? []).length > 0 && (
        <div className="text-sm md:col-span-2"><span className="font-medium">Secrets your code may read</span>
          <div className="mt-1 flex flex-wrap gap-3">
            {(secrets ?? []).map((sc) => (
              <label key={sc.key} className="flex items-center gap-1.5">
                <input type="checkbox" checked={f.secrets.includes(sc.key)}
                  onChange={(e) => set("secrets", e.target.checked ? [...f.secrets, sc.key] : f.secrets.filter((n) => n !== sc.key))} />
                <span className="font-mono text-xs">{sc.key}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
