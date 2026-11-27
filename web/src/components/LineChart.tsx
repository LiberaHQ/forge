"use client";

import { useMemo, useRef, useState } from "react";

export interface Point { x: number; y: number }

/** One-series line chart: 2px line, recessive grid, crosshair + tooltip snapping to the nearest x,
 *  and a table view. The title names the series, so there is no legend. */
export default function LineChart({
  points, title, xLabel, yLabel, format = (v) => v.toFixed(3),
}: {
  points: Point[]; title: string; xLabel: string; yLabel: string; format?: (v: number) => string;
}) {
  const W = 640, H = 220, L = 48, R = 12, T = 12, B = 32;
  const svgRef = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);

  const g = useMemo(() => {
    const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    let y0 = Math.min(...ys), y1 = Math.max(...ys);
    const pad = (y1 - y0 || 1) * 0.1;
    y0 -= pad; y1 += pad;
    const sx = (x: number) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
    const sy = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
    const yTicks = Array.from({ length: 4 }, (_, i) => y0 + ((y1 - y0) * (i + 0.5)) / 4);
    const xTicks = Array.from(new Set([x0, Math.round((x0 + x1) / 2), x1]));
    const d = points.map((p, i) => `${i ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join("");
    return { sx, sy, yTicks, xTicks, d };
  }, [points]);

  if (points.length < 2) return <p className="py-6 text-center text-sm text-zinc-500">Not enough points to chart yet.</p>;

  function move(e: React.PointerEvent<SVGSVGElement>) {
    const box = svgRef.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(g.sx(p.x) - x) < Math.abs(g.sx(points[best].x) - x)) best = i; });
    setHover(best);
  }

  const hp = hover != null ? points[hover] : null;
  return (
    <figure>
      <div className="mb-2 flex items-baseline justify-between">
        <figcaption className="text-sm font-medium">{title}</figcaption>
        <button className="text-xs text-zinc-500 hover:underline" onClick={() => setShowTable((v) => !v)}>
          {showTable ? "Show chart" : "Show table"}
        </button>
      </div>
      {showTable ? (
        <div className="max-h-64 overflow-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-zinc-500"><tr><th>{xLabel}</th><th>{yLabel}</th></tr></thead>
            <tbody>{points.map((p) => <tr key={p.x}><td className="font-mono">{p.x}</td><td className="font-mono">{format(p.y)}</td></tr>)}</tbody>
          </table>
        </div>
      ) : (
        <div className="relative">
          <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} className="w-full touch-none select-none" role="img"
            aria-label={`${title}: ${yLabel} from ${format(points[0].y)} to ${format(points[points.length - 1].y)}`}
            onPointerMove={move} onPointerLeave={() => setHover(null)}>
            {g.yTicks.map((t) => (
              <g key={t}>
                <line x1={L} x2={W - R} y1={g.sy(t)} y2={g.sy(t)} className="stroke-zinc-200 dark:stroke-zinc-800" strokeWidth={1} />
                <text x={L - 6} y={g.sy(t)} dy="0.32em" textAnchor="end" className="fill-zinc-500 text-[11px]">{format(t)}</text>
              </g>
            ))}
            {g.xTicks.map((t) => (
              <text key={t} x={g.sx(t)} y={H - 10} textAnchor="middle" className="fill-zinc-500 text-[11px]">{t}</text>
            ))}
            <path d={g.d} fill="none" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round"
              className="stroke-[#2a78d6] dark:stroke-[#3987e5]" />
            {hp && (
              <>
                <line x1={g.sx(hp.x)} x2={g.sx(hp.x)} y1={T} y2={H - B} className="stroke-zinc-400" strokeWidth={1} />
                <circle cx={g.sx(hp.x)} cy={g.sy(hp.y)} r={4} strokeWidth={2}
                  className="fill-[#2a78d6] stroke-white dark:fill-[#3987e5] dark:stroke-zinc-900" />
              </>
            )}
          </svg>
          {hp && (
            <div className="pointer-events-none absolute top-0 rounded-md border border-zinc-200 bg-white px-2 py-1 text-xs shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
              style={{ left: `calc(${(g.sx(hp.x) / W) * 100}% + 8px)`, transform: g.sx(hp.x) > W * 0.7 ? "translateX(calc(-100% - 16px))" : undefined }}>
              <div className="font-mono font-semibold">{format(hp.y)}</div>
              <div className="text-zinc-500">{xLabel} {hp.x}</div>
            </div>
          )}
          <div className="mt-1 text-right text-[11px] text-zinc-500">{xLabel} →</div>
        </div>
      )}
    </figure>
  );
}
