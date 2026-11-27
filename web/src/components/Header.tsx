"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, clearCreds, getCreds, type Me } from "@/lib/api";

export default function Header() {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    if (pathname === "/login" || !getCreds().key) return;
    api<Me>("/v1/me").then(setMe).catch(() => setMe(null));
  }, [pathname]);

  return (
    <header className="border-b border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-3">
        <div className="flex items-center gap-6">
          <Link href="/" className="font-mono text-lg font-bold tracking-tight">forge</Link>
          {me && pathname !== "/login" && (
            <nav className="flex gap-4 text-sm text-zinc-500">
              <Link href="/projects" className={pathname === "/projects" ? "text-zinc-900 dark:text-zinc-100" : "hover:text-zinc-900 dark:hover:text-zinc-100"}>Projects</Link>
              <Link href="/playground" className={pathname === "/playground" ? "text-zinc-900 dark:text-zinc-100" : "hover:text-zinc-900 dark:hover:text-zinc-100"}>Playground</Link>
            </nav>
          )}
        </div>
        {me && pathname !== "/login" && (
          <div className="flex items-center gap-4 text-sm text-zinc-500">
            <span>{me.email} · {me.org_name}</span>
            <button className="hover:text-zinc-900 dark:hover:text-zinc-100"
              onClick={() => { clearCreds(); router.push("/login"); }}>
              Log out
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
