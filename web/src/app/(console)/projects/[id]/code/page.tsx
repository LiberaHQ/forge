import { Suspense } from "react";
import { CodePage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <CodePage />
    </Suspense>
  );
}
