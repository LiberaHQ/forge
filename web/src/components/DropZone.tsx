"use client";

import { useState } from "react";

/** A box you drop a file on, or click to pick one. */
export function DropZone({ accept, file, onFile, hint }: { accept: string; file: File | null; onFile: (f: File | null) => void; hint: string }) {
  const [over, setOver] = useState(false);
  return (
    <label
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); onFile(e.dataTransfer.files?.[0] ?? null); }}
      className={`flex cursor-pointer flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed px-4 py-6 text-center text-sm transition ${
        over ? "border-ember-500 bg-ember-50 dark:bg-ember-500/10" : "border-zinc-300 hover:border-zinc-400 dark:border-zinc-700"}`}>
      <input type="file" accept={accept} className="hidden" onChange={(e) => onFile(e.target.files?.[0] ?? null)} />
      {file ? <><span className="font-medium">{file.name}</span><span className="text-xs text-zinc-500">{(file.size / 1024).toFixed(0)} KB · click or drop to change</span></>
        : <><span className="font-medium">Drop a file here, or click to choose</span><span className="text-xs text-zinc-500">{hint}</span></>}
    </label>
  );
}
