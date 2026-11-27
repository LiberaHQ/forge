import { Suspense } from "react";
import { BillingPage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <BillingPage />
    </Suspense>
  );
}
