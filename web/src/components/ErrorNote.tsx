"use client";

import Link from "next/link";
import { useState } from "react";
import { explain } from "@/lib/errors";
import { useLastProject } from "@/lib/project";

/** An error in plain words with the next step as a button; the raw message stays under "Details". */
export function ErrorNote({ error, pid }: { error: string | null; pid?: string | null }) {
  const remembered = useLastProject();
  const [open, setOpen] = useState(false);
  if (!error) return null;
  const x = explain(error, pid ?? remembered);
  if (!x) {
    return <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">{error}</p>;
  }
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="font-semibold">{x.title}</div>
          {x.hint && <div className="mt-0.5 text-red-800/90 dark:text-red-200/85">{x.hint}</div>}
        </div>
        {x.action && (
          <Link href={x.action.href}
            className="shrink-0 rounded-lg bg-red-700 px-3 py-1.5 text-[13px] font-medium text-white hover:bg-red-800 dark:bg-red-500/80 dark:hover:bg-red-500">
            {x.action.label}
          </Link>
        )}
      </div>
      <button onClick={() => setOpen((o) => !o)} className="mt-2 text-xs text-red-700/80 underline-offset-2 hover:underline dark:text-red-300/80">
        {open ? "Hide details" : "Details"}
      </button>
      {open && <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-xs text-red-800/80 dark:text-red-200/70">{error}</pre>}
    </div>
  );
}
