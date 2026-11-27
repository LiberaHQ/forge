import { Suspense } from "react";
import { EvalsPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <EvalsPage />
    </Suspense>
  );
}
