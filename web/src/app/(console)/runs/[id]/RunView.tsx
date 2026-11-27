"use client";

import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Badge, Button, Card, Crumbs, Empty, ErrorNote, ago, duration } from "@/components/ui";
import { api, post, type Checkpoint, type Project, type Run, type RunEvent } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { EvalSection, LossSection } from "@/components/RunSections";

const ACTIVE = new Set(["queued", "provisioning", "running"]);

export default function RunView() {
  const { id } = useParams<{ id: string }>();
  const { data: run, error, reload } = useApi<Run>(`/v1/runs/${id}`, 5000);
  const { data: project } = useApi<Project>(run ? `/v1/projects/${run.project_id}` : null);
  const { data: checkpoints } = useApi<Checkpoint[]>(`/v1/runs/${id}/checkpoints`, 10000);
  const events = useEvents(id, run ? ACTIVE.has(run.status) : true);
  const [cancelError, setCancelError] = useState<string | null>(null);

  async function cancel() {
    if (!confirm("Cancel this run?")) return;
    try {
      await post(`/v1/runs/${id}/cancel`);
      reload();
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <Crumbs items={[
        { href: "/projects", label: "Projects" },
        { href: run ? `/projects/${run.project_id}` : undefined, label: project?.name ?? "…" },
        { label: `run ${id.slice(0, 8)}` },
      ]} />
      <ErrorNote error={error} />
      {run && (
        <>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <h1 className="font-mono text-2xl font-semibold">{id.slice(0, 8)}</h1>
              <Badge status={run.status} />
            </div>
            {ACTIVE.has(run.status) && <Button variant="danger" onClick={cancel}>Cancel run</Button>}
          </div>
          <ErrorNote error={cancelError ?? run.error} />
          <div className="grid gap-4 sm:grid-cols-4">
            <Stat label="Kind" value={run.kind} />
            <Stat label="Model" value={String(run.spec.model ?? "—")} />
            <Stat label="Duration" value={duration(run.started_at, run.finished_at)} />
            <Stat label="Est. cost" value={run.cost_estimate_usd != null ? `$${run.cost_estimate_usd.toFixed(2)}` : "—"} />
          </div>
          <EvalSection run={run} />
          <LossSection run={run} events={events} />
          <Card title="Logs">
            {events.length === 0 ? <Empty>No events yet.</Empty> : (
              <pre className="max-h-96 overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-xs leading-5 text-zinc-200">
                {events.map((e) => (
                  <div key={e.id} className={e.level === "error" ? "text-red-400" : e.level === "warning" ? "text-amber-300" : ""}>
                    <span className="text-zinc-500">{new Date(e.time).toLocaleTimeString()}</span> {e.message}
                  </div>
                ))}
              </pre>
            )}
          </Card>
          <Card title="Checkpoints">
            {!checkpoints || checkpoints.length === 0 ? <Empty>No checkpoints yet.</Empty> : (
              <table className="w-full text-sm">
                <thead className="text-left text-xs uppercase text-zinc-500">
                  <tr><th className="pb-2">Step</th><th>Metrics</th><th>Location</th><th>Saved</th><th /></tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {checkpoints.map((c) => (
                    <tr key={c.id}>
                      <td className="py-2 font-mono">{c.step}{c.promoted && " ★"}</td>
                      <td className="font-mono text-xs">
                        {Object.entries(c.metrics).map(([k, v]) => `${k}=${typeof v === "number" ? v.toFixed(3) : v}`).join("  ")}
                      </td>
                      <td className="font-mono text-xs text-zinc-500">{c.r2_prefix}</td>
                      <td className="text-zinc-500">{ago(c.created_at)}</td>
                      <td className="text-right"><CheckpointActions c={c} projectId={run.project_id} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <Card title="Spec">
            <pre className="overflow-auto rounded-md bg-zinc-100 p-3 font-mono text-xs dark:bg-zinc-950">
              {JSON.stringify(run.spec, null, 2)}
            </pre>
          </Card>
        </>
      )}
    </div>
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
  return (
    <span className="space-x-2 text-xs">
      {state === "available" ? <button className="font-medium hover:underline" onClick={deploy}>Deploy…</button>
        : state === "pending" ? <span className="text-zinc-500">promoting…</span>
        : <button className="font-medium hover:underline" onClick={promote}>{state === "failed" ? "Retry promote" : "Promote"}</button>}
      {(msg || c.promotion_error) && <span className="block text-zinc-500">{msg ?? c.promotion_error}</span>}
    </span>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-xs uppercase text-zinc-500">{label}</div>
      <div className="mt-1 truncate font-medium" title={value}>{value}</div>
    </div>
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
