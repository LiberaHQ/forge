import { Suspense } from "react";
import CompareView from "./CompareView";

// The view reads the URL (useSearchParams), so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-zinc-500">Loading…</p>}>
      <CompareView />
    </Suspense>
  );
}
