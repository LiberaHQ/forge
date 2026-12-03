"use client";

// Rent a GPU of your own: pick one from what's available, see it come up, and give it back. While it's yours, your
// workspace's training, evals and serving run on it and nobody else's do; it's billed per minute from your credit.

import { useState } from "react";
import { post } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote, inputCls } from "@/components/ui";
import { PageHeader } from "./pages";

interface Offer {
  id: number; gpu: string; vram_gb: number; price_hourly_usd: number; cpu_ram_gb: number; disk_gb: number;
  location: string; reliability: number; download_mbps: number; bf16: boolean;
}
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
  const [vram, setVram] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [gpu, setGpu] = useState("");
  const q = new URLSearchParams();
  if (vram) q.set("min_vram_gb", vram);
  if (maxPrice) q.set("max_price", maxPrice);
  if (gpu) q.set("gpu", gpu);
  const current = rentals?.current ?? null;
  const { data: offers, error: oErr } = useApi<Offers>(current ? null : `/v1/gpus/offers?${q}`, 60000);
  const [pick, setPick] = useState<Offer | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirmStop, setConfirmStop] = useState(false);

  async function rent(o: Offer) {
    setBusy(true); setErr(null);
    try { await post("/v1/gpus/rent", { offer_id: o.id }); setPick(null); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  async function stop(r: Rental) {
    setBusy(true); setErr(null);
    try { await post(`/v1/gpus/rentals/${r.id}/stop`); setConfirmStop(false); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  const pays = credits?.enabled && !credits.exempt;
  const prepay = offers?.prepay_hours ?? 1;
  return (
    <>
      <PageHeader title="Your own GPU"
        sub="Rent a GPU just for your workspace. While it's yours, your training, evals and serving run on it, with no waiting behind anyone else. Billed per minute from your credit; give it back when you're done." />
      <div className="space-y-6">
        <ErrorNote error={err ?? rErr} />
        {current && <CurrentGpu r={current} busy={busy} confirm={confirmStop} setConfirm={setConfirmStop} stop={stop} />}

        {!current && rentals && !rentals.enabled && (
          <Card><Empty title="Renting GPUs isn't available yet">
            The platform admin hasn&apos;t switched it on. Your runs and serving use the shared GPU pool in the meantime.
          </Empty></Card>
        )}

        {!current && rentals?.enabled && (
          <Card title="Available GPUs" actions={<span className="text-xs text-zinc-500">cheapest first · prices include everything</span>}>
            <div className="mb-4 grid gap-3 sm:grid-cols-3">
              <label className="space-y-1"><span className="text-xs text-zinc-500">At least this much GPU memory (GB)</span>
                <select className={inputCls} value={vram} onChange={(e) => setVram(e.target.value)}>
                  <option value="">any (8 GB+)</option>
                  {[12, 16, 24, 40, 48, 80].map((v) => <option key={v} value={v}>{v} GB+</option>)}
                </select></label>
              <label className="space-y-1"><span className="text-xs text-zinc-500">At most per hour (USD)</span>
                <select className={inputCls} value={maxPrice} onChange={(e) => setMaxPrice(e.target.value)}>
                  <option value="">any</option>
                  {[0.2, 0.4, 0.6, 1, 1.5, 2].map((v) => <option key={v} value={v}>${v.toFixed(2)}</option>)}
                </select></label>
              <label className="space-y-1"><span className="text-xs text-zinc-500">GPU model (exact, optional)</span>
                <input className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)} placeholder="e.g. RTX 4090" /></label>
            </div>
            <ErrorNote error={oErr} />
            <p className="mb-3 text-sm text-zinc-500">
              How much memory do you need? Training and serving a model up to about 1.5B parameters fits in 12 GB; 3B to 4B
              wants 24 GB; 7B to 8B wants 40 GB or more. GPUs marked <b>bf16</b> (RTX 30 series and newer) train faster and
              can run serving with vLLM.
            </p>
            {!offers ? <Empty>Looking for GPUs…</Empty> : offers.offers.length === 0 ? (
              <Empty title="Nothing matches right now">Try less memory or a higher price. What&apos;s on offer changes every few minutes.</Empty>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs uppercase text-zinc-500">
                    <tr><th className="py-2 pr-4">GPU</th><th className="pr-4">Memory</th><th className="pr-4">Per hour</th>
                      <th className="pr-4">Where</th><th className="pr-4">Reliability</th><th className="pr-4">Download</th><th /></tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                    {offers.offers.map((o) => (
                      <tr key={o.id} className={pick?.id === o.id ? "bg-ember-50 dark:bg-ember-500/10" : ""}>
                        <td className="py-2.5 pr-4 font-medium">{o.gpu}
                          {o.bf16 && <span className="ml-2 rounded bg-green-100 px-1.5 py-0.5 text-[11px] font-medium text-green-800 dark:bg-green-500/15 dark:text-green-300">bf16</span>}</td>
                        <td className="pr-4">{o.vram_gb} GB</td>
                        <td className="pr-4 font-medium">{usd(o.price_hourly_usd)}</td>
                        <td className="pr-4">{o.location || "—"}</td>
                        <td className="pr-4">{(o.reliability * 100).toFixed(1)}%</td>
                        <td className="pr-4">{o.download_mbps ? `${o.download_mbps} Mbps` : "—"}</td>
                        <td className="py-2 text-right"><Button variant="ghost" onClick={() => setPick(o)}>Rent</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {pick && (
              <div className="mt-4 rounded-xl border border-ember-500/40 bg-ember-50 px-4 py-3 text-sm dark:bg-ember-500/10">
                <div className="font-semibold">Rent a {pick.gpu} ({pick.vram_gb} GB) for {usd(pick.price_hourly_usd)} an hour?</div>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-zinc-700 dark:text-zinc-300">
                  <li>It takes about 5 to 15 minutes to come up. You&apos;re charged only from when it&apos;s ready; if it doesn&apos;t come up within {offers?.start_timeout_min ?? 25} minutes it&apos;s given back for free.</li>
                  <li>Then it&apos;s charged per minute (about {usd(pick.price_hourly_usd * 24)} a day) until you stop it. It stops by itself if your credit runs out.</li>
                  {pays && <li>You need at least {usd(pick.price_hourly_usd * prepay)} of credit to start (you have ${credits!.balance_usd.toFixed(2)}).</li>}
                  <li>Your workspace&apos;s runs and serving move to it; the first job on it spends a few minutes installing the trainer.</li>
                </ul>
                <div className="mt-3 flex flex-wrap gap-3">
                  <Button disabled={busy} onClick={() => rent(pick)}>{busy ? "Renting…" : `Rent for ${usd(pick.price_hourly_usd)}/hour`}</Button>
                  <Button variant="ghost" onClick={() => setPick(null)}>Cancel</Button>
                  {pays && credits!.balance_usd < pick.price_hourly_usd * prepay && <ActionLink href="/credits" variant="ghost">Add credit</ActionLink>}
                </div>
              </div>
            )}
          </Card>
        )}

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
