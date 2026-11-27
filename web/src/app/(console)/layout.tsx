import { Suspense } from "react";
import Shell from "@/components/console/Shell";

export default function ConsoleLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<div className="min-h-screen flex-1 bg-zinc-50" />}>
      <Shell>{children}</Shell>
    </Suspense>
  );
}
