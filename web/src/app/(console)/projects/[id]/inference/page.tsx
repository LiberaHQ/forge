import { Suspense } from "react";
import { InferencePage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <InferencePage />
    </Suspense>
  );
}
