import { Suspense } from "react";
import { TrainingPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <TrainingPage />
    </Suspense>
  );
}
