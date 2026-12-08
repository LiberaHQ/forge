"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { DEFAULT_API_URL } from "@/lib/api";

interface PqcKeyInfo {
  algorithm: string;
  standard: string;
  key_id: string;
  public_key: string;
}

interface VerifyResult {
  valid: boolean;
  algorithm: string;
  standard: string;
  key_id: string;
  reason: string;
}

const FALLBACK_MANIFEST = {
  algorithm: "ML-DSA-65",
  standard: "FIPS-204",
  key_id: "connecting",
  payload: {
    kind: "demo",
    service: "ancore.si",
    base_model: "Qwen/Qwen3-0.6B",
    step: 125,
    artifact_prefix: "promoted/qwen3-0.6b/step-125",
  },
};

export function QuantumSection() {
  const [keyInfo, setKeyInfo] = useState<PqcKeyInfo | null>(null);
  const [keyLatency, setKeyLatency] = useState<number | null>(null);
  const [keyError, setKeyError] = useState<string | null>(null);
  const [loadingKey, setLoadingKey] = useState(false);

  const [manifestText, setManifestText] = useState(() => JSON.stringify(FALLBACK_MANIFEST, null, 2));
  const [verifyRes, setVerifyRes] = useState<VerifyResult | null>(null);
  const [verifyLatency, setVerifyLatency] = useState<number | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [verifyErr, setVerifyErr] = useState<string | null>(null);

  const fetchLiveKey = useCallback(async () => {
    setLoadingKey(true);
    setKeyError(null);
    setVerifyRes(null);
    const t0 = performance.now();
    try {
      const res = await fetch(`${DEFAULT_API_URL}/v1/pqc/sample`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as PqcKeyInfo & Record<string, unknown>;
      setKeyInfo({
        algorithm: data.algorithm,
        standard: data.standard,
        key_id: data.key_id,
        public_key: data.public_key,
      });
      setManifestText(JSON.stringify(data, null, 2));
      setKeyLatency(Math.round(performance.now() - t0));
    } catch (e) {
      setKeyError(e instanceof Error ? e.message : "Could not reach API");
    } finally {
      setLoadingKey(false);
    }
  }, []);

  useEffect(() => {
    void fetchLiveKey();
  }, [fetchLiveKey]);

  async function runLiveVerify() {
    setVerifying(true);
    setVerifyErr(null);
    const t0 = performance.now();
    try {
      const parsed = JSON.parse(manifestText);
      const res = await fetch(`${DEFAULT_API_URL}/v1/pqc/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(parsed),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as VerifyResult;
      setVerifyRes(data);
      setVerifyLatency(Math.round(performance.now() - t0));
    } catch (e) {
      setVerifyErr(e instanceof Error ? e.message : "Invalid JSON or network error");
      setVerifyRes(null);
    } finally {
      setVerifying(false);
    }
  }

  function simulateTamper() {
    try {
      const parsed = JSON.parse(manifestText);
      if (parsed && typeof parsed.payload === "object" && parsed.payload !== null) {
        parsed.payload.step = Number(parsed.payload.step || 125) + 1;
        setManifestText(JSON.stringify(parsed, null, 2));
        setVerifyRes(null);
      }
    } catch {
      // ignore if user edited invalid JSON
    }
  }

  return (
    <section id="quantum" className="border-y border-[#e7e4dc] bg-[#f4f2ec]/70 px-6 py-24">
      <div className="mx-auto grid max-w-6xl items-center gap-12 lg:grid-cols-[0.95fr_1.05fr]">
        <div>
          <span className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.2em] text-[#7a756a]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#d9541e]" />
            Post-Quantum Security
          </span>
          <h2 className="mt-4 font-serif text-[36px] leading-[1.08] tracking-tight md:text-[48px]">
            Quantum-resistant secrets and signed weights.
          </h2>
          <p className="mt-5 text-[16px] leading-relaxed text-[#5b5850]">
            Every project secret is sealed with <strong>AES-256-GCM</strong> (256-bit key derived via HKDF-SHA256), and
            every checkpoint, bundle version, and Hugging Face export carries a verifiable{" "}
            <strong>ML-DSA-65 (NIST FIPS 204)</strong> post-quantum signature.
          </p>

          <div className="mt-7 space-y-3 text-[14px]">
            {[
              ["AES-256-GCM at rest", "128-bit post-quantum symmetric strength for API & HF tokens."],
              ["ML-DSA-65 (FIPS 204)", "Lattice-based signatures on checkpoints & ancore-attestation.json."],
              ["Zero-lock verification", "Anyone can verify exported model provenance via /v1/pqc/verify."],
            ].map(([title, desc]) => (
              <div key={title} className="flex items-start gap-3">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#d9541e]" />
                <div>
                  <span className="font-medium text-[#1c1b18]">{title}</span>{" "}
                  <span className="text-[#6a665d]">— {desc}</span>
                </div>
              </div>
            ))}
          </div>

          <div className="mt-8 flex flex-wrap gap-3">
            <Link
              href="/docs/checkpoints#post-quantum-attestation"
              className="rounded-full bg-[#1c1b18] px-5 py-2.5 text-[14px] font-medium text-[#faf9f5] transition hover:bg-[#33312b]"
            >
              Read PQC docs
            </Link>
            <button
              type="button"
              onClick={() => void fetchLiveKey()}
              className="rounded-full border border-[#d6d2c7] bg-white px-5 py-2.5 text-[14px] font-medium text-[#1c1b18] transition hover:border-[#1c1b18]"
            >
              {loadingKey ? "Refreshing…" : "Refresh live key"}
            </button>
          </div>
        </div>

        <div className="overflow-hidden rounded-2xl border border-[#e7e4dc] bg-[#161513] p-6 text-[#f3f1ea] shadow-[0_30px_70px_-35px_rgba(28,27,24,0.45)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-4">
            <div className="flex items-center gap-2.5">
              <span
                className={`h-2 w-2 rounded-full ${keyInfo ? "animate-pulse bg-[#28c941]" : keyError ? "bg-[#ff6159]" : "bg-[#ffbd2e]"}`}
              />
              <span className="font-mono text-[12px] uppercase tracking-wider text-[#d8d3c7]">
                Live PQC Node · {keyInfo ? `${keyInfo.algorithm} (${keyInfo.standard})` : "Connecting…"}
              </span>
            </div>
            {keyLatency !== null && (
              <span className="rounded-full bg-white/10 px-2.5 py-0.5 font-mono text-[11px] text-[#b8b2a4]">
                {keyLatency} ms
              </span>
            )}
          </div>

          <div className="mt-4 rounded-xl border border-white/10 bg-white/[0.04] p-3.5 font-mono text-[12px]">
            {keyInfo ? (
              <div className="space-y-1">
                <div className="flex justify-between gap-3">
                  <span className="text-[#8f897c]">key_id</span>
                  <span className="text-[#f3f1ea]">{keyInfo.key_id}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span className="text-[#8f897c]">public_key</span>
                  <span className="truncate text-[#b8b2a4]">{keyInfo.public_key.slice(0, 36)}…</span>
                </div>
              </div>
            ) : (
              <div className="text-[#8f897c]">{keyError ? `API unavailable (${keyError})` : "Fetching live ML-DSA-65 public key…"}</div>
            )}
          </div>

          <div className="mt-4">
            <div className="mb-2 flex items-center justify-between">
              <span className="font-mono text-[11px] uppercase tracking-wider text-[#8f897c]">
                Live Attestation Verifier (paste ancore-attestation.json)
              </span>
              <button
                type="button"
                onClick={simulateTamper}
                className="font-mono text-[11px] text-[#d9541e] hover:underline"
              >
                Simulate tamper
              </button>
            </div>
            <textarea
              value={manifestText}
              onChange={(e) => {
                setManifestText(e.target.value);
                setVerifyRes(null);
              }}
              rows={7}
              spellCheck={false}
              className="w-full rounded-xl border border-white/10 bg-[#1f1e1b] p-3 font-mono text-[11.5px] leading-5 text-[#d8d3c7] focus:border-[#d9541e] focus:outline-none"
            />
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <button
              type="button"
              onClick={() => void runLiveVerify()}
              disabled={verifying}
              className="rounded-full bg-[#d9541e] px-4 py-2 text-[13px] font-medium text-white transition hover:bg-[#c24715] disabled:opacity-60"
            >
              {verifying ? "Verifying…" : "Verify with /v1/pqc/verify"}
            </button>

            {verifyRes && (
              <div
                className={`rounded-lg px-3 py-1.5 font-mono text-[12px] ${
                  verifyRes.valid ? "bg-[#28c941]/15 text-[#6ee787]" : "bg-[#ff6159]/15 text-[#ff8e88]"
                }`}
              >
                {verifyRes.valid ? "VALID" : "REJECTED"} · {verifyRes.reason}
                {verifyLatency !== null ? ` (${verifyLatency} ms)` : ""}
              </div>
            )}
            {verifyErr && <div className="font-mono text-[12px] text-[#ff8e88]">{verifyErr}</div>}
          </div>
        </div>
      </div>
    </section>
  );
}
