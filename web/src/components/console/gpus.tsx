"use client";

// Rent a GPU of your own: pick one from what's available, see it come up, and give it back. While it's yours, your
// workspace's training, evals and serving run on it and nobody else's do; it's billed per minute from your credit.

import { useEffect, useRef, useState } from "react";
import { post } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote } from "@/components/ui";
import { PageHeader } from "./pages";

interface Offer {
  id: number; gpu: string; vram_gb: number; price_hourly_usd: number; cpu_ram_gb: number; disk_gb: number;
  location: string; reliability: number; download_mbps: number; bf16: boolean; available?: number; cpu_cores?: number;
}

/** What kind of card it is, from its name. */
const FAMILIES: { test: RegExp; text: string }[] = [
  { test: /H100|H200|B200/, text: "NVIDIA's top datacenter GPU. The fastest option for training and serving large models." },
  { test: /A100/, text: "NVIDIA Ampere datacenter GPU. Built for training large models, with lots of fast memory." },
  { test: /L40|L4\b/, text: "NVIDIA Ada datacenter GPU. Efficient and modern, good for both training and serving." },
  { test: /RTX 50/, text: "NVIDIA's newest consumer generation (Blackwell, 2025). Fast bf16 training and serving." },
  { test: /RTX 40/, text: "NVIDIA Ada Lovelace consumer card (2022). Modern and efficient, fast bf16 training." },
  { test: /RTX 30/, text: "NVIDIA Ampere consumer card (2020). Trains in bf16 and runs serving with vLLM. Great value." },
  { test: /A6000|A5000|A4000|A4500|RTX A/, text: "NVIDIA Ampere workstation card. bf16 training, reliable, often with more memory than gaming cards." },
  { test: /RTX 6000 ADA|RTX 4000 ADA|RTX 5000 ADA/, text: "NVIDIA Ada workstation card. Modern, bf16, plenty of memory." },
  { test: /T4/, text: "NVIDIA Turing datacenter card, low power. Fine for serving and small training jobs; no bf16." },
  { test: /V100/, text: "NVIDIA Volta datacenter card (2017). Strong in fp16, but no bf16, so training is slower than newer cards." },
  { test: /Q RTX|QUADRO RTX|RTX 20|2070|2080|2060|TITAN RTX/, text: "NVIDIA Turing card (2018). No bf16: trains in fp16 or fp32, slower. Fine for small models on a budget." },
  { test: /GTX|P40|P100|P4000|P5000|P6000|TITAN X|TITAN XP/, text: "NVIDIA Pascal card (2016). An older generation without tensor cores: the cheapest way to try things, but slow to train." },
];
function describe(name: string): string {
  const n = name.toUpperCase();
  return FAMILIES.find((f) => f.test.test(n))?.text ?? "An NVIDIA GPU.";
}

/** Roughly the biggest model it trains (LoRA) and serves, by memory. */
function fits(vram: number): { train: string; serve: string } {
  if (vram < 10) return { train: "about 0.6B parameters", serve: "about 1.5B parameters" };
  if (vram < 16) return { train: "about 1.5B parameters", serve: "about 3B parameters" };
  if (vram < 32) return { train: "about 4B parameters", serve: "about 8B parameters" };
  if (vram < 48) return { train: "about 8B parameters", serve: "about 14B parameters" };
  return { train: "about 14B parameters or more", serve: "about 32B parameters" };
}

const GROUPS = [
  { title: "Small models", body: "up to about 1.5B parameters · under 16 GB", min: 0, max: 16 },
  { title: "Medium models", body: "3B to 4B parameters · 16 to 32 GB", min: 16, max: 33 },
  { title: "Large models", body: "7B to 8B parameters and up · 40 GB and more", min: 33, max: 1e9 },
];
interface Offers { enabled: boolean; why?: string; offers: Offer[]; prepay_hours?: number; start_timeout_min?: number; disk_gb?: number }
interface Rental {
  id: string; gpu: string; vram_gb: number; location: string; price_hourly_usd: number; status: string;
  message: string | null; target: string; busy: boolean; created_at: string; ready_at: string | null;
  ended_at: string | null; hours: number; cost_usd: number;
}
interface Rentals { enabled: boolean; current: Rental | null; past: Rental[] }
interface Credits { enabled: boolean; exempt: boolean; balance_usd: number }

const usd = (x: number) => (x < 1 ? `$${x.toFixed(3)}` : `$${x.toFixed(2)}`);

export function GpusPage() {
  const { data: rentals, error: rErr, reload } = useApi<Rentals>("/v1/gpus/rentals", 5000);
  const { data: credits } = useApi<Credits>("/v1/credits", 30000);
  const current = rentals?.current ?? null;
  const { data: offers, error: oErr, reload: reloadOffers } = useApi<Offers>(rentals ? "/v1/gpus/offers" : null, 30000);
  const [pick, setPick] = useState<Offer | null>(null);
  const [info, setInfo] = useState<Offer | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirmStop, setConfirmStop] = useState(false);
  const confirmRef = useRef<HTMLDivElement>(null);
  useEffect(() => { if (pick) confirmRef.current?.scrollIntoView({ behavior: "smooth", block: "center" }); }, [pick]);

  async function rent(o: Offer) {
    setBusy(true); setErr(null);
    try { await post("/v1/gpus/rent", { offer_id: o.id, gpu: o.gpu, vram_gb: o.vram_gb, price_hourly_usd: o.price_hourly_usd, replace: !!switching }); setPick(null); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); setPick(null); reloadOffers(); }
    finally { setBusy(false); }
  }
  async function stop(r: Rental) {
    setBusy(true); setErr(null);
    try { await post(`/v1/gpus/rentals/${r.id}/stop`); setConfirmStop(false); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  const pays = credits?.enabled && !credits.exempt;
  // with a GPU already yours (not on its way out), renting another switches to it
  const switching = current && current.status !== "stopping" ? current : null;
  const prepay = offers?.prepay_hours ?? 1;
  return (
    <>
      <PageHeader title="Your own GPU"
        sub="Rent a GPU just for your workspace. While it's yours, your training, evals and serving run on it, with no waiting behind anyone else. Billed per minute from your credit; give it back when you're done." />
      <div className="space-y-6">
        <ErrorNote error={err ?? rErr} />
        {current && <CurrentGpu r={current} busy={busy} confirm={confirmStop} setConfirm={setConfirmStop} stop={stop} />}

        {rentals && (
          <Card title={current ? "Other GPUs" : "Available GPUs"} actions={<span className="text-xs text-zinc-500">prices include everything</span>}>
            <ErrorNote error={oErr} />
            <p className="mb-4 text-sm text-zinc-500">
              Every GPU free right now, cheapest first. GPUs marked <b>bf16</b> (RTX 30 series and newer) train faster
              and can run serving with vLLM.
            </p>
            {!offers ? <Empty>Looking for GPUs…</Empty> : offers.offers.length === 0 ? (
              <Empty title="No GPUs free right now">Check back in a little while. Your runs and serving keep using the shared GPU meanwhile.</Empty>
            ) : (
              <div className="space-y-6">
                {GROUPS.map((g) => {
                  const rows = offers.offers.filter((o) => o.vram_gb >= g.min && o.vram_gb < g.max);
                  if (!rows.length) return null;
                  return (
                    <div key={g.title}>
                      <div className="mb-1 flex flex-wrap items-baseline gap-x-3">
                        <h3 className="text-[15px] font-semibold">{g.title}</h3>
                        <span className="text-sm text-zinc-500">{g.body}</span>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                          <thead className="text-left text-xs uppercase text-zinc-500">
                            <tr><th className="py-2 pr-4">GPU</th><th className="pr-4">Memory</th><th className="pr-4">Per hour</th>
                              <th className="pr-4">Per day</th><th /></tr>
                          </thead>
                          <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                            {rows.map((o) => (
                              <tr key={o.id} onClick={() => setInfo(o)} title="More about this GPU"
                                className={`cursor-pointer hover:bg-zinc-50 dark:hover:bg-white/5 ${pick?.id === o.id ? "bg-ember-50 dark:bg-ember-500/10" : ""}`}>
                                <td className="py-2.5 pr-4 font-medium">{o.gpu}
                                  {o.bf16 && <span className="ml-2 rounded bg-green-100 px-1.5 py-0.5 text-[11px] font-medium text-green-800 dark:bg-green-500/15 dark:text-green-300">bf16</span>}</td>
                                <td className="pr-4">{o.vram_gb} GB</td>
                                <td className="pr-4 font-medium">{usd(o.price_hourly_usd)}</td>
                                <td className="pr-4 text-zinc-500">{usd(o.price_hourly_usd * 24)}</td>
                                <td className="py-2 text-right" onClick={(e) => e.stopPropagation()}><Button variant="ghost" onClick={() => setPick(o)}>{switching ? "Switch" : "Rent"}</Button></td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            {pick && (
              <div ref={confirmRef} className="mt-4 rounded-xl border border-ember-500/40 bg-ember-50 px-4 py-3 text-sm dark:bg-ember-500/10">
                <div className="font-semibold">{switching ? `Switch from your ${switching.gpu} to` : "Rent"} a {pick.gpu} ({pick.vram_gb} GB) for {usd(pick.price_hourly_usd)} an hour?</div>
                {switching && <p className="mt-1 text-zinc-700 dark:text-zinc-300">Your {switching.gpu} is given back once the new one is rented, and its charging stops then{switching.busy ? "; the job running on it now is stopped" : ""}. Your models and checkpoints are kept.</p>}
                <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-zinc-700 dark:text-zinc-300">
                  <li>It takes about 5 to 15 minutes to come up. You&apos;re charged only from when it&apos;s ready; if it doesn&apos;t come up within {offers?.start_timeout_min ?? 25} minutes it&apos;s given back for free.</li>
                  <li>Then it&apos;s charged per minute (about {usd(pick.price_hourly_usd * 24)} a day) until you stop it. It stops by itself if your credit runs out.</li>
                  {pays && <li>You need at least {usd(pick.price_hourly_usd * prepay)} of credit to start (you have ${credits!.balance_usd.toFixed(2)}).</li>}
                  <li>Your workspace&apos;s runs and serving move to it; the first job on it spends a few minutes installing the trainer.</li>
                </ul>
                <div className="mt-3 flex flex-wrap gap-3">
                  <Button disabled={busy} onClick={() => rent(pick)}>{busy ? "Renting…" : `${switching ? "Switch" : "Rent"} for ${usd(pick.price_hourly_usd)}/hour`}</Button>
                  <Button variant="ghost" onClick={() => setPick(null)}>Cancel</Button>
                  {pays && credits!.balance_usd < pick.price_hourly_usd * prepay && <ActionLink href="/credits" variant="ghost">Add credit</ActionLink>}
                </div>
              </div>
            )}
          </Card>
        )}

        {info && <GpuInfo o={info} close={() => setInfo(null)} rent={() => { setPick(info); setInfo(null); }} />}

        {rentals && rentals.past.length > 0 && (
          <Card title="Earlier GPUs">
            <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
              {rentals.past.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-3 py-2.5">
                  <span className="font-medium">{r.gpu}</span><Badge status={r.status === "ended" ? "succeeded" : r.status} />
                  <span className="text-zinc-500">{new Date(r.created_at).toLocaleString()}</span>
                  <span className="text-zinc-500">{r.hours.toFixed(2)} h · {usd(r.cost_usd)}</span>
                  {r.message && <span className="text-xs text-zinc-500">{r.message}</span>}
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </>
  );
}

function GpuInfo({ o, close, rent }: { o: Offer; close: () => void; rent: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [close]);
  const f = fits(o.vram_gb);
  const facts: [string, string][] = [
    ["GPU memory", `${o.vram_gb} GB`],
    ["Price", `${usd(o.price_hourly_usd)} an hour, about ${usd(o.price_hourly_usd * 24)} a day`],
    ["Trains (LoRA) up to", f.train],
    ["Serves up to", f.serve],
    ["Precision", o.bf16 ? "bf16: fast training, vLLM serving" : "fp16 / fp32: slower training, no vLLM"],
    ...(o.cpu_cores ? [["CPU", `${o.cpu_cores} cores`] as [string, string]] : []),
    ...(o.cpu_ram_gb ? [["System memory", `${o.cpu_ram_gb} GB`] as [string, string]] : []),
    ["Disk", "40 GB for your models and data"],
    ...(o.location ? [["Location", o.location] as [string, string]] : []),
    ["Uptime record", `${(o.reliability * 100).toFixed(1)}%`],
    ...(o.download_mbps ? [["Download speed", `${o.download_mbps} Mbps`] as [string, string]] : []),
  ];
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={close} role="dialog" aria-modal>
      <div className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-5 shadow-xl dark:border-[#34373f] dark:bg-[#1c1d22]"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-lg font-semibold">{o.gpu}
              {o.bf16 && <span className="rounded bg-green-100 px-1.5 py-0.5 text-[11px] font-medium text-green-800 dark:bg-green-500/15 dark:text-green-300">bf16</span>}</div>
            <p className="mt-1 text-sm text-zinc-500">{describe(o.gpu)}</p>
          </div>
          <button aria-label="Close" className="text-zinc-400 hover:text-zinc-700" onClick={close}>✕</button>
        </div>
        <dl className="mt-4 divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {facts.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-4 py-1.5">
              <dt className="text-zinc-500">{k}</dt><dd className="text-right font-medium">{v}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 text-xs text-zinc-500">Model sizes are rough guides for fine-tuning with LoRA and serving in 16-bit.</p>
        <div className="mt-4 flex gap-3">
          <Button onClick={rent}>Rent for {usd(o.price_hourly_usd)}/hour</Button>
          <Button variant="ghost" onClick={close}>Close</Button>
        </div>
      </div>
    </div>
  );
}

function CurrentGpu({ r, busy, confirm, setConfirm, stop }: {
  r: Rental; busy: boolean; confirm: boolean; setConfirm: (b: boolean) => void; stop: (r: Rental) => void;
}) {
  const tone = r.status === "ready"
    ? "border-green-200 bg-green-50 text-green-900 dark:border-green-500/30 dark:bg-green-500/10 dark:text-green-200"
    : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200";
  return (
    <Card title="Your GPU" actions={r.status !== "stopping" &&
      <Button variant="danger" disabled={busy} onClick={() => setConfirm(true)}>{r.status === "starting" ? "Cancel" : "Stop and give back"}</Button>}>
      <div className={`rounded-xl border px-4 py-3 text-sm ${tone}`}>
        <div className="flex flex-wrap items-center gap-2.5">
          <span className={`h-2.5 w-2.5 rounded-full ${r.status === "ready" ? "bg-green-500" : "bg-amber-500 animate-pulse"}`} />
          <span className="text-[15px] font-semibold">
            {r.status === "starting" && `Starting your ${r.gpu}`}
            {r.status === "ready" && `${r.gpu} (${r.vram_gb} GB) is yours`}
            {r.status === "stopping" && `Giving back your ${r.gpu}`}
          </span>
          <span className="ml-auto text-xs">{usd(r.price_hourly_usd)}/hour{r.location ? ` · ${r.location}` : ""}</span>
        </div>
        <p className="mt-1.5">
          {r.status === "starting" && <>This usually takes 5 to 15 minutes. You&apos;re not charged until it&apos;s ready. Your runs keep using the shared GPU meanwhile. {r.message && <span className="opacity-80">({r.message})</span>}</>}
          {r.status === "ready" && <>Your training, evals and serving run here. {r.busy ? "It's running a job right now. " : ""}
            Running for {r.hours.toFixed(2)} hours so far, {usd(r.cost_usd)}. Serving on it has no separate hourly charge.</>}
          {r.status === "stopping" && <>Your runs and serving go back to the shared GPU in a minute.</>}
        </p>
      </div>
      {confirm && (
        <div className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200">
          <span className="flex-1">
            {r.status === "starting" ? "Cancel this GPU? You haven't been charged." :
              <>Give this GPU back? Charging stops right away. {r.busy && <b>The job running on it now is stopped. </b>}
                Your checkpoints and models are kept; serving moves back to the shared GPU.</>}
          </span>
          <Button variant="danger" disabled={busy} onClick={() => stop(r)}>{r.status === "starting" ? "Cancel it" : "Give it back"}</Button>
          <Button variant="ghost" onClick={() => setConfirm(false)}>Keep it</Button>
        </div>
      )}
    </Card>
  );
}
