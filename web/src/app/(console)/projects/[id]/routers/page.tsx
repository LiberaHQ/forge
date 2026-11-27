import { Suspense } from "react";
import { RoutersPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <RoutersPage />
    </Suspense>
  );
}
