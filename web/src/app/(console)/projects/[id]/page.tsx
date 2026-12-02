import { Suspense } from "react";
import { ProjectOverview } from "@/components/console/guide";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <ProjectOverview />
    </Suspense>
  );
}
