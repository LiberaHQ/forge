import { Suspense } from "react";
import { DatasetsPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <DatasetsPage />
    </Suspense>
  );
}
