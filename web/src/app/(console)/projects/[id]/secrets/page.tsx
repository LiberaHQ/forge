import { Suspense } from "react";
import { SecretsPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SecretsPage />
    </Suspense>
  );
}
