import { Suspense } from "react";
import { GpusPage } from "@/components/console/gpus";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <GpusPage />
    </Suspense>
  );
}
