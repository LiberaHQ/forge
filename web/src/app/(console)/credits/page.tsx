import { Suspense } from "react";
import { CreditsPage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <CreditsPage />
    </Suspense>
  );
}
