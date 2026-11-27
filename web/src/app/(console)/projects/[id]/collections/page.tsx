import { Suspense } from "react";
import { CollectionsPage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <CollectionsPage />
    </Suspense>
  );
}
