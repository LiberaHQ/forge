import { Suspense } from "react";
import { WorkflowsPage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WorkflowsPage />
    </Suspense>
  );
}
