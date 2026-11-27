import { Suspense } from "react";
import { ProjectHome } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <ProjectHome />
    </Suspense>
  );
}
