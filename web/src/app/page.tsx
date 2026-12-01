import Link from "next/link";
import type { ReactNode } from "react";
import { LogoMark, X_URL, XIcon, XLink } from "@/components/Logo";

// Marketing homepage. Every number and example on it comes from real Ancore runs on the practice GPUs
// (Qwen3-0.6B on the GPU pool), so nothing here is a made-up customer or claim.

const EMBER = "#d9541e";
const STACK = ["Qwen3", "PyTorch", "TRL", "PEFT / LoRA", "FastAPI", "Postgres", "Redis", "S3 / R2"];

export default function Home() {
  return (
    <div className="flex-1 overflow-x-hidden bg-[#faf9f5] font-sans text-[#1c1b18] selection:bg-[#d9541e]/20">
      <Nav />
      <main>
        <Hero />
        <StackStrip />
        <HowItWorks />
        <ProductShot />
        <Architecture />
        <Features />
        <PaySection />
        <CliSection />
        <Ownership />
        <Cta />
      </main>
      <Footer />
    </div>
  );
}

/* ---------------------------------------------------------------- pieces */

function Logo({ size = 26 }: { size?: number }) {
  return (
    <span className="flex items-center gap-2">
      <LogoMark size={size} />
      <span className="font-serif text-[22px] leading-none tracking-tight">Ancore</span>
    </span>
  );
}

function Eyebrow({ children, dark = false }: { children: ReactNode; dark?: boolean }) {
  return (
    <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 font-mono text-[11px] uppercase tracking-[0.18em] ${
      dark ? "border-white/15 bg-white/5 text-[#f3b79b]" : "border-[#ead9cf] bg-white/70 text-[#b94818]"}`}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: EMBER }} />
      {children}
    </span>
  );
}

function SectionHead({ label, title, children, center = true }: { label: string; title: ReactNode; children?: ReactNode; center?: boolean }) {
  return (
    <div className={center ? "mx-auto max-w-2xl text-center" : "max-w-xl"}>
      <Eyebrow>{label}</Eyebrow>
      <h2 className="mt-5 font-serif text-[38px] leading-[1.08] tracking-tight md:text-[50px]">{title}</h2>
      {children && <p className="mt-5 text-[17px] leading-relaxed text-[#5b5850]">{children}</p>}
    </div>
  );
}

function Nav() {
  const links = [["How it works", "#how"], ["Features", "#features"], ["Pricing", "#pricing"], ["CLI", "#cli"]];
  return (
    <header className="sticky top-0 z-30 border-b border-[#ebe7de]/80 bg-[#faf9f5]/80 backdrop-blur-md">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-3.5">
        <Link href="/" aria-label="Ancore home"><Logo /></Link>
        <nav className="hidden items-center gap-7 text-[14px] text-[#5b5850] md:flex">
          {links.map(([l, h]) => <a key={h} href={h} className="transition hover:text-[#1c1b18]">{l}</a>)}
          <Link href="/docs" className="transition hover:text-[#1c1b18]">Docs</Link>
        </nav>
        <div className="flex items-center gap-3">
          <XLink className="hidden text-[#5b5850] transition hover:text-[#1c1b18] sm:block" />
          <Link href="/login" className="hidden rounded-full px-3 py-2 text-[13px] font-medium text-[#5b5850] hover:text-[#1c1b18] sm:block">Sign in</Link>
          <Link href="/chat" className="rounded-full bg-[#1c1b18] px-4 py-2 text-[13px] font-medium text-white transition hover:bg-[#3a3833]">
            Open Ancore
          </Link>
        </div>
      </div>
    </header>
  );
}

function Hero() {
  return (
    <section className="relative">
      {/* warm glow and a faint grid behind the hero */}
      <div aria-hidden className="pointer-events-none absolute inset-0 -z-0">
        <div className="absolute -top-40 left-1/2 h-[560px] w-[900px] -translate-x-1/2 rounded-full opacity-60 blur-3xl"
          style={{ background: "radial-gradient(closest-side, #ffd9c5, transparent)" }} />
        <div className="absolute inset-0 opacity-[0.45]"
          style={{
            backgroundImage: "linear-gradient(#e9e4d9 1px, transparent 1px), linear-gradient(90deg, #e9e4d9 1px, transparent 1px)",
            backgroundSize: "48px 48px",
            maskImage: "radial-gradient(ellipse 70% 60% at 50% 30%, black 20%, transparent 75%)",
            WebkitMaskImage: "radial-gradient(ellipse 70% 60% at 50% 30%, black 20%, transparent 75%)",
          }} />
      </div>
      <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-6 pb-20 pt-20 lg:grid-cols-[1.05fr_1fr] lg:pt-28">
        <div>
          <Eyebrow>Your own AI, end to end</Eyebrow>
          <h1 className="mt-6 font-serif text-[48px] leading-[1.02] tracking-tight md:text-[68px]">
            Build the AI model{" "}
            <span className="relative whitespace-nowrap">
              <em className="bg-gradient-to-r from-[#c43c00] to-[#ff6a4a] bg-clip-text text-transparent">your work</em>
            </span>{" "}
            needs.
          </h1>
          <p className="mt-6 max-w-xl text-[18px] leading-relaxed text-[#5b5850]">
            Create, train and deploy custom AI models, from dataset preparation and fine-tuning to evaluation,
            inference and production. Then chat with them like you would with any assistant.
          </p>
          <div className="mt-9 flex flex-wrap items-center gap-3">
            <Link href="/chat" className="group inline-flex items-center gap-2 rounded-full bg-[#1c1b18] px-6 py-3 text-[15px] font-medium text-white shadow-[0_10px_30px_-12px_rgba(28,27,24,0.6)] transition hover:bg-[#3a3833]">
              Start building <span className="transition group-hover:translate-x-0.5">→</span>
            </Link>
            <Link href="/docs/quickstart" className="rounded-full border border-[#d8d3c7] bg-white/70 px-6 py-3 text-[15px] font-medium transition hover:bg-white">
              Read the quickstart
            </Link>
          </div>
          <dl className="mt-12 grid max-w-lg grid-cols-3 gap-6 border-t border-[#e7e4dc] pt-6">
            {[["0.28 → 1", "story eval score, after one setting change"], ["76.7%", "math pass rate after GRPO"], ["4 chains", "pay in USDG or USDC"]].map(([v, l]) => (
              <div key={l}>
                <dt className="whitespace-nowrap font-serif text-[19px] leading-none tracking-tight sm:text-[24px]">{v}</dt>
                <dd className="mt-2 text-[12px] leading-snug text-[#8a857a]">{l}</dd>
              </div>
            ))}
          </dl>
        </div>
        <ChatPreview />
      </div>
    </section>
  );
}

/** A still of the Chat page: the model picker, a question and the fine-tuned model's real answer. */
function ChatPreview() {
  return (
    <div className="relative">
      <div aria-hidden className="absolute -inset-6 -z-10 rounded-[32px] opacity-70 blur-2xl"
        style={{ background: "linear-gradient(135deg, #ffcfb8, #fff0e8 50%, #f4e7ff)" }} />
      <div className="overflow-hidden rounded-2xl border border-[#e2ded4] bg-white shadow-[0_30px_80px_-30px_rgba(28,27,24,0.35)]">
        <div className="flex items-center justify-between border-b border-[#efece5] px-4 py-3">
          <div className="flex items-center gap-2 text-[14px] font-medium">
            <span className="h-2 w-2 rounded-full bg-[#2fa55a]" /> math-model
            <span className="rounded bg-[#f3f1ea] px-1.5 py-0.5 text-[10px] font-medium uppercase text-[#7a756a]">fine-tuned</span>
          </div>
          <span className="font-mono text-[11px] text-[#a29d91]">Qwen3-0.6B + LoRA</span>
        </div>
        <div className="space-y-4 px-5 py-6 text-[14px] leading-relaxed">
          <div className="flex justify-end">
            <div className="max-w-[80%] rounded-2xl rounded-br-md bg-[#f3f1ea] px-4 py-2.5">
              A baker makes 24 muffins and sells 17. How many are left?
            </div>
          </div>
          <div className="flex gap-3">
            <div className="mt-0.5 shrink-0"><LogoMark size={20} /></div>
            <div className="text-[#2c2a25]">
              <p className="mb-1 text-[11px] text-[#a29d91]">Thought for a moment ▸</p>
              The baker started with 24 muffins and sold 17, so 24 − 17 = 7.
              <p className="mt-2 font-medium">Answer: 7</p>
            </div>
          </div>
          <div className="flex justify-end">
            <div className="max-w-[80%] rounded-2xl rounded-br-md bg-[#f3f1ea] px-4 py-2.5">What is 17 times 3?</div>
          </div>
          <div className="flex gap-3">
            <div className="mt-0.5 shrink-0"><LogoMark size={20} /></div>
            <div className="text-[#2c2a25]">17 × 3 = 51. <span className="font-medium">Answer: 51</span>
              <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-[#c9c4b8] align-middle" />
            </div>
          </div>
        </div>
        <div className="border-t border-[#efece5] p-3">
          <div className="flex items-center gap-2 rounded-xl border border-[#e2ded4] px-3 py-2 text-[13px] text-[#a29d91]">
            Message math-model
            <span className="ml-auto flex h-7 w-7 items-center justify-center rounded-full text-white" style={{ background: EMBER }}>↑</span>
          </div>
        </div>
      </div>
      <div className="absolute -bottom-5 -left-4 hidden rounded-xl border border-[#e2ded4] bg-white px-4 py-3 shadow-lg sm:block">
        <div className="font-mono text-[10px] uppercase tracking-wider text-[#a29d91]">eval · 30 tasks</div>
        <div className="mt-1 flex items-baseline gap-2"><span className="font-serif text-[22px]">0.767</span><span className="text-[12px] text-[#2f7a3e]">mean score</span></div>
      </div>
    </div>
  );
}

function StackStrip() {
  return (
    <section className="border-y border-[#ebe7de] bg-white/50 px-6 py-7">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-center gap-x-10 gap-y-3">
        <span className="font-mono text-[11px] uppercase tracking-[0.2em] text-[#a29d91]">Built on</span>
        {STACK.map((s) => <span key={s} className="font-serif text-[18px] text-[#8a857a]">{s}</span>)}
      </div>
    </section>
  );
}

const STEPS: { n: string; title: string; body: string; tag: string }[] = [
  { n: "01", title: "Bring your data", body: "Drop a JSONL of examples or prompts. Every line is checked, and a broken file names the exact line.", tag: "Datasets" },
  { n: "02", title: "Train on a GPU", body: "Fine-tune an open model with SFT, or with GRPO using your own grader as the reward.", tag: "SFT · GRPO" },
  { n: "03", title: "Score it your way", body: "Run evals you write in Python. Compare checkpoints task by task and rate answers yourself.", tag: "Evals" },
  { n: "04", title: "Deploy and chat", body: "Promote the winner, serve it behind an OpenAI-compatible endpoint and chat with it right away.", tag: "Inference · Chat" },
];

function HowItWorks() {
  return (
    <section id="how" className="mx-auto max-w-6xl px-6 py-24">
      <SectionHead label="How it works" title="From a file of examples to a model you can talk to">
        One loop, in the browser, the CLI or the API. Ancore handles the GPUs, the checkpoints and the serving.
      </SectionHead>
      <ol className="relative mt-16 grid gap-5 md:grid-cols-4">
        <div aria-hidden className="absolute left-0 right-0 top-[30px] hidden h-px bg-gradient-to-r from-transparent via-[#e2c9bb] to-transparent md:block" />
        {STEPS.map((s) => (
          <li key={s.n} className="relative rounded-2xl border border-[#e7e4dc] bg-white p-6 shadow-[0_1px_0_#efece5] transition hover:-translate-y-0.5 hover:shadow-[0_20px_40px_-25px_rgba(28,27,24,0.35)]">
            <span className="relative flex h-[34px] w-[34px] items-center justify-center rounded-full border border-[#ead9cf] bg-[#fff6f1] font-mono text-[12px] text-[#b94818]">{s.n}</span>
            <h3 className="mt-5 text-[17px] font-semibold">{s.title}</h3>
            <p className="mt-2 text-[14px] leading-relaxed text-[#5b5850]">{s.body}</p>
            <span className="mt-4 inline-block rounded-full bg-[#f3f1ea] px-2.5 py-0.5 font-mono text-[11px] text-[#7a756a]">{s.tag}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function ProductShot() {
  return (
    <section className="relative px-6 pb-24">
      <div aria-hidden className="absolute inset-x-0 top-24 -z-0 mx-auto h-[420px] max-w-5xl rounded-full opacity-50 blur-3xl"
        style={{ background: "radial-gradient(closest-side, #ffd2bd, transparent)" }} />
      <div className="relative mx-auto max-w-5xl">
        <div className="overflow-hidden rounded-2xl border border-[#e2ded4] bg-white shadow-[0_40px_100px_-40px_rgba(28,27,24,0.45)]">
          <div className="flex items-center gap-2 border-b border-[#efece5] bg-[#faf9f5] px-4 py-2.5">
            <span className="h-2.5 w-2.5 rounded-full bg-[#ff6159]" /><span className="h-2.5 w-2.5 rounded-full bg-[#ffbd2e]" />
            <span className="h-2.5 w-2.5 rounded-full bg-[#28c941]" />
            <span className="mx-auto rounded-md bg-white px-3 py-0.5 font-mono text-[11px] text-[#a29d91]">ancore.si/runs/26dc165d</span>
          </div>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/console-grpo.png" alt="Ancore console: a GRPO run of Qwen3-0.6B on math, the grader score by step, and the final eval at 0.767"
            className="block h-auto w-full" />
        </div>
        <p className="mt-4 text-center font-mono text-[11px] text-[#9a958a]">
          A real run: Qwen3-0.6B learning grade-school math with GRPO, its own grader as the reward.
        </p>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- architecture */

function Box({ title, sub, icon, accent = false }: { title: string; sub: string; icon: string; accent?: boolean }) {
  return (
    <div className={`flex items-start gap-3 rounded-xl border px-3.5 py-3 ${accent ? "border-[#ead9cf] bg-[#fff8f4]" : "border-[#efece5] bg-white"}`}>
      <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${accent ? "bg-[#ffe7da]" : "bg-[#f3f1ea]"}`}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={accent ? EMBER : "#5b5850"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={icon} /></svg>
      </span>
      <span className="min-w-0">
        <span className="block text-[14px] font-semibold leading-tight">{title}</span>
        <span className="mt-0.5 block text-[12px] leading-snug text-[#7a756a]">{sub}</span>
      </span>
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
function Link2({ label }: { label: string }) {
  return (
    <div className="flex items-center justify-center py-2 lg:py-0" aria-hidden>
      <div className="flex flex-col items-center gap-1 lg:flex-row">
        <span className="h-6 w-px bg-gradient-to-b from-[#e2c9bb] to-[#d9541e] lg:h-px lg:w-8 lg:bg-gradient-to-r" />
        <span className="rounded-full border border-[#ead9cf] bg-white px-2 py-0.5 font-mono text-[10px] text-[#b94818]">{label}</span>
        <span className="h-6 w-px bg-gradient-to-b from-[#d9541e] to-[#e2c9bb] lg:h-px lg:w-8 lg:bg-gradient-to-r" />
        <span className="-mt-1 text-[10px] text-[#d9541e] lg:-ml-1 lg:mt-0"><span className="lg:hidden">▼</span><span className="hidden lg:inline">▶</span></span>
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

function Architecture() {
  return (
    <section id="architecture" className="mx-auto max-w-6xl px-6 pb-24">
      <SectionHead label="Under the hood" title="How Ancore fits together">
        You work from chat, the console, the CLI or your own apps. Ancore keeps everything in one place and sends the
        heavy lifting to your GPU pool, then serves the result back through one API.
      </SectionHead>
      <div className="mt-14 grid items-stretch gap-0 lg:grid-cols-[1fr_auto_1.35fr_auto_1fr]">
        <Column label="You">
          <Box title="Chat" sub="talk to any model you deployed" icon={ICON.chat} />
          <Box title="Console" sub="data, runs, evals, deployments" icon={ICON.console} />
          <Box title="CLI" sub="ancore train · eval · deploy" icon={ICON.terminal} />
          <Box title="Your apps" sub="OpenAI- and Anthropic-compatible API" icon={ICON.app} />
        </Column>
        <Link2 label="HTTPS" />
        <Column label="Ancore" className="border-[#ead9cf] bg-white shadow-[0_30px_60px_-40px_rgba(217,84,30,0.45)]">
          <div className="grid gap-2.5 sm:grid-cols-2">
            <Box accent title="API & gateway" sub="keys, projects, routing, streaming" icon={ICON.api} />
            <Box accent title="Scheduler" sub="queues runs onto the GPU pool" icon={ICON.queue} />
            <Box title="Database" sub="runs, scores, credit ledger" icon={ICON.db} />
            <Box title="Storage" sub="datasets, checkpoints, traces" icon={ICON.storage} />
            <Box title="Evals & workflows" sub="your graders, quality gates" icon={ICON.eval} />
            <Box title="Credits" sub="stablecoin deposits, live metering" icon={ICON.coin} />
          </div>
        </Column>
        <Link2 label="jobs" />
        <Column label="GPU pool">
          <Box accent title="Training" sub="SFT, GRPO, distillation" icon={ICON.gpu} />
          <Box accent title="Evaluation" sub="your agent, env and grader at scale" icon={ICON.eval} />
          <Box accent title="Serving" sub="LoRA adapters behind one endpoint" icon={ICON.serve} />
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
    </section>
  );
}

function Spark() {
  const pts = [0.95, 0.83, 0.98, 1, 0.78, 0.42, 0.63, 0.38, 0.82, 0.95, 0.98, 1];
  const d = pts.map((y, i) => `${i ? "L" : "M"}${(i / (pts.length - 1)) * 200},${60 - y * 50}`).join("");
  return (
    <svg viewBox="0 0 200 64" className="h-16 w-full" aria-hidden>
      <defs><linearGradient id="sg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={EMBER} stopOpacity="0.25" /><stop offset="1" stopColor={EMBER} stopOpacity="0" /></linearGradient></defs>
      <path d={`${d}L200,64L0,64Z`} fill="url(#sg)" />
      <path d={d} fill="none" stroke={EMBER} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function Tile({ title, body, children, className = "" }: { title: string; body: string; children?: ReactNode; className?: string }) {
  return (
    <div className={`group flex flex-col overflow-hidden rounded-2xl border border-[#e7e4dc] bg-white p-6 transition hover:shadow-[0_24px_50px_-30px_rgba(28,27,24,0.4)] ${className}`}>
      {children && <div className="mb-5">{children}</div>}
      <h3 className="text-[17px] font-semibold">{title}</h3>
      <p className="mt-2 text-[14px] leading-relaxed text-[#5b5850]">{body}</p>
    </div>
  );
}

function Features() {
  return (
    <section id="features" className="border-y border-[#ebe7de] bg-[#f6f4ee] px-6 py-24">
      <div className="mx-auto max-w-6xl">
        <SectionHead label="Features" title="Everything between your data and your users">
          Training, evaluation, serving and billing in one place, so a better model is one run away.
        </SectionHead>
        <div className="mt-14 grid gap-5 md:grid-cols-3">
          <Tile className="md:col-span-2" title="Reinforcement learning from your grader"
            body="GRPO samples several answers per prompt and learns from the scores your own Python grader gives them. Watch the reward climb step by step.">
            <div className="rounded-xl border border-[#efece5] bg-[#fcfbf8] p-4">
              <div className="mb-1 flex justify-between font-mono text-[11px] text-[#a29d91]"><span>math reward by step</span><span>12 steps</span></div>
              <Spark />
            </div>
          </Tile>
          <Tile title="Chat with what you trained"
            body="A ChatGPT-style chat for every deployment: pick a model, stream replies, keep your conversations.">
            <div className="space-y-2 text-[13px]">
              <div className="ml-auto w-fit rounded-xl rounded-br-sm bg-[#f3f1ea] px-3 py-1.5">Write a two-line story</div>
              <div className="w-fit rounded-xl rounded-bl-sm border border-[#efece5] px-3 py-1.5 text-[#5b5850]">The lighthouse blinked twice…</div>
            </div>
          </Tile>
          <Tile title="Evals you write"
            body="An Agent, an Environment and a Grader in plain Python. The same code scores base models, checkpoints and live traffic.">
            <div className="space-y-2">
              {[["story checkpoint", 0.28], ["+ repetition penalty", 1.0]].map(([l, v]) => (
                <div key={l as string}>
                  <div className="flex justify-between text-[12px] text-[#7a756a]"><span>{l}</span><span className="font-mono">{(v as number).toFixed(2)}</span></div>
                  <div className="mt-1 h-2 rounded-full bg-[#f3f1ea]"><div className="h-2 rounded-full" style={{ width: `${(v as number) * 100}%`, background: EMBER }} /></div>
                </div>
              ))}
            </div>
          </Tile>
          <Tile title="Workflows with quality gates"
            body="Chain train, evaluate and deploy into one workflow. A new model only ships when it beats your score, and you can ask to approve it first.">
            <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
              {[["train", "done"], ["eval ≥ 0.8", "done"], ["approve", "you"], ["deploy", "next"]].map(([step, state], i) => (
                <span key={step} className="flex items-center gap-1.5">
                  {i > 0 && <span className="text-[#c9c4b8]">→</span>}
                  <span className={`rounded-md border px-2 py-1 ${state === "done" ? "border-[#cfe7d6] bg-[#f1f9f3] text-[#2f7a3e]"
                    : state === "you" ? "border-[#ead9cf] bg-[#fff6f1] text-[#b94818]" : "border-[#efece5] text-[#a29d91]"}`}>{step}</span>
                </span>
              ))}
            </div>
          </Tile>
          <Tile title="Production endpoints"
            body="OpenAI- and Anthropic-compatible APIs, versioned deployments with no downtime, routers for weighted and shadow traffic.">
            <pre className="overflow-hidden rounded-lg bg-[#1c1b18] px-3 py-2 font-mono text-[11px] leading-5 text-[#e9e4d9]">{`model="worker-test/math-model"
client.chat.completions.create(…)`}</pre>
          </Tile>
        </div>
      </div>
    </section>
  );
}

const CHAINS: [string, string, string, string][] = [
  ["Robinhood Chain", "USDG", "#CCFF00", "default"],
  ["Ethereum", "USDC", "#627EEA", ""],
  ["Base", "USDC", "#0052FF", ""],
  ["Solana", "USDC", "#9945FF", ""],
];

function PaySection() {
  const prices: [string, string][] = [
    ["Training, evals, promotions", "GPU time × 2"],
    ["New deployment", "$0.50 once"],
    ["Requests", "$1.00 / 1M tokens"],
    ["Serving machine", "$1.00 / hour"],
  ];
  return (
    <section id="pricing" className="mx-auto grid max-w-6xl items-center gap-14 px-6 py-24 lg:grid-cols-2">
      <SectionHead center={false} label="Pricing" title="Pay as you go, in stablecoins">
        Add credit with USDG or USDC from your own wallet. No card, no subscription: 1 token is $1 of credit, and you
        only pay for the GPU time and requests you use.
      </SectionHead>
      <div className="rounded-2xl border border-[#e7e4dc] bg-white p-6 shadow-[0_30px_60px_-40px_rgba(28,27,24,0.35)]">
        <div className="grid grid-cols-2 gap-2.5">
          {CHAINS.map(([name, token, color, tag]) => (
            <div key={name} className={`flex items-center gap-3 rounded-xl border px-3.5 py-3 ${tag ? "border-[#e8b9a2] bg-[#fff6f1]" : "border-[#efece5]"}`}>
              <span className="h-3 w-3 rounded-full ring-2 ring-white" style={{ background: color }} />
              <span className="min-w-0">
                <span className="block truncate text-[14px] font-medium">{name}</span>
                <span className="font-mono text-[11px] text-[#7a756a]">{token}{tag && ` · ${tag}`}</span>
              </span>
            </div>
          ))}
        </div>
        <table className="mt-6 w-full text-[14px]">
          <tbody className="divide-y divide-[#f0ede6]">
            {prices.map(([k, v]) => (
              <tr key={k}><td className="py-2.5 text-[#5b5850]">{k}</td><td className="py-2.5 text-right font-medium">{v}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="mt-4 text-[12px] text-[#9a958a]">Runs that fail on our side are refunded in full. Every charge shows live on your Credits page.</p>
      </div>
    </section>
  );
}

function CliSection() {
  const lines: [string, string][] = [
    ["$", "ancore datasets upload wp.jsonl --name wp"],
    ["", "wp.jsonl: 2,030 valid rows, 1.9 MB · Dataset wp is ready with 2,030 rows."],
    ["$", "ancore train run --model Qwen/Qwen3-0.6B --train-dataset wp"],
    ["", "Queued sft run dbc12e13 · step 20 loss 3.136 · adapter saved · succeeded"],
    ["$", "ancore eval run --agent math --env math --grader math --dataset math --run 26dc165d"],
    ["", "mean score 0.767, pass rate 76.7%, 0 errors over 30 tasks"],
    ["$", "ancore inference deploy --name math-model --run 26dc165d"],
    ["", "Deployment worker-test/math-model is ready"],
    ["$", "ancore inference chat math-model \"What is 17 times 3?\""],
    ["", "17 × 3 = 51 … Answer: 51   ·   3.13s, first token 1.58s"],
  ];
  return (
    <section id="cli" className="relative overflow-hidden bg-[#161513] px-6 py-24 text-[#f3f1ea]">
      <div aria-hidden className="pointer-events-none absolute -right-40 top-0 h-[500px] w-[500px] rounded-full opacity-30 blur-3xl"
        style={{ background: `radial-gradient(closest-side, ${EMBER}, transparent)` }} />
      <div className="relative mx-auto grid max-w-6xl items-center gap-12 lg:grid-cols-[0.8fr_1.2fr]">
        <div>
          <Eyebrow dark>CLI</Eyebrow>
          <h2 className="mt-5 font-serif text-[38px] leading-[1.08] tracking-tight md:text-[50px]">Short commands.<br />Real GPUs.</h2>
          <p className="mt-5 text-[17px] leading-relaxed text-[#b8b2a4]">
            Everything in the console is one line in the terminal, and the same calls are open in the API.
          </p>
          <div className="mt-7 rounded-xl border border-white/10 bg-white/5 px-4 py-3 font-mono text-[12px] text-[#d8d3c7]">
            uv tool install &quot;git+https://github.com/LiberaHQ/forge#subdirectory=cli&quot;
          </div>
        </div>
        <div className="overflow-hidden rounded-2xl border border-white/10 bg-[#1f1e1b] shadow-[0_30px_80px_-30px_rgba(0,0,0,0.8)]">
          <div className="flex gap-2 border-b border-white/10 px-4 py-3">
            <span className="h-2.5 w-2.5 rounded-full bg-[#ff6159]/70" /><span className="h-2.5 w-2.5 rounded-full bg-[#ffbd2e]/70" />
            <span className="h-2.5 w-2.5 rounded-full bg-[#28c941]/70" />
          </div>
          <pre className="overflow-x-auto p-6 font-mono text-[12.5px] leading-7">
            {lines.map(([p, t], i) => (
              <div key={i} className={p ? "text-[#f3f1ea]" : "text-[#8f897c]"}>
                {p && <span className="mr-3" style={{ color: EMBER }}>{p}</span>}{t}
              </div>
            ))}
          </pre>
        </div>
      </div>
    </section>
  );
}

function Ownership() {
  const cards: [string, string, string][] = [
    ["Your GPU pool, your perimeter.", "Training, evals and serving run on your own GPU pool. Nothing leaves it except the adapter you choose to keep.", "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z"],
    ["Secrets stay sealed.", "Project secrets are encrypted at rest and never returned by the API; eval code runs in a process that never sees platform keys.", "M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6z"],
    ["You own the weights.", "Every adapter, metric and trace lands in your own storage, local disk or your S3 / R2 bucket, ready to take anywhere.", "M4 7h16M4 12h16M4 17h10"],
  ];
  return (
    <section className="mx-auto max-w-6xl px-6 py-24">
      <SectionHead label="Ownership" title="Your data. Your model. Your GPU." />
      <div className="mt-14 grid gap-5 md:grid-cols-3">
        {cards.map(([lead, body, icon]) => (
          <div key={lead} className="rounded-2xl border border-[#e7e4dc] bg-white p-7">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#fff1ea]">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke={EMBER} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={icon} /></svg>
            </span>
            <h3 className="mt-5 font-serif text-[24px] leading-tight">{lead}</h3>
            <p className="mt-3 text-[15px] leading-relaxed text-[#5b5850]">{body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

function Cta() {
  return (
    <section className="px-6 pb-24">
      <div className="relative mx-auto max-w-6xl overflow-hidden rounded-3xl px-8 py-16 text-center text-white md:py-20"
        style={{ background: "linear-gradient(135deg, #b83700 0%, #e0511c 45%, #ff7a52 100%)" }}>
        <div aria-hidden className="pointer-events-none absolute inset-0 opacity-20"
          style={{ backgroundImage: "radial-gradient(white 1px, transparent 1.2px)", backgroundSize: "18px 18px" }} />
        <div className="relative">
          <h2 className="mx-auto max-w-2xl font-serif text-[40px] leading-[1.05] tracking-tight md:text-[56px]">Train your first model today.</h2>
          <p className="mx-auto mt-5 max-w-lg text-[17px] text-white/85">
            Sign in with your Ancore key, upload a dataset and queue a run. When it&apos;s done, chat with it.
          </p>
          <div className="mt-9 flex flex-wrap justify-center gap-3">
            <Link href="/chat" className="rounded-full bg-white px-6 py-3 text-[15px] font-medium text-[#1c1b18] transition hover:bg-[#fff3ec]">Open Ancore</Link>
            <Link href="/login?request=1" className="rounded-full border border-white/40 px-6 py-3 text-[15px] font-medium text-white transition hover:bg-white/10">Request an API key</Link>
          </div>
        </div>
      </div>
    </section>
  );
}

function Footer() {
  const cols: [string, [string, string, boolean?][]][] = [
    ["Product", [["Chat", "/chat"], ["Console", "/projects"], ["Playground", "/playground"], ["Credits", "/credits"]]],
    ["Learn", [["Docs", "/docs"], ["Quickstart", "/docs/quickstart"], ["CLI", "/docs/cli"], ["API", "/docs/rest-api"]]],
  ];
  return (
    <footer className="border-t border-[#e7e4dc] bg-[#f4f2ec]">
      <div className="mx-auto grid max-w-6xl gap-10 px-6 py-14 md:grid-cols-[1.4fr_auto_auto_auto]">
        <div>
          <Logo />
          <p className="mt-3 max-w-xs text-[14px] leading-relaxed text-[#7a756a]">Create, train and deploy custom AI models on your own GPU pool.</p>
        </div>
        {cols.map(([head, links]) => (
          <div key={head} className="text-[14px]">
            <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">{head}</div>
            <div className="space-y-2 text-[#5b5850]">
              {links.map(([l, h]) => <Link key={h} href={h} className="block hover:text-[#1c1b18]">{l}</Link>)}
            </div>
          </div>
        ))}
        <div className="text-[14px]">
          <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Follow</div>
          <a href={X_URL} target="_blank" rel="noopener noreferrer" className="flex items-center gap-2 text-[#5b5850] hover:text-[#1c1b18]">
            <XIcon size={14} /> @Ancore_si
          </a>
        </div>
      </div>
      <div className="mx-auto flex max-w-6xl flex-wrap justify-between gap-2 border-t border-[#e7e4dc] px-6 py-5 text-[12px] text-[#9a958a]">
        <span>© 2026 Ancore</span>
        <span className="font-mono">ancore.si</span>
      </div>
    </footer>
  );
}
