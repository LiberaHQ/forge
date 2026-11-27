import { Suspense } from "react";
import { OrgPage } from "@/components/console/more";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <OrgPage />
    </Suspense>
  );
}
