// The system diagram: you → Ancore → GPU pool, with the chains credit comes from. Used on the homepage and in the docs.
import type { ReactNode } from "react";

const EMBER = "#d9541e";

export const CHAINS: [string, string, string, string][] = [
  ["Robinhood Chain", "USDG", "#CCFF00", "default"],
  ["Ethereum", "USDC", "#627EEA", ""],
  ["Base", "USDC", "#0052FF", ""],
  ["Solana", "USDC", "#9945FF", ""],
];

function Box({ title, sub, icon, accent = false, status }: { title: string; sub: string; icon: string; accent?: boolean; status?: string }) {
  return (
    <div className={`relative flex items-start gap-3 rounded-xl border px-3.5 py-3 ${status ? "pt-6" : ""} ${accent ? "border-[#ead9cf] bg-[#fff8f4]" : "border-[#efece5] bg-white"}`}>
      <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${accent ? "bg-[#ffe7da]" : "bg-[#f3f1ea]"}`}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={accent ? EMBER : "#5b5850"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={icon} /></svg>
      </span>
      <span className="min-w-0">
        <span className="block text-[14px] font-semibold leading-tight">{title}</span>
        <span className="mt-0.5 block text-[12px] leading-snug text-[#7a756a]">{sub}</span>
      </span>
      {status && (
        <span className="absolute right-2.5 top-2.5 flex items-center gap-1 font-mono text-[9px] uppercase tracking-wide text-[#2f7a3e]">
          <span className="relative flex h-1.5 w-1.5">
            <span className="ancore-ping absolute inline-flex h-full w-full rounded-full bg-[#2fa55a] opacity-75" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-[#2fa55a]" />
          </span>
          {status}
        </span>
      )}
    </div>
  );
}

function Column({ label, children, className = "" }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className={`relative rounded-2xl border border-[#e7e4dc] bg-[#fcfbf8] p-4 ${className}`}>
      <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.16em] text-[#a29d91]">{label}</div>
      <div className="space-y-2.5">{children}</div>
    </div>
  );
}

/** A connector between columns: an arrow with a label (sideways on wide screens, down on phones). */
/** A connector between columns with live traffic: requests flow forward (orange), results flow back (green).
 * Sideways on wide layouts, top to bottom when the columns stack. */
function Link2({ label, speed = 2.4 }: { label: string; speed?: number }) {
  const fwd = [0, 1, 2].map((i) => ({ animationDelay: `${(i * speed) / 3}s`, animationDuration: `${speed}s` }));
  const back = [0, 1].map((i) => ({ animationDelay: `${(i * speed) / 2 + 0.4}s`, animationDuration: `${speed * 1.3}s` }));
  const pill = <span className="rounded-full border border-[#ead9cf] bg-white px-2 py-0.5 font-mono text-[10px] text-[#b94818] shadow-sm">{label}</span>;
  return (
    <div aria-hidden className="flex items-center justify-center py-1 @4xl:px-1 @4xl:py-0">
      {/* wide: two lanes left to right */}
      <div className="relative hidden h-16 w-28 @4xl:block">
        <span className="absolute inset-x-0 top-[22px] h-px bg-gradient-to-r from-[#f0c9b6] via-[#e2703f] to-[#f0c9b6]" />
        <span className="absolute inset-x-0 top-[42px] h-px bg-[#bfe0c9]" />
        {fwd.map((st, i) => <span key={`f${i}`} className="ancore-flow-x absolute top-[19px] h-1.5 w-1.5 rounded-full shadow-[0_0_8px_2px_rgba(217,84,30,0.45)]" style={{ ...st, background: EMBER }} />)}
        {back.map((st, i) => <span key={`b${i}`} className="ancore-back-x absolute top-[39px] h-1.5 w-1.5 rounded-full bg-[#2fa55a] shadow-[0_0_6px_1px_rgba(47,165,90,0.4)]" style={st} />)}
        <span className="absolute left-1/2 top-0 -translate-x-1/2">{pill}</span>
      </div>
      {/* narrow: two lanes top to bottom */}
      <div className="relative h-20 w-20 @4xl:hidden">
        <span className="absolute inset-y-0 left-[30px] w-px bg-gradient-to-b from-[#ead9cf] via-[#e98a62] to-[#ead9cf]" />
        <span className="absolute inset-y-0 left-[50px] w-px bg-[#bfe0c9]" />
        {fwd.map((st, i) => <span key={`f${i}`} className="ancore-flow-y absolute left-[27px] h-1.5 w-1.5 rounded-full shadow-[0_0_8px_2px_rgba(217,84,30,0.45)]" style={{ ...st, background: EMBER }} />)}
        {back.map((st, i) => <span key={`b${i}`} className="ancore-back-y absolute left-[47px] h-1.5 w-1.5 rounded-full bg-[#2fa55a]" style={st} />)}
        <span className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2">{pill}</span>
      </div>
    </div>
  );
}

const ICON = {
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z",
  console: "M4 5h16v12H4zM8 21h8M12 17v4",
  terminal: "M4 6l5 5-5 5M12 18h8",
  app: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  api: "M8 6l-6 6 6 6M16 6l6 6-6 6",
  db: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  queue: "M4 6h16M4 12h16M4 18h10",
  storage: "M3 7l9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4",
  coin: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9 9.5c0-1 1.3-1.8 3-1.8s3 .8 3 1.8-1.3 1.6-3 1.8-3 .8-3 1.8 1.3 1.9 3 1.9 3-.9 3-1.9M12 6v1.7M12 16.3V18",
  gpu: "M3 7h18v10H3zM7 7V4M12 7V4M17 7V4M7 20v-3M12 20v-3M17 20v-3M7 11h4v2H7z",
  serve: "M5 12h14M12 5l7 7-7 7",
  eval: "M4 19V9M10 19V5M16 19v-7M22 19H2",
} as const;

export function ArchitectureDiagram({ className = "mt-14" }: { className?: string }) {
  return (
    <div className={`@container ${className}`}>
      <div className="grid items-stretch gap-0 @4xl:grid-cols-[1fr_auto_1.35fr_auto_1fr]">
        <Column label="You">
          <Box title="Chat" sub="talk to any model you deployed" icon={ICON.chat} />
          <Box title="Console" sub="data, runs, evals, deployments" icon={ICON.console} />
          <Box title="CLI" sub="ancore train · eval · deploy" icon={ICON.terminal} />
          <Box title="Your apps" sub="OpenAI- and Anthropic-compatible API" icon={ICON.app} />
        </Column>
        <Link2 label="HTTPS" speed={2.2} />
        <Column label="Ancore" className="border-[#ead9cf] bg-white shadow-[0_30px_60px_-40px_rgba(217,84,30,0.45)]">
          <div className="grid gap-2.5 sm:grid-cols-2">
            <Box accent title="API & gateway" sub="keys, projects, routing, streaming" icon={ICON.api} status="live" />
            <Box accent title="Scheduler" sub="queues runs onto the GPU pool" icon={ICON.queue} status="live" />
            <Box title="Database" sub="runs, scores, credit ledger" icon={ICON.db} />
            <Box title="Storage" sub="datasets, checkpoints, traces" icon={ICON.storage} />
            <Box title="Evals & workflows" sub="your graders, quality gates" icon={ICON.eval} />
            <Box title="Credits" sub="stablecoin deposits, live metering" icon={ICON.coin} />
          </div>
        </Column>
        <Link2 label="jobs" speed={2.8} />
        <Column label="GPU pool">
          <Box accent title="Training" sub="SFT, GRPO, distillation" icon={ICON.gpu} status="running" />
          <Box accent title="Evaluation" sub="your agent, env and grader at scale" icon={ICON.eval} status="scoring" />
          <Box accent title="Serving" sub="LoRA adapters behind one endpoint" icon={ICON.serve} status="streaming" />
          <div className="rounded-xl border border-dashed border-[#e2ded4] px-3.5 py-2.5 text-[12px] leading-snug text-[#7a756a]">
            Runs go to whichever GPU is free; if one goes away, its work moves to another.
          </div>
        </Column>
      </div>
      <div className="mt-6 flex flex-wrap items-center justify-center gap-2 text-[12px] text-[#7a756a]">
        <span className="font-mono uppercase tracking-[0.16em] text-[#a29d91]">Credits from</span>
        {CHAINS.map(([name, token, color]) => (
          <span key={name} className="flex items-center gap-1.5 rounded-full border border-[#efece5] bg-white px-2.5 py-1">
            <span className="h-2 w-2 rounded-full" style={{ background: color }} />{name} <span className="font-mono text-[10px] text-[#a29d91]">{token}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
