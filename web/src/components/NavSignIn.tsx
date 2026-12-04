"use client";

import Link from "next/link";
import { useLocal } from "@/lib/project";

/** The homepage's "Sign in" link, only for visitors who aren't signed in (signed in = a key saved in this browser). */
export function NavSignIn({ className }: { className?: string }) {
  const key = useLocal("ancore.apiKey");
  if (key) return null;
  return <Link href="/login" className={className}>Sign in</Link>;
}
