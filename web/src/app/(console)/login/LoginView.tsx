"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Button, ErrorNote, inputCls } from "@/components/ui";
import { api, DEFAULT_API_URL, saveCreds, type Me } from "@/lib/api";

export default function LoginView() {
  const router = useRouter();
  const params = useSearchParams();
  const [google, setGoogle] = useState<boolean | null>(null);
  const [sso, setSso] = useState<string | null>(null);
  const [showUrl, setShowUrl] = useState(false);
  const [mode, setMode] = useState<"key" | "request">(params.get("request") ? "request" : "key");
  const [requests, setRequests] = useState(true);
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
      .then((c) => {
        setGoogle(Boolean(c.google)); setSso(c.sso ? String(c.sso_name || "SSO") : null);
        setRequests(c.access_requests !== false);
      })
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
        <Link href="/" aria-label="forge home">
          <svg width="40" height="31" viewBox="0 0 26 20" aria-hidden className="text-ember-500">
            <path d="M2 4h17l5 4h-6v3.5c0 2.5-2 4.5-4.5 4.5H11l2 3H6l2-3H6.5C4 16 2 14 2 11.5z" fill="currentColor" />
          </svg>
        </Link>
        <h1 className="font-serif text-[34px] leading-none">Sign in to forge</h1>
        <p className="text-sm text-zinc-500">An API key is required to sign in.</p>
      </div>
      {mode === "request" ? <RequestKey onDone={(k) => { setKey(k); setMode("key"); }} onBack={() => setMode("key")} /> : (
        <div className="space-y-4 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
          <ErrorNote error={error} />
          <form onSubmit={submit} className="space-y-3">
            <label className="block space-y-1">
              <span className="text-sm font-medium">API key</span>
              <input type="password" className={inputCls} value={key} onChange={(e) => setKey(e.target.value)}
                placeholder="forge_..." autoFocus required />
            </label>
            {showUrl ? (
              <label className="block space-y-1">
                <span className="text-sm font-medium">API URL</span>
                <input className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} required />
              </label>
            ) : (
              <button type="button" className="text-xs text-zinc-400 hover:text-zinc-700" onClick={() => setShowUrl(true)}>Different server?</button>
            )}
            <button type="submit" disabled={busy || !key.trim()}
              className="w-full rounded-xl bg-zinc-900 px-4 py-2.5 text-[15px] font-medium text-white hover:bg-zinc-700 disabled:opacity-50">
              {busy ? "Checking…" : "Sign in"}
            </button>
          </form>
          {requests && (
            <p className="border-t border-zinc-100 pt-4 text-center text-sm text-zinc-500">
              No key yet?{" "}
              <button className="font-medium text-ember-600 hover:underline" onClick={() => setMode("request")}>Request an API key</button>
            </p>
          )}
          {(google || sso) && (
            <div className="space-y-2 border-t border-zinc-100 pt-4">
              {google && (
                <button onClick={signInWithGoogle}
                  className="flex w-full items-center justify-center gap-3 rounded-xl border border-zinc-300 bg-white px-4 py-2 text-sm font-medium hover:bg-zinc-50">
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
                  className="flex w-full items-center justify-center rounded-xl border border-zinc-300 bg-white px-4 py-2 text-sm font-medium hover:bg-zinc-50">
                  Continue with {sso}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const PENDING = "forge.keyRequest";

function RequestKey({ onDone, onBack }: { onDone: (key: string) => void; onBack: () => void }) {
  const [saved, setSaved] = useState<{ id: string; claim_code: string; email: string } | null>(() => {
    try { return JSON.parse(localStorage.getItem(PENDING) ?? "null"); } catch { return null; }
  });
  const [form, setForm] = useState({ email: "", name: "", reason: "" });
  const [status, setStatus] = useState<{ status: string; note: string; claimed: boolean } | null>(null);
  const [key, setKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function call<T>(path: string, body: unknown): Promise<T> {
    const r = await fetch(`${DEFAULT_API_URL}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `request failed (${r.status})`);
    return data as T;
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const r = await call<{ id: string; claim_code: string }>("/v1/access-requests", form);
      const s = { id: r.id, claim_code: r.claim_code, email: form.email };
      localStorage.setItem(PENDING, JSON.stringify(s)); setSaved(s); setStatus({ status: "pending", note: "", claimed: false });
    } catch (x) { setError(x instanceof Error ? x.message : String(x)); } finally { setBusy(false); }
  }
  async function check() {
    if (!saved) return;
    setBusy(true); setError(null);
    try { setStatus(await call(`/v1/access-requests/${saved.id}/status`, { claim_code: saved.claim_code })); }
    catch (x) { setError(x instanceof Error ? x.message : String(x)); } finally { setBusy(false); }
  }
  async function collect() {
    if (!saved) return;
    setBusy(true); setError(null);
    try {
      const r = await call<{ key: string }>(`/v1/access-requests/${saved.id}/claim`, { claim_code: saved.claim_code });
      setKey(r.key); localStorage.removeItem(PENDING);
    } catch (x) { setError(x instanceof Error ? x.message : String(x)); } finally { setBusy(false); }
  }
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one status check when the page opens
    if (saved && !status) check();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-4 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
      <ErrorNote error={error} />
      {key ? (
        <>
          <p className="text-sm font-medium">Your API key. Copy it now, it won&apos;t be shown again:</p>
          <code className="block break-all rounded-lg bg-zinc-100 p-3 text-sm">{key}</code>
          <Button onClick={() => onDone(key)}>Sign in with this key</Button>
        </>
      ) : saved ? (
        <>
          <p className="text-sm">Request for <b>{saved.email}</b>:{" "}
            <b className={status?.status === "approved" ? "text-green-700" : status?.status === "rejected" ? "text-red-700" : "text-amber-700"}>{status?.status ?? "…"}</b>
          </p>
          {status?.note && <p className="rounded-lg bg-zinc-50 p-2 text-sm text-zinc-600">{status.note}</p>}
          {status?.status === "pending" && <p className="text-sm text-zinc-500">An admin will review it. Come back to this page (same browser) to collect your key, or keep this claim code: <code className="break-all text-xs">{saved.claim_code}</code></p>}
          <div className="flex gap-2">
            {status?.status === "approved" && !status.claimed ? <Button onClick={collect} disabled={busy}>Get my API key</Button>
              : <Button variant="ghost" onClick={check} disabled={busy}>Check status</Button>}
            <Button variant="ghost" onClick={() => { localStorage.removeItem(PENDING); setSaved(null); setStatus(null); }}>New request</Button>
          </div>
        </>
      ) : (
        <form onSubmit={submit} className="space-y-3">
          <p className="text-sm text-zinc-600">Ask for your own API key. An admin approves it, then you collect it here.</p>
          <input required type="email" placeholder="you@company.com" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className={inputCls} />
          <input placeholder="Your name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
          <textarea placeholder="What will you use forge for? (optional)" rows={3} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} className={inputCls} />
          <button type="submit" disabled={busy} className="w-full rounded-xl bg-zinc-900 px-4 py-2.5 text-[15px] font-medium text-white hover:bg-zinc-700 disabled:opacity-50">
            {busy ? "Sending…" : "Request an API key"}
          </button>
        </form>
      )}
      <button className="w-full text-center text-sm text-zinc-500 hover:text-zinc-900" onClick={onBack}>← Back to sign in</button>
    </div>
  );
}
