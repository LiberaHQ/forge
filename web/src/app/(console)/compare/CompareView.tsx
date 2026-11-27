"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useMemo, useState } from "react";
import { ScoreBadge } from "@/components/RunSections";
import { Card, Crumbs, Empty, ErrorNote, inputCls } from "@/components/ui";
import { api, evalResult, type Project, type Run, type Score, type Trace } from "@/lib/api";
import { useApi } from "@/lib/hooks";

function label(r: Run) {
  const target = r.spec.checkpoint_id ? `checkpoint ${String(r.spec.checkpoint_id).slice(0, 8)}` : String(r.spec.model);
  const res = evalResult(r);
  const score = res ? ` · ${res.mean_score.toFixed(3)}` : "";
  return `${r.id.slice(0, 8)} · ${target} · ${String(r.spec.dataset)}${score}`;
}

export default function CompareView() {
  const params = useSearchParams();
  const router = useRouter();
  const projectId = params.get("project");
  const a = params.get("a") ?? "";
  const b = params.get("b") ?? "";
  const { data: project } = useApi<Project>(projectId ? `/v1/projects/${projectId}` : null);
  const { data: runs, error } = useApi<Run[]>(projectId ? `/v1/projects/${projectId}/runs` : null);
  const evals = (runs ?? []).filter((r) => (r.kind === "eval" || r.kind === "grade") && r.status === "succeeded");
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  const [side, setSide] = useState<Record<string, { scores: Score[]; traces: Map<string, Trace> }>>({});
  useEffect(() => {
    for (const id of [a, b]) {
      if (!id || side[id]) continue;
      Promise.all([
        api<Score[]>(`/v1/runs/${id}/scores`),
        api<{ traces: Trace[] }>(`/v1/runs/${id}/traces?limit=200`),
      ]).then(([scores, t]) => setSide((s) => ({ ...s, [id]: { scores, traces: new Map(t.traces.map((x) => [x.task_id, x])) } })));
    }
  }, [a, b, side]);

  const rows = useMemo(() => {
    if (!side[a] || !side[b]) return [];
    const mb = new Map(side[b].scores.map((s) => [s.task_id, s.score]));
    return side[a].scores.map((s) => ({ task: s.task_id, a: s.score, b: mb.get(s.task_id) }));
  }, [side, a, b]);
  const runA = evals.find((r) => r.id === a), runB = evals.find((r) => r.id === b);
  const better = rows.filter((r) => r.b != null && r.b > r.a).length;
  const worse = rows.filter((r) => r.b != null && r.b < r.a).length;
  const shown = onlyChanged ? rows.filter((r) => r.b !== r.a) : rows;

  function pick(key: "a" | "b", value: string) {
    const q = new URLSearchParams(params.toString());
    q.set(key, value);
    router.replace(`/compare?${q.toString()}`);
  }

  if (!projectId) return <Empty>Open Compare from an eval run.</Empty>;
  return (
    <div className="space-y-6">
      <Crumbs items={[{ href: "/projects", label: "Projects" }, { href: `/projects/${projectId}`, label: project?.name ?? "…" },
        { label: "Compare evals" }]} />
      <h1 className="text-2xl font-semibold">Compare evals</h1>
      <ErrorNote error={error} />
      <div className="grid gap-4 sm:grid-cols-2">
        {(["a", "b"] as const).map((k) => (
          <label key={k} className="space-y-1">
            <span className="text-xs uppercase text-zinc-500">{k === "a" ? "Baseline (A)" : "Candidate (B)"}</span>
            <select className={inputCls} value={k === "a" ? a : b} onChange={(e) => pick(k, e.target.value)}>
              <option value="">Pick a finished eval…</option>
              {evals.map((r) => <option key={r.id} value={r.id}>{label(r)}</option>)}
            </select>
          </label>
        ))}
      </div>
      {runA && runB && evalResult(runA) && evalResult(runB) && (
        <div className="grid gap-4 sm:grid-cols-3">
          <Delta label="Mean score" a={evalResult(runA)!.mean_score} b={evalResult(runB)!.mean_score} fmt={(v) => v.toFixed(3)} />
          <Delta label="Pass rate" a={evalResult(runA)!.pass_rate} b={evalResult(runB)!.pass_rate} fmt={(v) => `${(v * 100).toFixed(1)}%`} />
          <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
            <div className="text-xs uppercase text-zinc-500">Per task</div>
            <div className="mt-1 text-sm"><b className="tabular-nums">{better}</b> better · <b className="tabular-nums">{worse}</b> worse ·{" "}
              <b className="tabular-nums">{rows.length - better - worse}</b> same</div>
          </div>
        </div>
      )}
      {a && b && (
        <Card title="Tasks" actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} /> Only changed
          </label>
        }>
          {!rows.length ? <Empty>Loading scores…</Empty> : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-zinc-500">
                <tr><th className="pb-2">Task</th><th>A</th><th>B</th><th>Change</th></tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {shown.map((r) => (
                  <Fragment key={r.task}>
                    <tr onClick={() => setOpen(open === r.task ? null : r.task)} className="cursor-pointer hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="py-2 font-mono">{r.task}</td>
                      <td><ScoreBadge score={r.a} /></td>
                      <td>{r.b != null ? <ScoreBadge score={r.b} /> : "—"}</td>
                      <td className="font-mono text-xs">
                        {r.b == null || r.b === r.a ? <span className="text-zinc-400">same</span>
                          : r.b > r.a ? <span>▲ +{(r.b - r.a).toFixed(2)} better</span> : <span>▼ {(r.b - r.a).toFixed(2)} worse</span>}
                      </td>
                    </tr>
                    {open === r.task && (
                      <tr><td colSpan={4} className="pb-4">
                        <div className="grid gap-3 sm:grid-cols-2">
                          {[a, b].map((id, i) => {
                            const t = side[id]?.traces.get(r.task);
                            const answer = t?.messages.filter((m) => m.role === "assistant").at(-1)?.content;
                            return (
                              <div key={id} className="rounded-md bg-zinc-50 p-3 text-xs dark:bg-zinc-900">
                                <div className="mb-1 font-semibold uppercase text-zinc-500">{i ? "B" : "A"} answer</div>
                                <div className="whitespace-pre-wrap">{answer ?? "—"}</div>
                                <div className="mt-2 text-zinc-500">{t?.explanation}</div>
                              </div>
                            );
                          })}
                        </div>
                      </td></tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
    </div>
  );
}

function Delta({ label, a, b, fmt }: { label: string; a: number; b: number; fmt: (v: number) => string }) {
  const d = b - a;
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-xs uppercase text-zinc-500">{label}</div>
      <div className="mt-1 text-lg font-semibold tabular-nums">{fmt(a)} → {fmt(b)}</div>
      <div className="text-sm text-zinc-500">{d === 0 ? "no change" : `${d > 0 ? "▲" : "▼"} ${fmt(Math.abs(d))} ${d > 0 ? "higher" : "lower"}`}</div>
    </div>
  );
}
