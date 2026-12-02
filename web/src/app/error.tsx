"use client";

import Link from "next/link";
import { useEffect } from "react";
import { LogoMark } from "@/components/Logo";
import { X_URL } from "@/components/Logo";

/** Something broke while showing a page: say so plainly and offer a way on, instead of a blank screen. */
export default function Error({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { console.error(error); }, [error]);
  return (
    <main className="flex min-h-[70vh] flex-1 items-center justify-center bg-zinc-50 px-6 text-zinc-900">
      <div className="max-w-md text-center">
        <div className="flex justify-center"><LogoMark size={40} /></div>
        <h1 className="mt-6 text-2xl font-semibold tracking-tight">Something went wrong on this page</h1>
        <p className="mt-2 text-[15px] text-zinc-500">
          Your runs, models and credit are safe: this only affected what your browser was showing. Try again, or go
          back to your projects.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <button onClick={reset} className="rounded-lg bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-700">Try again</button>
          <Link href="/projects" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-100">Your projects</Link>
          <a href={X_URL} target="_blank" rel="noreferrer" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-100">Tell us on X</a>
        </div>
        {error.digest && <p className="mt-4 font-mono text-xs text-zinc-400">Error id {error.digest}</p>}
      </div>
    </main>
  );
}
