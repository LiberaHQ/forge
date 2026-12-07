"use client";

import { useParams, useRouter } from "next/navigation";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Badge, Button, Card, Empty, ErrorNote, ago, duration } from "@/components/ui";
import MetricChart from "@/components/console/MetricChart";
import { rememberProject } from "@/lib/project";
import { api, del, evalResult, post, TRAINING_KINDS, type Checkpoint, type Run, type RunEvent } from "@/lib/api";
import { ContinueTraining, RunTags } from "@/components/console/more";
import { useApi } from "@/lib/hooks";
import { EvalSection } from "@/components/RunSections";
import { QueueNote, type QueueInfo } from "@/components/console/ProjectSections";

const ACTIVE = new Set(["queued", "provisioning", "running"]);

export default function RunView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: run, error, reload } = useApi<Run>(`/v1/runs/${id}`, 5000);
  const { data: checkpoints } = useApi<Checkpoint[]>(`/v1/runs/${id}/checkpoints`, 10000);
  const { data: queue } = useApi<QueueInfo>(run?.status === "queued" ? `/v1/projects/${run.project_id}/queue` : null, 5000);
  const { data: siblings } = useApi<Run[]>(run ? `/v1/projects/${run.project_id}/runs` : null);
  const events = useEvents(id, run ? ACTIVE.has(run.status) : true);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [showSpec, setShowSpec] = useState(false);

  useEffect(() => { if (run) rememberProject(run.project_id); }, [run]);

  async function cancel() {
    if (!confirm("Cancel this run?")) return;
    try {
      await post(`/v1/runs/${id}/cancel`);
      reload();
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : String(err));
    }
  }

  if (!run) return <ErrorNote error={error} />;
  const spec = run.spec as Record<string, unknown>;
  const model = String(spec.model ?? "model").split("/").pop()!.toLowerCase();
  const name = run.kind === "eval" ? `${model}-eval` : run.kind === "grade" ? `${model}-regrade` : `${model}-${run.kind}`;
  const prefix = run.kind === "eval" ? "eval" : run.kind === "grade" ? "grade" : run.kind === "promote" ? "promote" : run.kind === "hf_deploy" ? "hf" : "train";
  const tags = Array.from(new Set([spec.agent, spec.env, spec.grader, spec.dataset,
    spec.checkpoint_id ? `ckpt ${String(spec.checkpoint_id).slice(0, 8)}` : null,
    spec.source_run && run.kind === "grade" ? `regrade of ${String(spec.source_run).slice(0, 8)}` : null,
    spec.from_run ? `resumes ${String(spec.from_run).slice(0, 8)}` : null,
    spec.teacher ? `teacher ${String((spec.teacher as { model?: string }).model)}` : null].filter(Boolean).map(String)));
  const followUp = (siblings ?? []).find((r) => r.kind === "eval" && r.spec.source_run === run.id);

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-6">
        <div>
          <div className="flex flex-wrap items-baseline gap-3">
            <h1 className="text-[28px] font-semibold tracking-tight">{name}</h1>
            <span className="font-mono text-[15px] text-zinc-500">{prefix}_{run.id.replace(/-/g, "").slice(0, 12)}</span>
            <Badge status={run.status} />
            {run.status === "queued" && <QueueNote q={queue} id={run.id} />}
          </div>
          {tags.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-x-3 text-[15px] text-zinc-500">
              {tags.map((t, i) => <span key={t} className="flex items-center gap-3">{i > 0 && <span className="text-zinc-300">·</span>}{t}</span>)}
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-3 text-sm text-zinc-500">
          <span>{duration(run.started_at, run.finished_at)}</span>
          {run.cost_estimate_usd != null && <span>· ${run.cost_estimate_usd.toFixed(2)}</span>}
          {ACTIVE.has(run.status) && <Button variant="danger" onClick={cancel}>Cancel run</Button>}
          {run.kind === "eval" && !ACTIVE.has(run.status) && (evalResult(run)?.errors ?? 1) > 0 && (
            <Button variant="ghost" onClick={async () => {
              try { const c = await post<Run>(`/v1/runs/${id}/resume`); router.push(`/runs/${c.id}`); }
              catch (err) { setCancelError(err instanceof Error ? err.message : String(err)); }
            }}>Resume failed tasks</Button>
          )}
        </div>
      </div>
      <ErrorNote error={cancelError ?? run.error} pid={run.project_id} />

      <RunTags run={run} onChange={reload} />
      {(TRAINING_KINDS as readonly string[]).includes(run.kind) && <TrainingView run={run} events={events} followUp={followUp} />}
      {(TRAINING_KINDS as readonly string[]).includes(run.kind) && run.status === "succeeded" && <ContinueTraining run={run} />}
      {run.kind === "pipeline" && run.result && (
        <Card title="Pipeline output">
          <p className="text-sm">Wrote <b>{String(run.result.rows)}</b> rows to dataset{" "}
            <Link className="font-mono text-ember-500 hover:underline" href={`/projects/${run.project_id}/datasets`}>{String(run.result.dataset)}</Link>.</p>
        </Card>
      )}
      <EvalSection run={run} />

      <Card title="Checkpoints">
        {!checkpoints || checkpoints.length === 0 ? <Empty>No checkpoints yet.</Empty> : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500">
              <tr><th className="pb-2">Step</th><th>Metrics</th><th>Location</th><th>Saved</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {checkpoints.map((c) => (
                <tr key={c.id}>
                  <td className="py-2 font-mono">{c.step}{c.promoted && " ★"}</td>
                  <td className="font-mono text-xs">
                    {Object.entries(c.metrics).map(([k, v]) => `${k}=${typeof v === "number" ? v.toFixed(3) : v}`).join("  ")}
                  </td>
                  <td className="max-w-xs truncate font-mono text-xs text-zinc-500" title={c.r2_prefix}>{c.r2_prefix}</td>
                  <td className="text-zinc-500">{ago(c.created_at)}</td>
                  <td className="text-right"><CheckpointActions c={c} projectId={run.project_id} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="Logs" actions={<button className="text-sm text-zinc-500 hover:underline" onClick={() => setShowSpec((v) => !v)}>{showSpec ? "Hide spec" : "Show spec"}</button>}>
        {showSpec && <pre className="mb-4 overflow-auto rounded-lg bg-zinc-100 p-3 font-mono text-xs">{JSON.stringify(run.spec, null, 2)}</pre>}
        {events.length === 0 ? <Empty>No events yet.</Empty> : (
          <pre className="max-h-96 overflow-auto rounded-lg bg-zinc-900 p-3 font-mono text-xs leading-5 text-zinc-200">
            {events.map((e) => (
              <div key={e.id} className={e.level === "error" ? "text-red-400" : e.level === "warning" ? "text-amber-300" : ""}>
                <span className="text-zinc-500">{new Date(e.time).toLocaleTimeString()}</span> {e.message}
              </div>
            ))}
          </pre>
        )}
      </Card>
    </div>
  );
}

type MetricRow = Record<string, number> & { step: number };
const TRAIN = "#d9541e", EVAL = "#2a5fd8";

/** Chart + step table for training runs: stored metrics when finished, live log lines while running. */
function TrainingView({ run, events, followUp }: { run: Run; events: RunEvent[]; followUp?: Run }) {
  const done = !ACTIVE.has(run.status);
  const { data: stored } = useApi<MetricRow[]>(done ? `/v1/runs/${run.id}/metrics` : null);
  const key = run.kind === "grpo" ? "reward" : "loss";
  const label = run.kind === "grpo" ? String(run.spec.grader ?? "reward") : "loss";
  const [open, setOpen] = useState<string | null>(null);

  const rows: MetricRow[] = useMemo(() => {
    const fromStore = (stored ?? []).filter((m) => typeof m[key] === "number");
    if (fromStore.length) return fromStore;
    return events.flatMap((e) => {  // live: "step 25  loss 3.410  ..." log lines
      const m = e.message.match(/^step (\d+)\s+(.*)$/);
      if (!m) return [];
      const row: MetricRow = { step: Number(m[1]) } as MetricRow;
      for (const [, k, v] of m[2].matchAll(/([a-z_]+) ([-\d.e]+)/g)) row[k] = Number(v);
      return typeof row[key] === "number" ? [row] : [];
    });
  }, [stored, events, key]);

  const evalScore = followUp ? evalResult(followUp)?.mean_score : undefined;
  const last = rows.at(-1)?.step ?? 0;
  const series = [{ name: `train ${label}`, color: TRAIN, points: rows.map((r) => ({ x: r.step, y: r[key] })) }];
  if (evalScore != null && key === "reward") series.push({ name: `eval ${label}`, color: EVAL, points: [{ x: last, y: evalScore }] });

  const cols = ([[key, label], ["learning_rate", "lr"], ["grad_norm", "grad norm"],
    run.kind === "grpo" ? ["completions/mean_length", "answer len"] : ["num_tokens", "tokens"]] as const)
    .filter(([k]) => rows.some((r) => typeof r[k] === "number"));
  const fmt = (k: string, v: number | undefined) => v == null ? "—"
    : k === "learning_rate" ? v.toExponential(1) : k === "num_tokens" ? Math.round(v).toLocaleString()
    : k.includes("length") ? v.toFixed(0) : v.toFixed(3);

  return (
    <>
      {rows.length > 1 ? <MetricChart title={`${label} by step`} series={series} />
        : <Card title={`${label} by step`}><Empty>No {label} logged yet.</Empty></Card>}
      <section className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
        <table className="w-full text-[14px]">
          <thead className="bg-zinc-50 text-xs uppercase tracking-wide text-zinc-500">
            <tr>
              <th className="px-5 py-3 text-left font-medium">Step</th>
              {cols.map(([k, l]) => <th key={k} className="px-5 py-3 text-right font-medium">{l}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-100">
            {followUp && (
              <tr className="hover:bg-zinc-50">
                <td className="px-5 py-3">
                  <Link href={`/runs/${followUp.id}`} className="font-mono text-[15px] text-[#2a5fd8] hover:underline">eval@{last}</Link>
                  <div className="text-xs text-zinc-500">{evalResult(followUp)?.tasks ?? "…"} tasks · {followUp.status}</div>
                </td>
                <td className="px-5 py-3 text-right font-mono">{evalScore?.toFixed(3) ?? "—"}</td>
                {cols.slice(1).map(([k]) => <td key={k} className="px-5 py-3 text-right text-zinc-400">—</td>)}
              </tr>
            )}
            {[...rows].reverse().map((r) => {
              const k = String(r.step);
              return (
                <Fragment key={k}>
                  <tr className="cursor-pointer hover:bg-zinc-50" onClick={() => setOpen(open === k ? null : k)}>
                    <td className="px-5 py-3">
                      <span className="flex items-center gap-2">
                        <span className={`text-zinc-400 transition ${open === k ? "rotate-90" : ""}`}>›</span>
                        <span className="font-mono text-[15px] text-ember-500">train@{r.step}</span>
                      </span>
                    </td>
                    {cols.map(([c]) => <td key={c} className="px-5 py-3 text-right font-mono tabular-nums">{fmt(c, r[c])}</td>)}
                  </tr>
                  {open === k && (
                    <tr className="bg-zinc-50">
                      <td colSpan={cols.length + 1} className="px-5 py-3">
                        <div className="grid grid-cols-2 gap-x-8 gap-y-1 font-mono text-xs sm:grid-cols-3">
                          {Object.entries(r).map(([mk, mv]) => (
                            <div key={mk} className="flex justify-between gap-3"><span className="text-zinc-500">{mk}</span>
                              <span>{typeof mv === "number" ? (Math.abs(mv) < 0.01 && mv !== 0 ? mv.toExponential(2) : +mv.toFixed(4)) : String(mv)}</span></div>
                          ))}
                        </div>
                      </td>
                    </tr>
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

function CheckpointActions({ c, projectId }: { c: Checkpoint; projectId: string }) {
  const [state, setState] = useState(c.promotion_status);
  const [msg, setMsg] = useState<string | null>(null);
  if (!c.r2_prefix.startsWith("runs/")) return null; // still on the GPU machine
  async function promote() {
    try {
      await post(`/v1/checkpoints/${c.id}/promote`);
      setState("pending");
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function deploy() {
    const name = prompt("Deployment name (clients call it as <project>/<name>):");
    if (!name) return;
    try {
      const d = await post<{ model: string }>(`/v1/projects/${projectId}/deployments`, { name, checkpoint_id: c.id });
      setMsg(`Deployed as ${d.model}; see the project's Deployments tab.`);
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function deployHf() {
    let org: string | null = null;
    try { org = (await api<{ org: string | null }>("/v1/huggingface/config")).org; } catch { /* ignore */ }
    const label = org ? `Model name (pushes to ${org}/<name>):` : "Hugging Face repo (e.g. username/my-model):";
    const input = prompt(label);
    if (!input?.trim()) return;
    const isPublic = confirm("Make the Hugging Face repository public?\n\nOK = Public, Cancel = Private");
    try {
      const job = await post<{ id: string; spec: Record<string, unknown> }>(`/v1/checkpoints/${c.id}/huggingface`, {
        repo_id: input.trim(),
        private: !isPublic,
      });
      const target = String(job.spec?.repo_id ?? input.trim());
      setMsg(`Hugging Face deploy queued (run ${job.id.slice(0, 8)}) -> ${target}.`);
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function download() {
    try {
      const files = await api<{ path: string; url: string }[]>(`/v1/checkpoints/${c.id}/files`);
      for (const f of files) window.open(f.url, "_blank");
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function remove() {
    if (!confirm(`Delete checkpoint ${c.step} and its files? This can't be undone.`)) return;
    try { await del(`/v1/checkpoints/${c.id}`); setMsg("Deleted."); }
    catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  return (
    <span className="space-x-2 text-xs">
      <button className="text-zinc-500 hover:underline" onClick={download}>Download</button>
      <button className="text-zinc-500 hover:underline" onClick={remove}>Delete</button>
      {state === "available" ? <button className="font-medium hover:underline" onClick={deploy}>Deploy…</button>
        : state === "pending" ? <span className="text-zinc-500">promoting…</span>
        : <button className="font-medium hover:underline" onClick={promote}>{state === "failed" ? "Retry promote" : "Promote"}</button>}
      <button className="text-zinc-600 hover:underline" onClick={deployHf}>Deploy to HF…</button>
      {(msg || c.promotion_error) && <span className="block text-zinc-500">{msg ?? c.promotion_error}</span>}
    </span>
  );
}

/** Polls only for events newer than the last one we have (after_id). */
function useEvents(runId: string, active: boolean): RunEvent[] {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const last = useRef(0);

  useEffect(() => {
    let stop = false;
    async function tick() {
      try {
        const fresh = await api<RunEvent[]>(`/v1/runs/${runId}/events?after_id=${last.current}`);
        if (!stop && fresh.length) {
          last.current = fresh[fresh.length - 1].id;
          setEvents((prev) => [...prev, ...fresh]);
        }
      } catch {
        /* the page-level error shows connection problems */
      }
    }
    tick();
    if (!active) return () => { stop = true; };
    const t = setInterval(tick, 3000);
    return () => { stop = true; clearInterval(t); };
  }, [runId, active]);

  return events;
}
