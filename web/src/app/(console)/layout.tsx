import { Suspense } from "react";
import Header from "@/components/Header";

export default function ConsoleLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-full flex-1 flex-col bg-zinc-50 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <Suspense fallback={<div className="h-[53px] border-b border-zinc-200 dark:border-zinc-800" />}>
        <Header />
      </Suspense>
      <main className="mx-auto w-full max-w-5xl flex-1 px-6 py-8">{children}</main>
    </div>
  );
}
