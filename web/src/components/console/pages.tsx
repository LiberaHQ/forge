"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Fragment, useEffect, useState, type ReactNode } from "react";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote, inputCls } from "@/components/ui";
import { api, del, post, type Checkpoint, type Deployment, type Run } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { Term } from "@/components/Term";
import { DeployBaseModel, OrgSecrets } from "./more";
import { CostLine, Datasets, Deployments, Runs, Secrets } from "./ProjectSections";
import { GpuPicker } from "./gpupicker";

export function PageHeader({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-7 flex items-end justify-between gap-6">
      <div>
        <h1 className="text-[26px] font-semibold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-[15px] text-zinc-500">{sub}</p>}
      </div>
      {actions}
    </div>
  );
}

function usePid() {
  return useParams<{ id: string }>().id;
}

export function ProjectHome() {
  const pid = usePid();
  const router = useRouter();
  useEffect(() => { router.replace(`/projects/${pid}/training`); }, [pid, router]);
  return null;
}

export function TrainingPage() {
  const pid = usePid();
  return (
    <>
      <PageHeader title="Training" sub={<>Fine-tuning runs (<Term t="SFT" />, <Term t="GRPO" />, <Term t="distillation" />, <Term t="OPSD" /> and decision models) on the GPU pool. Each run saves <Term t="checkpoint">checkpoints</Term> you can deploy.</>} />
      <Runs projectId={pid} kinds={["sft", "grpo", "distill", "opsd", "decision"]} title="Training runs" />
    </>
  );
}

export function EvalsPage() {
  const pid = usePid();
  return (
    <>
      <PageHeader title="Evals" sub={<>Your <Term t="agent" />, <Term t="environment" /> and <Term t="grader" />, scored against a <Term t="base model" /> or a <Term t="checkpoint" />.</>} />
      <Runs projectId={pid} kinds={["eval", "grade", "judge"]} title="Eval runs" />
    </>
  );
}

export function DatasetsPage() {
  const pid = usePid();
  return (
    <>
      <PageHeader title="Datasets" sub={<>Training and eval data as <Term t="JSONL" />, checked line by line on upload or written by your pipelines.</>} />
      <div className="space-y-6">
        <Datasets projectId={pid} />
        <Runs projectId={pid} kinds={["pipeline"]} title="Pipeline runs" />
      </div>
    </>
  );
}

export function SecretsPage() {
  return (
    <>
      <PageHeader title="Secrets" sub="Encrypted at rest and never shown again. Runs get the ones they need." />
      <div className="space-y-6"><Secrets projectId={usePid()} /><OrgSecrets /></div>
    </>
  );
}

export function InferencePage() {
  return (
    <>
      <PageHeader title="Inference" sub={<>Your <Term t="deployment">deployments</Term>, answered while <Term t="serving" /> is on, behind the OpenAI- and Anthropic-compatible <Term t="gateway" />.</>} />
      <div className="mb-6 space-y-6"><ServingCard /><DeployBaseModel /></div>
      <Deployments projectId={usePid()} />
    </>
  );
}

interface ServingStatus {
  state: "serving" | "starting" | "stopping" | "off"; phase: "requested" | "waiting_gpu" | "preparing" | "loading" | null;
  desired: boolean; base_model: string; healthy: boolean; heartbeat_seconds_ago: number | null; message: string | null;
  machine: string | null; changed_at: string | null; seconds_since_change: number | null; typical_start_seconds: number;
  stop_seconds: number; eta_seconds: number | null; busy_seconds_left: number | null; price_per_hour_usd: number | null;
  shared?: boolean; own_gpu?: boolean;
  gpu_busy_with: { id: string | null; kind: string } | null;
}

interface ServingGpu extends ServingStatus {
  node_id: string; label: string; is_default: boolean;
  models: {
    deployment_id?: string;
    name: string;
    base_model: string;
    fine_tuned: boolean;
    roles?: ("training" | "serving")[];
    enabled?: boolean;
    status: string | null;
  }[];
}

function dur(sec: number): string {
  if (sec < 60) return `${Math.max(5, Math.round(sec / 5) * 5)} seconds`;
  const m = Math.round(sec / 60);
  return m < 60 ? `${m} minute${m === 1 ? "" : "s"}` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

const START_STEPS: { key: string; label: string }[] = [
  { key: "requested", label: "Requested" },
  { key: "waiting_gpu", label: "Waiting for a GPU" },
  { key: "preparing", label: "Preparing the GPU" },
  { key: "loading", label: "Loading the model" },
  { key: "serving", label: "Serving" },
];

/** Independent serving controls for each GPU, with models labeled by training and serving GPU. */
export function ServingCard() {
  const { data, error, reload } = useApi<{ nodes: ServingGpu[] }>("/v1/serving/nodes", 3000);
  return (
    <div className="space-y-4">
      <ErrorNote error={error} />
      {data === null ? <Empty>Loading serving GPUs…</Empty> : data.nodes.length === 0
        ? <Card title="You don't have a GPU to run inference">
            <p className="text-sm text-zinc-600 dark:text-zinc-400">
              Your models need a GPU of your own to answer requests. Rent one and your deployments are served on it.
            </p>
            <div className="mt-4"><Link href="/gpus"><Button>Rent a GPU</Button></Link></div>
          </Card>
        : data.nodes.map((gpu) => (
        <ServingGpuCard key={gpu.node_id} gpu={gpu} reload={reload} />
      ))}
    </div>
  );
}

function ServingGpuCard({ gpu, reload }: { gpu: ServingGpu; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [modelBusy, setModelBusy] = useState<string | null>(null);
  const [confirmStop, setConfirmStop] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const servingModels = gpu.models.filter((model) => (model.roles ?? ["serving"]).includes("serving"));
  const enabledModels = servingModels.filter((model) => model.enabled !== false);
  const bases = [...new Set(enabledModels.map((model) => model.base_model))];
  const compatible = bases.length <= 1;
  const baseModel = bases[0] ?? gpu.base_model;
  const canStart = enabledModels.length > 0 && compatible;

  async function flip(on: boolean) {
    setErr(null);
    setBusy(true); setConfirmStop(false);
    try {
      await post(on ? "/v1/serving/start" : "/v1/serving/stop", {
        node_id: gpu.node_id,
        ...(on ? { base_model: baseModel } : {}),
      });
      await reload();
    }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  async function toggleModel(deploymentId: string, enabled: boolean) {
    setErr(null);
    setModelBusy(deploymentId);
    try {
      await post(`/v1/deployments/${deploymentId}/serving`, { enabled });
      await reload();
    }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setModelBusy(null); }
  }
  const typical = dur(gpu.typical_start_seconds);
  const tone = {
    serving: "border-green-200 bg-green-50 text-green-900 dark:border-green-500/30 dark:bg-green-500/10 dark:text-green-200",
    starting: "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200",
    stopping: "border-zinc-200 bg-zinc-50 text-zinc-800 dark:border-zinc-700 dark:bg-zinc-800/50 dark:text-zinc-200",
    off: "border-zinc-200 bg-zinc-50 text-zinc-700 dark:border-zinc-700 dark:bg-zinc-800/50 dark:text-zinc-300",
  };
  const dot = { serving: "bg-green-500", starting: "bg-amber-500 animate-pulse", stopping: "bg-zinc-400 animate-pulse", off: "bg-zinc-300" };
  const stepAt = gpu.state === "serving" ? 4 : Math.max(0, START_STEPS.findIndex((x) => x.key === (gpu.phase ?? "requested")));

  return (
    <Card title={<span>{gpu.label}{gpu.is_default && <span className="ml-2 rounded-full bg-ember-500/15 px-2 py-0.5 text-xs font-medium text-ember-600 dark:text-ember-400">Default</span>}</span>} actions={
      gpu.state === "serving" || gpu.state === "starting"
        ? <Button variant="danger" disabled={busy} onClick={() => setConfirmStop(true)}>{gpu.state === "starting" ? "Cancel start" : "Stop serving"}</Button>
        : <Button disabled={busy || gpu.state === "stopping" || !canStart} onClick={() => flip(true)}>
          {gpu.state === "stopping" ? "Stopping…" : "Start serving"}
        </Button>
    }>
      <div className="space-y-4 text-sm">
        <div className={`rounded-xl border px-4 py-3 ${tone[gpu.state]}`}>
            <div className="flex items-center gap-2.5">
              <span className={`h-2.5 w-2.5 rounded-full ${dot[gpu.state]}`} />
              <span className="text-[15px] font-semibold">
                {gpu.state === "serving" && "Serving: this GPU's models are answering"}
                {gpu.state === "starting" && (gpu.phase === "waiting_gpu" ? "Starting: waiting for this GPU" : "Starting: loading this GPU's models")}
                {gpu.state === "stopping" && "Stopping"}
                {gpu.state === "off" && "Serving is off on this GPU"}
              </span>
              {gpu.eta_seconds != null && (gpu.state === "starting" || gpu.state === "stopping") && (
                <span className="ml-auto whitespace-nowrap rounded-full bg-white/70 px-2.5 py-0.5 text-xs font-medium dark:bg-black/20">
                  about {dur(gpu.eta_seconds)} left
                </span>
              )}
            </div>
            <p className="mt-1.5 leading-relaxed">
              {gpu.state === "off" && <>Only models assigned to this GPU start serving. {gpu.shared
                ? <>The shared GPU is already up, so it may take about <b>30 seconds</b> to load your models.</>
                : <>Starting takes about <b>{typical}</b>: this GPU loads <span className="font-mono">{baseModel}</span> and its assigned adapters.</>}
                {" "}This only affects your workspace.
                {gpu.price_per_hour_usd != null && <> It costs <b>${gpu.price_per_hour_usd.toFixed(2)} an hour</b> while it&apos;s on.</>}
                {gpu.own_gpu && <> Serving is included in this GPU&apos;s rental price.</>}</>}
              {gpu.state === "starting" && gpu.phase === "waiting_gpu" && <>
                {gpu.gpu_busy_with ? <>{gpu.gpu_busy_with.id ? `A ${gpu.gpu_busy_with.kind} run is` : "Another job is"} using this GPU{gpu.busy_seconds_left != null && <>, about <b>{dur(gpu.busy_seconds_left)}</b> left</>}. </>
                  : <>No GPU machine is free right now. </>}
                Serving starts by itself as soon as this GPU frees up, then takes about {typical} to load.</>}
              {gpu.state === "starting" && gpu.phase !== "waiting_gpu" && <>
                Usually takes about <b>{typical}</b> in all{gpu.seconds_since_change != null && <>; started {dur(gpu.seconds_since_change)} ago</>}.
                You can leave this page; it keeps going.</>}
              {gpu.state === "serving" && <>Requests are answered right away{gpu.seconds_since_change != null && <>; on for {dur(gpu.seconds_since_change)}</>}.
                {gpu.gpu_busy_with
                  ? <> {gpu.gpu_busy_with.id ? `A ${gpu.gpu_busy_with.kind} run is` : "Another job is"} sharing this GPU right now; it fits next to serving, so your models keep answering.</>
                  : <> Jobs that fit in the GPU&apos;s free memory run next to serving; serving pauses only for one that doesn&apos;t fit, and comes back by itself.</>}</>}
              {gpu.state === "stopping" && <>The models are being unloaded from this GPU. This takes up to about <b>{dur(gpu.stop_seconds)}</b>;
                after that, deployments on this GPU answer with an error until you start it again.</>}
            </p>
            {gpu.state === "starting" && (
              <ol className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
                {START_STEPS.filter((x) => x.key !== "waiting_gpu" || gpu.phase === "waiting_gpu").map((x, i, arr) => {
                  const idx = START_STEPS.findIndex((y) => y.key === x.key);
                  const done = idx < stepAt, now = idx === stepAt;
                  return (
                    <li key={x.key} className="flex items-center gap-1.5">
                      <span className={`flex items-center gap-1 rounded-full px-2 py-0.5 ${done ? "bg-green-100 text-green-800 dark:bg-green-500/15 dark:text-green-300"
                        : now ? "bg-white font-medium text-amber-900 shadow-sm dark:bg-black/30 dark:text-amber-200" : "text-zinc-500"}`}>
                        {done ? "✓" : now ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-500" /> : "○"} {x.label}
                      </span>
                      {i < arr.length - 1 && <span className="text-zinc-300">→</span>}
                    </li>
                  );
                })}
              </ol>
            )}
        </div>

        {confirmStop && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200">
            <span className="flex-1">
              {gpu.state === "starting" ? "Cancel serving on this GPU? Nothing is being served yet." :
                <>Stop serving on this GPU? Its deployments stop answering right away. Starting again takes about {typical}.</>}
            </span>
            <Button variant="danger" disabled={busy} onClick={() => flip(false)}>{gpu.state === "starting" ? "Cancel start" : "Stop serving"}</Button>
            <Button variant="ghost" onClick={() => setConfirmStop(false)}>Keep it on</Button>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-zinc-500">
          <span>Base model <span className="font-mono text-zinc-700 dark:text-zinc-300">{bases.join(", ") || gpu.base_model}</span></span>
          {gpu.node_id !== "default" && (
            <Link href="/gpus" className="text-ember-500 hover:underline">Your rented GPU · {gpu.node_id.slice(0, 8)}</Link>
          )}
          {gpu.gpu_busy_with && gpu.state !== "starting" && (gpu.gpu_busy_with.id
            ? <Link href={`/runs/${gpu.gpu_busy_with.id}`} className="text-ember-500 hover:underline">GPU busy: {gpu.gpu_busy_with.kind} run {gpu.gpu_busy_with.id.slice(0, 8)}</Link>
            : <span>GPU busy with {gpu.gpu_busy_with.kind}</span>)}
          {gpu.message && <details className="text-xs"><summary className="cursor-pointer">details</summary><span className="font-mono">{gpu.message}</span></details>}
        </div>

        <div className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-800">
          <div className="mb-2 text-xs font-semibold uppercase text-zinc-500">Models on this GPU ({gpu.models.length})</div>
          {gpu.models.length === 0 ? <p className="text-sm text-zinc-500">No deployments are assigned to this GPU yet.</p> : (
            <ul className="space-y-1.5">
              {gpu.models.map((model) => (
                <li key={model.name} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span className="font-mono">{model.name}</span>
                  <span className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                    <span>{model.base_model} · {model.fine_tuned ? "fine-tuned" : "base"}</span>
                    {(model.roles ?? ["serving"]).map((role) => (
                      <span key={role} className="rounded-full bg-zinc-100 px-2 py-0.5 dark:bg-zinc-800">
                        {role === "training" ? "Trained here" : "Served here"}
                      </span>
                    ))}
                    {model.status && <span>{model.status}</span>}
                    {(model.roles ?? ["serving"]).includes("serving") && model.deployment_id && (
                      <label className="flex items-center gap-1.5 text-zinc-600 dark:text-zinc-300">
                        <input
                          type="checkbox"
                          aria-label={`Enable serving for ${model.name}`}
                          checked={model.enabled !== false}
                          disabled={modelBusy === model.deployment_id || gpu.state === "stopping"}
                          onChange={(event) => void toggleModel(model.deployment_id!, event.target.checked)}
                        />
                        {model.enabled === false ? "Off" : "On"}
                      </label>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {!compatible && <p className="mt-2 text-xs text-red-600">These deployments use different base models. Assign one base model per GPU before starting serving.</p>}
          {err && <div className="mt-2"><ErrorNote error={err} /></div>}
        </div>
        {!canStart && gpu.state === "off" && (
          <p className="text-xs text-zinc-500">
            {servingModels.length === 0
              ? "Deploy a model and assign it to this GPU to enable serving."
              : enabledModels.length === 0
                ? "Turn on at least one model to start serving this GPU."
                : "Move deployments to use one base model on this GPU."}
          </p>
        )}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ Models */

export function ModelsPage() {
  const pid = usePid();
  const { data: runs } = useApi<Run[]>(`/v1/projects/${pid}/runs`);
  const { data: hfCfg } = useApi<{ org: string | null; configured: boolean }>("/v1/huggingface/config");
  const trained = (runs ?? []).filter((r) => (r.kind === "sft" || r.kind === "grpo") && r.status === "succeeded");
  const [cks, setCks] = useState<Record<string, Checkpoint[]>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [deployGpu, setDeployGpu] = useState("");

  useEffect(() => {
    trained.forEach((r) => api<Checkpoint[]>(`/v1/runs/${r.id}/checkpoints`).then((c) =>
      setCks((m) => ({ ...m, [r.id]: c.filter((x) => x.r2_prefix.startsWith("runs/")) }))));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runs, tick]);

  async function promote(c: Checkpoint) {
    try { await post(`/v1/checkpoints/${c.id}/promote`); setMsg("Promotion queued: the worker test-loads it on the GPU."); setTick((t) => t + 1); }
    catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function deploy(c: Checkpoint) {
    const name = prompt("Deployment name (clients call it as <project>/<name>):");
    if (!name) return;
    try { const d = await post<Deployment>(`/v1/projects/${pid}/deployments`, { name, checkpoint_id: c.id, gpu: deployGpu || null }); setMsg(`Deployed as ${d.model}.`); }
    catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function deployHf(c: Checkpoint) {
    const label = hfCfg?.org ? `Model name (pushes to ${hfCfg.org}/<name>):` : "Hugging Face repo (e.g. username/my-model):";
    const input = prompt(label);
    if (!input?.trim()) return;
    const isPublic = confirm("Make the Hugging Face repository public?\n\nOK = Public, Cancel = Private");
    try {
      const job = await post<Run>(`/v1/checkpoints/${c.id}/huggingface`, { repo_id: input.trim(), private: !isPublic });
      const target = String((job.spec as Record<string, unknown>).repo_id ?? input.trim());
      setMsg(`Hugging Face deploy queued (run ${job.id.slice(0, 8)}) -> ${target}.`);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <>
      <PageHeader title="Models" sub={<>Finished <Term t="checkpoint">checkpoints</Term> of your training runs. <Term t="promote">Promote</Term> one to make it deployable.</>} />
      {trained.length > 0 && <div className="mb-4"><CostLine projectId={pid} kind="promote" spec={{}} what="promoting a checkpoint (a one-time test load)" /></div>}
      <ErrorNote error={msg} />
      <div className="mb-4"><GpuPicker value={deployGpu} onChange={setDeployGpu} what="deployment" /></div>
      <Card title="Checkpoints">
        {runs === null ? <Empty>Loading…</Empty> : trained.length === 0 ? (
          <Empty title="No trained models yet" action={<ActionLink href={`/projects/${pid}/training`}>Start a training run</ActionLink>}>
            Every finished training run shows its checkpoints here. Promote one (a quick test load on the GPU), then
            deploy it to use it in Chat and through the API.
          </Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500">
              <tr><th className="pb-2">Checkpoint</th><th>Run</th><th>Base</th><th>Metrics</th><th>Status</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {trained.flatMap((r) => (cks[r.id] ?? []).map((c) => (
                <tr key={c.id}>
                  <td className="py-2.5 font-mono">{c.id.slice(0, 8)} <span className="text-zinc-400">@{c.step}</span></td>
                  <td><Link href={`/runs/${r.id}`} className="font-mono text-ember-500 hover:underline">{r.kind}@{r.id.slice(0, 8)}</Link></td>
                  <td className="text-zinc-600">{String(r.spec.model)}</td>
                  <td className="font-mono text-xs text-zinc-600">
                    {Object.entries(c.metrics).filter(([k]) => k.startsWith("last_") || k === "runtime_min")
                      .map(([k, v]) => `${k.replace("last_", "")} ${typeof v === "number" ? v.toFixed(2) : v}`).join(" · ")}
                  </td>
                  <td><Badge status={c.promotion_status === "available" ? "available" : c.promotion_status === "none" ? "not promoted" : c.promotion_status} /></td>
                  <td className="text-right space-x-3">
                    {c.promotion_status === "available"
                      ? <button className="text-sm font-medium hover:underline" onClick={() => deploy(c)}>Deploy…</button>
                      : c.promotion_status === "pending" ? <span className="text-sm text-zinc-500">promoting…</span>
                      : <button className="text-sm font-medium hover:underline" onClick={() => promote(c)}>Promote</button>}
                    <button className="text-sm text-zinc-600 hover:underline" onClick={() => deployHf(c)}>Deploy to HF…</button>
                  </td>
                </tr>
              )))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

/* ----------------------------------------------------------------- Routers */

interface RouterRow { id: string; name: string; model: string; targets: { deployment: string; weight: number }[];
  shadow: string | null; shadow_fraction: number; rate_limit_rpm: number | null; created_at: string }

export function RoutersPage() {
  const pid = usePid();
  const { data: routers, error, reload } = useApi<RouterRow[]>(`/v1/projects/${pid}/routers`);
  const { data: deps } = useApi<Deployment[]>(`/v1/projects/${pid}/deployments`);
  const [editing, setEditing] = useState<RouterRow | "new" | null>(null);
  return (
    <>
      <PageHeader title="Routers" sub={<>One stable model name over several <Term t="deployment">deployments</Term>: weighted splits, shadow traffic and rate limits.</>}
        actions={<Button onClick={() => setEditing("new")}>New router</Button>} />
      <ErrorNote error={error} />
      {editing && <RouterForm pid={pid} deps={deps ?? []} initial={editing === "new" ? null : editing}
        onDone={() => { setEditing(null); reload(); }} />}
      <div className="space-y-4">
        {routers?.length === 0 && !editing && <Card><Empty title="No routers yet" action={<>
          <Button onClick={() => setEditing("new")}>New router</Button>
          <ActionLink variant="ghost" href="/docs/routers" external>How routers work</ActionLink>
        </>}>
          A router gives your app one model name and splits traffic behind it, for example 90% to your current model
          and 10% to a new one. You need at least one deployment first.
        </Empty></Card>}
        {routers?.map((r) => (
          <Card key={r.id} title={<span className="font-mono">{r.model}</span>} actions={
            <div className="flex gap-3 text-sm">
              <Link href={`/playground?model=${encodeURIComponent(r.model)}`} className="font-medium hover:underline">Try it</Link>
              <button className="hover:underline" onClick={() => setEditing(r)}>Edit</button>
              <button className="text-red-600 hover:underline" onClick={async () => { if (confirm(`Delete router ${r.model}?`)) { await del(`/v1/routers/${r.id}`); reload(); } }}>Delete</button>
            </div>}>
            <div className="space-y-2">
              {r.targets.map((t) => {
                const total = r.targets.reduce((a, x) => a + x.weight, 0);
                const pct = Math.round((t.weight / total) * 100);
                return (
                  <div key={t.deployment} className="flex items-center gap-3 text-sm">
                    <span className="w-40 font-mono">{t.deployment}</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-zinc-100"><div className="h-full rounded-full bg-ember-500" style={{ width: `${pct}%` }} /></div>
                    <span className="w-12 text-right font-mono tabular-nums">{pct}%</span>
                  </div>
                );
              })}
              <p className="pt-1 text-xs text-zinc-500">
                {r.shadow ? `Shadow: ${Math.round(r.shadow_fraction * 100)}% of requests copied to ${r.shadow}. ` : ""}
                {r.rate_limit_rpm ? `Limit: ${r.rate_limit_rpm} requests/min per API key.` : "No rate limit."}
              </p>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}

function RouterForm({ pid, deps, initial, onDone }: { pid: string; deps: Deployment[]; initial: RouterRow | null; onDone: () => void }) {
  const [name, setName] = useState(initial?.name ?? "");
  const [weights, setWeights] = useState<Record<string, number>>(
    Object.fromEntries(deps.map((d) => [d.name, initial?.targets.find((t) => t.deployment === d.name)?.weight ?? 0])));
  const [shadow, setShadow] = useState(initial?.shadow ?? "");
  const [fraction, setFraction] = useState(initial?.shadow_fraction ?? 0.1);
  const [limit, setLimit] = useState(initial?.rate_limit_rpm ? String(initial.rate_limit_rpm) : "");
  const [error, setError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const body = {
      name, targets: Object.entries(weights).filter(([, w]) => w > 0).map(([deployment, weight]) => ({ deployment, weight })),
      shadow: shadow || null, shadow_fraction: shadow ? fraction : 0, rate_limit_rpm: limit ? Number(limit) : null,
    };
    try {
      if (initial) await api(`/v1/routers/${initial.id}`, { method: "PUT", body: JSON.stringify(body) });
      else await post(`/v1/projects/${pid}/routers`, body);
      onDone();
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
  }

  return (
    <div className="mb-6"><Card title={initial ? `Edit ${initial.name}` : "New router"}>
      <form onSubmit={save} className="space-y-4">
        <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="name, e.g. chat" required />
        <div>
          <div className="mb-2 text-xs uppercase text-zinc-500">Traffic weights</div>
          {deps.length === 0 && <p className="text-sm text-zinc-500">Deploy something first.</p>}
          {deps.map((d) => (
            <label key={d.name} className="mb-2 flex items-center gap-3 text-sm">
              <span className="w-40 font-mono">{d.name}</span>
              <input type="range" min={0} max={100} value={weights[d.name] ?? 0} className="flex-1 accent-[#d9541e]"
                onChange={(e) => setWeights((w) => ({ ...w, [d.name]: Number(e.target.value) }))} />
              <span className="w-10 text-right font-mono">{weights[d.name] ?? 0}</span>
            </label>
          ))}
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <label className="space-y-1 text-sm"><span className="text-xs uppercase text-zinc-500">Shadow deployment</span>
            <select className={inputCls} value={shadow} onChange={(e) => setShadow(e.target.value)}>
              <option value="">None</option>{deps.map((d) => <option key={d.name}>{d.name}</option>)}
            </select></label>
          <label className="space-y-1 text-sm"><span className="text-xs uppercase text-zinc-500">Shadow share {Math.round(fraction * 100)}%</span>
            <input type="range" min={0} max={1} step={0.05} value={fraction} disabled={!shadow} className="w-full accent-[#d9541e]"
              onChange={(e) => setFraction(Number(e.target.value))} /></label>
          <label className="space-y-1 text-sm"><span className="text-xs uppercase text-zinc-500">Requests / min per key</span>
            <input className={inputCls} type="number" min={1} value={limit} onChange={(e) => setLimit(e.target.value)} placeholder="no limit" /></label>
        </div>
        <ErrorNote error={error} />
        <div className="flex gap-2"><Button type="submit">Save</Button><Button variant="ghost" onClick={onDone}>Cancel</Button></div>
      </form>
    </Card></div>
  );
}


/* ----------------------------------------------------------- Conversations */

interface Conv {
  id: string; deployment: string; router: string | null; trace_id: string; messages: { role: string; content: unknown }[] | null;
  response: string | null; status_code: number; stream: boolean; latency_ms: number; first_token_ms: number | null;
  prompt_tokens: number; completion_tokens: number; score: number | null; score_explanation: string | null; created_at: string;
}

export function ConversationsPage() {
  const pid = usePid();
  const { data: deps } = useApi<Deployment[]>(`/v1/projects/${pid}/deployments`);
  const [dep, setDep] = useState("");
  const [minScore, setMinScore] = useState("");
  const q = new URLSearchParams({ limit: "100", ...(dep ? { deployment: dep } : {}), ...(minScore ? { min_score: minScore } : {}) });
  const { data, error } = useApi<{ total: number; items: Conv[] }>(`/v1/projects/${pid}/conversations?${q}`, 5000);
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [msg, setMsg] = useState<string | null>(null);

  async function makeDataset() {
    const name = prompt(`Dataset name for ${picked.size || "the filtered"} conversation(s):`);
    if (!name) return;
    try {
      const body = picked.size ? { name, conversation_ids: [...picked] }
        : { name, ...(dep ? { deployment: dep } : {}), ...(minScore ? { min_score: Number(minScore) } : {}) };
      const r = await post<{ name: string; rows: number }>(`/v1/projects/${pid}/datasets/from-conversations`, body);
      setMsg(`Dataset ${r.name} is ready with ${r.rows} conversations. Train on it from the Training page.`);
      setPicked(new Set());
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  const text = (c: unknown) => typeof c === "string" ? c : Array.isArray(c) ? c.map((x) => (x as { text?: string }).text ?? "").join("") : "";

  return (
    <>
      <PageHeader title="Conversations" sub="Every request through the gateway. Score them with an online eval and turn the good ones into training data."
        actions={<Button onClick={makeDataset}>{picked.size ? `Dataset from ${picked.size} selected` : "Dataset from filtered"}</Button>} />
      <ErrorNote error={msg ?? error} />
      <div className="mb-4 flex flex-wrap gap-3">
        <select className={`${inputCls} w-56!`} value={dep} onChange={(e) => setDep(e.target.value)}>
          <option value="">All deployments</option>
          {(deps ?? []).map((d) => <option key={d.id} value={d.name}>{d.name}</option>)}
        </select>
        <select className={`${inputCls} w-56!`} value={minScore} onChange={(e) => setMinScore(e.target.value)}>
          <option value="">Any score</option>
          <option value="1">Score 1.0 only</option>
          <option value="0.5">Score ≥ 0.5</option>
        </select>
        <span className="self-center text-sm text-zinc-500">{data ? `${data.total} total` : ""}</span>
      </div>
      <section className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
        <table className="w-full text-sm">
          <thead className="bg-zinc-50 text-left text-xs uppercase tracking-wide text-zinc-500">
            <tr><th className="w-8 px-4 py-3" /><th className="py-3">Time</th><th>Deployment</th><th>Asked</th><th className="text-right">ms</th>
              <th className="text-right">Tokens</th><th className="px-4 text-right">Score</th></tr>
          </thead>
          <tbody className="divide-y divide-zinc-100">
            {!data?.items.length && <tr><td colSpan={7}><Empty>No conversations yet. Call a deployment through the gateway or the Playground.</Empty></td></tr>}
            {data?.items.map((c) => {
              const ask = c.messages ? text(c.messages.filter((m) => m.role === "user").at(-1)?.content) : null;
              return (
                <Fragment key={c.id}>
                  <tr className="cursor-pointer hover:bg-zinc-50" onClick={() => setOpen(open === c.id ? null : c.id)}>
                    <td className="px-4" onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={picked.has(c.id)} disabled={!c.messages}
                        onChange={(e) => setPicked((p) => { const n = new Set(p); if (e.target.checked) n.add(c.id); else n.delete(c.id); return n; })} />
                    </td>
                    <td className="py-2.5 font-mono text-xs text-zinc-500">{new Date(c.created_at).toLocaleTimeString()}</td>
                    <td className="font-mono text-xs">{c.deployment}{c.router && <span className="text-zinc-400"> via {c.router}</span>}</td>
                    <td className="max-w-md truncate">{c.status_code !== 200 ? <span className="text-red-600">error {c.status_code}</span>
                      : ask ?? <span className="italic text-zinc-400">not stored (zero retention)</span>}</td>
                    <td className="text-right font-mono text-xs">{c.latency_ms}</td>
                    <td className="text-right font-mono text-xs">{c.completion_tokens}</td>
                    <td className="px-4 text-right">{c.score == null ? <span className="text-zinc-400">—</span>
                      : <span className={`rounded-full px-2 py-0.5 font-mono text-xs ${c.score >= 1 ? "bg-green-100 text-green-800" : c.score > 0 ? "bg-amber-100 text-amber-800" : "bg-red-100 text-red-800"}`}>{c.score.toFixed(2)}</span>}</td>
                  </tr>
                  {open === c.id && (
                    <tr className="bg-zinc-50"><td colSpan={7} className="space-y-2 px-6 py-4">
                      {(c.messages ?? []).map((m, i) => (
                        <div key={i} className="text-xs"><span className="font-semibold uppercase text-zinc-500">{m.role}</span>
                          <div className="whitespace-pre-wrap">{text(m.content)}</div></div>
                      ))}
                      {c.response != null && <div className="text-xs"><span className="font-semibold uppercase text-ember-500">assistant</span>
                        <div className="whitespace-pre-wrap">{c.response}</div></div>}
                      <div className="font-mono text-[11px] text-zinc-500">trace {c.trace_id} · {c.stream ? "streamed" : "not streamed"}
                        {c.first_token_ms != null && ` · first token ${c.first_token_ms} ms`}{c.score_explanation && ` · grader: ${c.score_explanation}`}</div>
                    </td></tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </section>
    </>
  );
}
