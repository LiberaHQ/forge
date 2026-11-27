import { Suspense } from "react";
import { ConversationsPage } from "@/components/console/pages";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <ConversationsPage />
    </Suspense>
  );
}
