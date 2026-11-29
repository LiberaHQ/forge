"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Card, Empty } from "@/components/ui";
import { api, evalResult, put, type Run, type Score, type Span, type Trace } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export function EvalSection({ run }: { run: Run }) {
  const done = run.status === "succeeded";
  const { data: scores, reload: reloadScores } = useApi<Score[]>(done ? `/v1/runs/${run.id}/scores` : null);
  const { data: agree, reload: reloadAgree } = useApi<{ rated: number; agree: number | null; mean_gap: number | null }>(
    done && run.kind === "eval" ? `/v1/runs/${run.id}/agreement` : null);
  async function rate(taskId: string, score: number | null) {
    await put(`/v1/runs/${run.id}/scores/${encodeURIComponent(taskId)}/rating`, { score });
    reloadScores(); reloadAgree();
  }
  const [failedOnly, setFailedOnly] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  if (run.kind === "judge") return <JudgeSection run={run} scores={scores} />;
  if (run.kind !== "eval" && run.kind !== "grade") return null;
  const shown = (scores ?? []).filter((s) => !failedOnly || s.score < 1 || s.error);
  const r = evalResult(run);
  const res = (run.result ?? {}) as Record<string, unknown>;
  const passK = Object.keys(res).find((k) => k.startsWith("pass_at_"));
  const sets = res.sets as Record<string, Record<string, number>> | undefined;
  return (
    <>
      {r && (
        <div className="grid gap-4 sm:grid-cols-4">
          <Tile label="Mean score" value={r.mean_score.toFixed(3)} />
          <Tile label={passK ? passK.replace("pass_at_", "pass@") : "Pass rate"}
            value={`${(((passK ? res[passK] : r.pass_rate) as number) * 100).toFixed(1)}%`} />
          <Tile label={res.samples ? "Tasks × samples" : "Tasks"} value={res.samples ? `${r.tasks} × ${res.num_samples}` : String(r.tasks)} />
          <Tile label="Errors" value={String(r.errors)} />
        </div>
      )}
      {sets && (
        <Card title="Eval sets">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Set</th><th>Mean</th><th>Pass</th><th>Tasks</th><th>Errors</th></tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {Object.entries(sets).map(([name, s]) => (
                <tr key={name}><td className="py-2 font-medium">{name}</td><td className="font-mono">{s.mean_score.toFixed(3)}</td>
                  <td>{(s.pass_rate * 100).toFixed(0)}%</td><td>{s.tasks}</td><td>{s.errors}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      <Card title="Scores" actions={
        <div className="flex items-center gap-4 text-sm">
          {agree && agree.rated > 0 && (
            <span className="text-zinc-500" title="Pass (0.5 or more) or fail, compared on the answers you rated">
              You and the grader agree on <b className="text-zinc-900 dark:text-zinc-100">{Math.round((agree.agree ?? 0) * 100)}%</b> of {agree.rated} rated · average gap {agree.mean_gap?.toFixed(2)}
            </span>
          )}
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
              <tr><th className="pb-2">Task</th><th>Score</th><th>Why</th>{run.kind === "eval" && <th title="Your own rating, kept next to the grader's">You</th>}<th className="text-right">Time</th></tr>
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
                  {run.kind === "eval" && (
                    <td className="whitespace-nowrap" onClick={(e) => e.stopPropagation()} title={s.rated_by ? `rated by ${s.rated_by}` : "Rate this answer"}>
                      {[[1, "👍", "good answer"], [0, "👎", "bad answer"]].map(([v, icon, label]) => (
                        <button key={String(v)} aria-label={String(label)} onClick={() => rate(s.task_id, s.human_score === v ? null : (v as number))}
                          className={`mr-1 rounded-md px-1.5 py-0.5 text-sm transition ${s.human_score === v ? "bg-ember-100 dark:bg-ember-500/20" : "opacity-40 hover:opacity-100"}`}>
                          {icon}
                        </button>
                      ))}
                      {s.human_score != null && Math.abs(s.human_score - s.score) >= 0.5 && <span className="text-xs text-amber-700" title="the grader scored it differently">≠</span>}
                    </td>
                  )}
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

function JudgeSection({ run, scores }: { run: Run; scores: Score[] | null }) {
  const res = (run.result ?? {}) as { labels?: Record<string, Record<string, number>>; means?: Record<string, number>; errors?: number };
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        {Object.entries(res.labels ?? {}).map(([k, counts]) => (
          <div key={k} className="rounded-lg border border-zinc-200 bg-white p-4">
            <div className="text-xs uppercase text-zinc-500">{k}</div>
            <div className="mt-2 space-y-1 text-sm">
              {Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([v, n]) => (
                <div key={v} className="flex justify-between"><span>{v}</span><span className="font-mono">{n}</span></div>
              ))}
            </div>
          </div>
        ))}
        {Object.entries(res.means ?? {}).map(([k, v]) => <Tile key={k} label={`${k} (mean)`} value={v.toFixed(2)} />)}
      </div>
      <Card title="Annotations">
        {!scores ? <Empty>Annotations appear when the judge finishes.</Empty> : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th className="pb-2">Task</th><th>Labels</th></tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {scores.map((s) => (
                <tr key={s.task_id}><td className="py-2 font-mono">{s.task_id}</td>
                  <td className={s.error ? "text-red-600" : ""}>{s.error ?? Object.entries(s.annotations ?? {}).map(([k, v]) => `${k}: ${v}`).join(" · ")}</td></tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function Spans({ spans }: { spans: Span[] }) {
  const end = Math.max(0.001, ...spans.map((s) => s.start + (s.seconds ?? 0)));
  const depth = (s: Span): number => (s.parent == null ? 0 : 1 + depth(spans.find((x) => x.id === s.parent) ?? { ...s, parent: null }));
  return (
    <div className="rounded-md border border-zinc-200 p-2 text-xs">
      <div className="mb-1 font-semibold uppercase text-zinc-500">Spans</div>
      {spans.map((s) => (
        <div key={s.id} className="flex items-center gap-2 py-0.5" title={JSON.stringify(s.attributes)}>
          <span className="w-40 truncate" style={{ paddingLeft: depth(s) * 12 }}>{s.name}</span>
          <div className="relative h-2 flex-1 rounded bg-zinc-100">
            <div className={`absolute h-2 rounded ${s.error ? "bg-red-400" : "bg-ember-500/70"}`}
              style={{ left: `${(s.start / end) * 100}%`, width: `${Math.max(1, ((s.seconds ?? 0) / end) * 100)}%` }} />
          </div>
          <span className="w-14 text-right font-mono text-zinc-500">{((s.seconds ?? 0) * 1000).toFixed(0)}ms</span>
        </div>
      ))}
    </div>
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
          : m.role === "tool" ? "bg-amber-50 font-mono dark:bg-amber-950/40" : m.role === "system" ? "bg-zinc-100 text-zinc-500 dark:bg-zinc-800" : "bg-zinc-50 dark:bg-zinc-900"}`}>
          <div className="mb-1 font-semibold uppercase text-zinc-500">{m.role === "tool" ? "tool result" : m.role}</div>
          {m.content && <div className="whitespace-pre-wrap">{m.content}</div>}
          {m.tool_calls?.map((c, j) => (
            <div key={j} className="mt-1 font-mono text-[11px] text-blue-900">→ {c.function.name}({c.function.arguments})</div>
          ))}
        </div>
      ))}
      {Array.isArray(trace.metadata?.spans) && (trace.metadata.spans as Span[]).length > 0 && <Spans spans={trace.metadata.spans as Span[]} />}
      {trace.metadata?.annotations != null && (
        <div className="text-xs"><span className="font-semibold">Annotations:</span>{" "}
          {Object.entries(trace.metadata.annotations as Record<string, unknown>).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join("  ")}</div>
      )}
      {Array.isArray(trace.metadata?.subagents) && (trace.metadata.subagents as { prompt: string; answer: string }[]).map((s, i) => (
        <div key={i} className="rounded-md border border-dashed border-zinc-300 p-2 text-xs">
          <div className="font-semibold uppercase text-zinc-500">Subagent</div>
          <div className="text-zinc-600">{s.prompt}</div><div className="mt-1">{s.answer}</div>
        </div>
      ))}
      {trace.metadata?.sandbox != null && (
        <details className="text-xs"><summary className="cursor-pointer font-semibold">Sandbox ({(trace.metadata.sandbox as { backend: string }).backend})</summary>
          <pre className="mt-1 max-h-48 overflow-auto rounded bg-zinc-900 p-2 text-zinc-200">
            {((trace.metadata.sandbox as { actions: Record<string, unknown>[] }).actions).map((a) =>
              `${a.action}${a.command ? `  $ ${a.command}  → exit ${a.exit_code}` : a.path ? `  ${a.path}` : ""}`).join("\n")}
          </pre>
        </details>
      )}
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
