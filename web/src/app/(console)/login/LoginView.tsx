"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, ErrorNote, inputCls } from "@/components/ui";
import { api, DEFAULT_API_URL, saveCreds, type Me } from "@/lib/api";

export default function LoginView() {
  const router = useRouter();
  const params = useSearchParams();
  const [google, setGoogle] = useState<boolean | null>(null);
  const [sso, setSso] = useState<string | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [key, setKey] = useState("");
  const [url, setUrl] = useState(DEFAULT_API_URL);
  const [error, setError] = useState<string | null>(params.get("error"));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    // Back from Google: the session key arrives in the fragment (never sent to any server).
    const frag = new URLSearchParams(window.location.hash.slice(1));
    const k = frag.get("key");
    if (k) {
      history.replaceState(null, "", window.location.pathname);
      saveCreds(k, DEFAULT_API_URL);
      const next = frag.get("next") ?? "/projects";
      router.replace(next.startsWith("/") && !next.startsWith("//") ? next : "/projects");
      return;
    }
    fetch(`${DEFAULT_API_URL}/v1/auth/config`).then((r) => r.json())
      .then((c) => { setGoogle(Boolean(c.google)); setSso(c.sso ? String(c.sso_name || "SSO") : null); })
      .catch(() => setGoogle(false));
  }, [router]);

  function signInWithGoogle() {
    // The API (another origin) starts the Google redirect, so this is a full page navigation.
    window.location.assign(new URL(`/v1/auth/google/start?next=${encodeURIComponent("/projects")}`, DEFAULT_API_URL));
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<Me>("/v1/me", {}, { key: key.trim(), url });
      saveCreds(key.trim(), url);
      router.push("/projects");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="w-full max-w-sm pt-8">
      <div className="mb-8 flex flex-col items-center gap-3 text-center">
        <svg width="40" height="31" viewBox="0 0 26 20" aria-hidden className="text-ember-500">
          <path d="M2 4h17l5 4h-6v3.5c0 2.5-2 4.5-4.5 4.5H11l2 3H6l2-3H6.5C4 16 2 14 2 11.5z" fill="currentColor" />
        </svg>
        <h1 className="font-serif text-[34px] leading-none">Sign in to forge</h1>
        <p className="text-sm text-zinc-500">Train, evaluate and serve your own models.</p>
      </div>
      <div className="space-y-4 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
        <ErrorNote error={error} />
        {google !== false && (
          <button onClick={signInWithGoogle} disabled={google === null}
            className="flex w-full items-center justify-center gap-3 rounded-xl border border-zinc-300 bg-white px-4 py-2.5 text-[15px] font-medium hover:bg-zinc-50 disabled:opacity-50">
            <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
              <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
              <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
              <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
              <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
            </svg>
            Continue with Google
          </button>
        )}
        {sso && (
          <button onClick={() => window.location.assign(new URL(`/v1/auth/oidc/start?next=${encodeURIComponent("/projects")}`, DEFAULT_API_URL))}
            className="flex w-full items-center justify-center gap-3 rounded-xl border border-zinc-300 bg-white px-4 py-2.5 text-[15px] font-medium hover:bg-zinc-50">
            Continue with {sso}
          </button>
        )}
        {google === false && !sso && !showKey && <p className="text-sm text-zinc-500">Google sign-in isn&apos;t set up on this server.</p>}
        {!showKey ? (
          <button className="w-full text-center text-sm text-zinc-500 hover:text-zinc-900" onClick={() => setShowKey(true)}>
            Use an API key instead
          </button>
        ) : (
          <form onSubmit={submit} className="space-y-3 border-t border-zinc-100 pt-4">
            <label className="block space-y-1">
              <span className="text-sm font-medium">API key</span>
              <input type="password" className={inputCls} value={key} onChange={(e) => setKey(e.target.value)}
                placeholder="forge_..." autoFocus required />
            </label>
            <label className="block space-y-1">
              <span className="text-sm font-medium">API URL</span>
              <input className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} required />
            </label>
            <Button type="submit" disabled={busy}>{busy ? "Checking…" : "Log in with key"}</Button>
          </form>
        )}
      </div>
      <p className="mt-6 text-center text-xs text-zinc-400">Only invited Google accounts can sign in.</p>
    </div>
  );
}
