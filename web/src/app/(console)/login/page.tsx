import { Suspense } from "react";
import LoginView from "./LoginView";

// The view reads the URL (the error query and the session key in the fragment), so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={null}>
      <LoginView />
    </Suspense>
  );
}
