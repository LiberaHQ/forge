"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Card, ErrorNote, inputCls } from "@/components/ui";
import { api, DEFAULT_API_URL, saveCreds, type Me } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [key, setKey] = useState("");
  const [url, setUrl] = useState(DEFAULT_API_URL);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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
    <div className="mx-auto max-w-md pt-12">
      <Card title="Log in">
        <form onSubmit={submit} className="space-y-4">
          <label className="block space-y-1">
            <span className="text-sm font-medium">API key</span>
            <input type="password" className={inputCls} value={key} onChange={(e) => setKey(e.target.value)}
              placeholder="forge_..." autoFocus required />
            <span className="block text-xs text-zinc-500">
              The <code>FORGE_API_KEY</code> in your .env. It stays in this browser only.
            </span>
          </label>
          <label className="block space-y-1">
            <span className="text-sm font-medium">API URL</span>
            <input className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} required />
          </label>
          <ErrorNote error={error} />
          <Button type="submit" disabled={busy}>{busy ? "Checking…" : "Log in"}</Button>
        </form>
      </Card>
    </div>
  );
}
