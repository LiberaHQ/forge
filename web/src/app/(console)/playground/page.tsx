import { Suspense } from "react";
import PlaygroundView from "./PlaygroundView";

// The view reads the URL (useSearchParams), so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-zinc-500">Loading…</p>}>
      <PlaygroundView />
    </Suspense>
  );
}
