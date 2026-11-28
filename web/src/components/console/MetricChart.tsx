"use client";

import { useMemo, useRef, useState } from "react";
import { Icons } from "./icons";

export interface Series { name: string; color: string; points: { x: number; y: number }[] }
type Kind = "line" | "dots" | "bars";

/** Exponential moving average, like TensorBoard's smoothing slider (0 = raw). */
function smooth(points: { x: number; y: number }[], alpha: number) {
  if (alpha <= 0) return points;
  let last = points[0]?.y ?? 0;
  return points.map((p) => { last = last * alpha + p.y * (1 - alpha); return { x: p.x, y: last }; });
}

const SMOOTHING = [0, 0.3, 0.6, 0.9];

/** Card-style chart: raw values as dots, smoothed curve as a line, chart-type toggle, crosshair tooltip. */
export default function MetricChart({ title, series, xLabel = "step", format = (v: number) => v.toFixed(3) }: {
  title: string; series: Series[]; xLabel?: string; format?: (v: number) => string;
}) {
  const [kind, setKind] = useState<Kind>("line");
  const [s, setS] = useState(0.3);
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const W = 900, H = 300, L = 56, R = 20, T = 18, B = 34;

  const g = useMemo(() => {
    const all = series.flatMap((x) => x.points);
    if (!all.length) return null;
    const xs = all.map((p) => p.x), ys = all.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    let y0 = Math.min(...ys), y1 = Math.max(...ys);
    const pad = (y1 - y0 || Math.abs(y1) || 1) * 0.08;
    y0 -= pad; y1 += pad;
    const sx = (x: number) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
    const sy = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
    const yTicks = Array.from({ length: 5 }, (_, i) => y0 + ((y1 - y0) * i) / 4);
    const step = Math.max(1, Math.ceil((x1 - x0) / 4));
    const xTicks: number[] = [];
    for (let x = x0; x <= x1 + 1e-9; x += step) xTicks.push(Math.round(x));
    const xsAll = Array.from(new Set(xs)).sort((a, b) => a - b);
    return { sx, sy, yTicks, xTicks, xsAll, y0 };
  }, [series]);

  if (!g) return null;
  const curve = (pts: { x: number; y: number }[]) => {
    // Monotone-ish smooth path through the points (Catmull-Rom to Bezier).
    const p = pts.map((q) => [g.sx(q.x), g.sy(q.y)]);
    if (p.length < 3) return p.map(([x, y], i) => `${i ? "L" : "M"}${x},${y}`).join("");
    let d = `M${p[0][0]},${p[0][1]}`;
    for (let i = 0; i < p.length - 1; i++) {
      const [x0, y0] = p[i - 1] ?? p[i], [x1, y1] = p[i], [x2, y2] = p[i + 1], [x3, y3] = p[i + 2] ?? p[i + 1];
      d += `C${x1 + (x2 - x0) / 6},${y1 + (y2 - y0) / 6} ${x2 - (x3 - x1) / 6},${y2 - (y3 - y1) / 6} ${x2},${y2}`;
    }
    return d;
  };

  function move(e: React.PointerEvent<SVGSVGElement>) {
    const box = svg.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    let best = g!.xsAll[0];
    for (const v of g!.xsAll) if (Math.abs(g!.sx(v) - x) < Math.abs(g!.sx(best) - x)) best = v;
    setHover(best);
  }

  const barW = Math.max(2, Math.min(14, ((W - L - R) / Math.max(1, g.xsAll.length)) * 0.5));
  return (
    <section className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
      <div className="flex min-h-14 items-center justify-between gap-4 border-b border-zinc-200 px-5 py-2.5">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        <div className="flex items-center gap-2">
          <button title="Smoothing (click to change)" onClick={() => setS((v) => SMOOTHING[(SMOOTHING.indexOf(v) + 1) % SMOOTHING.length])}
            className="flex items-center gap-1.5 rounded-lg border border-zinc-200 px-2.5 py-1.5 text-[13px] font-medium hover:bg-zinc-50">
            <Icons.lineChart width={16} height={16} /> {Math.round(s * 100)}%
          </button>
          <div className="flex rounded-lg border border-zinc-200 p-0.5">
            {([["dots", Icons.dots], ["bars", Icons.barChart], ["line", Icons.lineChart]] as const).map(([k, Icon]) => (
              <button key={k} title={k} onClick={() => setKind(k)}
                className={`rounded-md px-2 py-1 ${kind === k ? "bg-zinc-100 text-zinc-900" : "text-zinc-400 hover:text-zinc-700"}`}>
                <Icon width={16} height={16} />
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="relative px-3 pb-3 pt-2">
        <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="w-full touch-none select-none" role="img"
          aria-label={`${title}: ${series.map((x) => `${x.name} ${x.points.length} points`).join(", ")}`}
          onPointerMove={move} onPointerLeave={() => setHover(null)}>
          {g.yTicks.map((t) => (
            <g key={t}>
              <line x1={L} x2={W - R} y1={g.sy(t)} y2={g.sy(t)} className="stroke-[#efece6] dark:stroke-zinc-800" strokeDasharray="3 4" />
              <text x={L - 10} y={g.sy(t)} dy="0.32em" textAnchor="end" fontSize="12" fill="#7a756a">{format(t)}</text>
            </g>
          ))}
          {g.xTicks.map((t) => <text key={t} x={g.sx(t)} y={H - 10} textAnchor="middle" fontSize="12" fill="#7a756a">{t}</text>)}
          {series.map((se, si) => {
            const sm = smooth(se.points, s);
            return (
              <g key={se.name}>
                {kind === "bars" && se.points.map((p) => (
                  <rect key={p.x} x={g.sx(p.x) - barW / 2 + si * (barW + 1) - ((series.length - 1) * (barW + 1)) / 2}
                    y={g.sy(p.y)} width={barW} height={Math.max(0, H - B - g.sy(p.y))} rx={2} fill={se.color} opacity={0.85} />
                ))}
                {kind !== "bars" && se.points.map((p) => <circle key={p.x} cx={g.sx(p.x)} cy={g.sy(p.y)} r={kind === "dots" ? 4.5 : 3.5} fill={se.color} />)}
                {kind === "line" && se.points.length > 1 && <path d={curve(sm)} fill="none" stroke={se.color} strokeWidth={2.2} strokeLinecap="round" />}
              </g>
            );
          })}
          {hover != null && <line x1={g.sx(hover)} x2={g.sx(hover)} y1={T} y2={H - B} stroke="#a29d91" strokeWidth={1} />}
        </svg>
        {hover != null && (
          <div className="pointer-events-none absolute top-3 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs shadow-md"
            style={{ left: `${(g.sx(hover) / W) * 100}%`, transform: g.sx(hover) > W * 0.65 ? "translateX(calc(-100% - 12px))" : "translateX(12px)" }}>
            <div className="mb-1 text-zinc-500">{xLabel} {hover}</div>
            {series.map((se) => {
              const p = se.points.find((q) => q.x === hover);
              return p ? (
                <div key={se.name} className="flex items-center gap-2">
                  <span className="h-0.5 w-3 rounded" style={{ background: se.color }} />
                  <span className="font-mono font-semibold">{format(p.y)}</span><span className="text-zinc-500">{se.name}</span>
                </div>
              ) : null;
            })}
          </div>
        )}
        {series.length > 1 && (
          <div className="mt-1 flex justify-center gap-6 text-[13px] text-zinc-700">
            {series.map((se) => <span key={se.name} className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full" style={{ background: se.color }} />{se.name}</span>)}
          </div>
        )}
      </div>
    </section>
  );
}
