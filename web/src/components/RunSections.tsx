"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import LineChart from "@/components/LineChart";
import { Card, Empty } from "@/components/ui";
import { api, evalResult, type Run, type RunEvent, type Score, type Trace } from "@/lib/api";
import { useApi } from "@/lib/hooks";

/** Training loss: stored metrics once the run finishes, live "step N  loss X" log lines before that. */
export function LossSection({ run, events }: { run: Run; events: RunEvent[] }) {
  const done = !["queued", "provisioning", "running"].includes(run.status);
  const { data: metrics } = useApi<{ step: number; loss?: number }[]>(done ? `/v1/runs/${run.id}/metrics` : null);
  const points = useMemo(() => {
    const stored = (metrics ?? []).filter((m) => typeof m.loss === "number").map((m) => ({ x: m.step, y: m.loss! }));
    if (stored.length) return stored;
    return events.flatMap((e) => {
      const m = e.message.match(/^step (\d+)\s+loss ([\d.]+)/);
      return m ? [{ x: Number(m[1]), y: Number(m[2]) }] : [];
    });
  }, [metrics, events]);
  if (run.kind === "eval") return null;
  return (
    <Card title="Loss">
      {points.length ? <LineChart points={points} title="Training loss" xLabel="step" yLabel="loss" />
        : <Empty>No loss logged yet.</Empty>}
    </Card>
  );
}

export function EvalSection({ run }: { run: Run }) {
  const done = run.status === "succeeded";
  const { data: scores } = useApi<Score[]>(done ? `/v1/runs/${run.id}/scores` : null);
  const [failedOnly, setFailedOnly] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  if (run.kind !== "eval") return null;
  const shown = (scores ?? []).filter((s) => !failedOnly || s.score < 1 || s.error);
  const r = evalResult(run);
  return (
    <>
      {r && (
        <div className="grid gap-4 sm:grid-cols-4">
          <Tile label="Mean score" value={r.mean_score.toFixed(3)} />
          <Tile label="Pass rate" value={`${(r.pass_rate * 100).toFixed(1)}%`} />
          <Tile label="Tasks" value={String(r.tasks)} />
          <Tile label="Errors" value={String(r.errors)} />
        </div>
      )}
      <Card title="Scores" actions={
        <div className="flex items-center gap-4 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={failedOnly} onChange={(e) => setFailedOnly(e.target.checked)} />
            Failed only
          </label>
          <Link href={`/compare?project=${run.project_id}&a=${run.id}`} className="hover:underline">Compare…</Link>
        </div>
      }>
        {!done ? <Empty>Scores appear when the eval finishes.</Empty> : shown.length === 0 ? <Empty>Nothing to show.</Empty> : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500">
              <tr><th className="pb-2">Task</th><th>Score</th><th>Why</th><th className="text-right">Time</th></tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {shown.map((s) => (
                <tr key={s.task_id} onClick={() => setOpen(open === s.task_id ? null : s.task_id)}
                  className="cursor-pointer align-top hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                  <td className="py-2 font-mono">{s.task_id}</td>
                  <td><ScoreBadge score={s.score} /></td>
                  <td className={s.error ? "text-red-600" : "text-zinc-600 dark:text-zinc-400"}>
                    {(s.error ?? s.explanation).split("\n")[0]}
                    {open === s.task_id && <TraceView runId={run.id} taskId={s.task_id} />}
                  </td>
                  <td className="text-right text-zinc-500">{s.seconds.toFixed(1)}s</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function TraceView({ runId, taskId }: { runId: string; taskId: string }) {
  const [trace, setTrace] = useState<Trace | null | undefined>(undefined);
  useEffect(() => {
    api<{ traces: Trace[] }>(`/v1/runs/${runId}/traces?task_id=${encodeURIComponent(taskId)}`)
      .then((r) => setTrace(r.traces[0] ?? null)).catch(() => setTrace(null));
  }, [runId, taskId]);
  if (trace === undefined) return <p className="mt-2 text-xs text-zinc-500">Loading trace…</p>;
  if (trace === null) return <p className="mt-2 text-xs text-zinc-500">No trace stored.</p>;
  return (
    <div className="mt-3 space-y-2 text-zinc-900 dark:text-zinc-100" onClick={(e) => e.stopPropagation()}>
      {trace.messages.map((m, i) => (
        <div key={i} className={`rounded-md p-2 text-xs ${m.role === "assistant" ? "bg-blue-50 dark:bg-blue-950/40"
          : m.role === "system" ? "bg-zinc-100 text-zinc-500 dark:bg-zinc-800" : "bg-zinc-50 dark:bg-zinc-900"}`}>
          <div className="mb-1 font-semibold uppercase text-zinc-500">{m.role}</div>
          <div className="whitespace-pre-wrap">{m.content}</div>
        </div>
      ))}
      <div className="text-xs">
        <span className="font-semibold">Grader:</span> {trace.explanation}
        {trace.model_calls.length > 0 && <span className="text-zinc-500"> · {trace.model_calls.length} model call(s),{" "}
          {trace.model_calls.reduce((a, c) => a + c.completion_tokens, 0)} tokens out</span>}
      </div>
      {trace.error && <pre className="overflow-auto rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{trace.error}</pre>}
    </div>
  );
}

export function ScoreBadge({ score }: { score: number }) {
  const cls = score >= 1 ? "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300"
    : score > 0 ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
    : "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300";
  return <span className={`rounded-full px-2 py-0.5 font-mono text-xs ${cls}`}>{score.toFixed(2)}</span>;
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-xs uppercase text-zinc-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
    </div>
  );
}
