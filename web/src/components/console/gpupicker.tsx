"use client";

import { inputCls } from "@/components/ui";
import { useApi } from "@/lib/hooks";

interface GpuChoice { id: string; label: string; status: string }

/** Which GPU a run or deployment uses: the workspace's default, the shared GPU, or one of its rented GPUs. Shows
 * nothing while the workspace has no GPUs of its own (everything uses the shared GPU then). */
export function GpuPicker({ value, onChange, what = "run" }: { value: string; onChange: (v: string) => void; what?: string }) {
  const { data } = useApi<{ options: GpuChoice[] }>("/v1/gpus/choices", 30000);
  if (!data || data.options.length <= 2) return null;
  return (
    <label className="block max-w-sm space-y-1">
      <span className="text-xs text-zinc-500">GPU for this {what}</span>
      <select className={inputCls} value={value} onChange={(e) => onChange(e.target.value)}>
        {data.options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select>
    </label>
  );
}
