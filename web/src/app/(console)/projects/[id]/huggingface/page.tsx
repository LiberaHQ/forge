import { Suspense } from "react";
import { HuggingFacePage } from "@/components/console/hf";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <HuggingFacePage />
    </Suspense>
  );
}
