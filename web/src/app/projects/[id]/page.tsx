import { Suspense } from "react";
import ProjectView from "./ProjectView";

// The view reads the URL (useParams), so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-zinc-500">Loading…</p>}>
      <ProjectView />
    </Suspense>
  );
}
