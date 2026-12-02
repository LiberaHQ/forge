import Link from "next/link";
import { LogoMark } from "@/components/Logo";

export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-1 items-center justify-center bg-zinc-50 px-6 text-zinc-900">
      <div className="max-w-md text-center">
        <div className="flex justify-center"><LogoMark size={40} /></div>
        <p className="mt-6 font-mono text-sm text-zinc-500">404</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">This page doesn&apos;t exist</h1>
        <p className="mt-2 text-[15px] text-zinc-500">
          The link may be old, or the project, run or model it pointed to was deleted.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <Link href="/projects" className="rounded-lg bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-700">Go to your projects</Link>
          <Link href="/docs" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-100">Read the docs</Link>
          <Link href="/" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-100">Home</Link>
        </div>
      </div>
    </main>
  );
}
