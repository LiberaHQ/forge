import { Suspense } from "react";
import { ModelsPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <ModelsPage />
    </Suspense>
  );
}
