import Link from "next/link";
import type { ReactNode } from "react";
import { LogoMark, X_URL, XIcon, XLink } from "@/components/Logo";

// Marketing homepage. Every number on it comes from real Ancore runs on the practice GPU
// (Qwen3-0.6B on a GTX 1660 Super), so nothing here is a made-up customer or claim.


const STACK = ["Qwen3", "PyTorch", "TRL", "PEFT / LoRA", "vLLM-style LoRA serving", "FastAPI", "Postgres", "Redis", "S3 / R2"];

export default function Home() {
  return (
    <div className="flex-1 bg-[#faf9f5] font-sans text-[#1c1b18] selection:bg-[#d9541e]/20">
      <AnnouncementBar />
      <Nav />
      <main className="mx-auto max-w-6xl border-x border-[#e7e4dc]">
        <Hero />
        <StackStrip />
        <PlatformSection />
        <RouterSection />
        <Pillar id="train" label="Train" title="Train it on your own work."
          intro="Bring examples or a grader, pick an open model, and Ancore rents the GPU time, trains a LoRA adapter, checkpoints as it goes and brings the weights home."
          items={[
            ["Supervised fine-tuning from your data.", "Upload chat or prompt/answer JSONL; every line is checked before and after upload, and a broken file names the exact line."],
            ["Reinforcement learning from your grader.", "GRPO samples several answers per prompt and learns from the scores your own Grader class gives them."],
            ["Survives a stopped machine.", "Checkpoints every 25 steps and resumes automatically, with time and cost limits that stop runaway jobs."],
          ]} />
        <Pillar id="evaluate" label="Evaluate" title="Measure what matters to you."
          intro="Write an Agent, an Environment and a Grader in plain Python. Ancore runs them against any model or checkpoint and keeps every trace."
          items={[
            ["Your evals, not a leaderboard.", "Register classes in forge.yaml; the same code scores base models, checkpoints and, during GRPO, training samples."],
            ["Every answer is inspectable.", "Per-task scores in Postgres, full traces in storage, a failed-only trace viewer and task-by-task comparison of any two runs."],
            ["Your code runs without your secrets.", "Eval code ships as a hashed bundle and runs in its own process with no platform keys, under a per-task time limit."],
          ]} />
        <Pillar id="serve" label="Serve" title="Production endpoints in minutes."
          intro="Promote a checkpoint, deploy it, and call it like any OpenAI model with your Ancore key, as <project>/<name>."
          items={[
            ["Promotion that proves it works.", "A checkpoint is copied to a stable place and test-loaded with a real request before anything can deploy it."],
            ["Many adapters, one GPU.", "The serving manager loads and unloads LoRA adapters per deployment and restarts the server if it dies."],
            ["Routers for safe rollouts.", "Weighted splits, shadow traffic and per-key rate limits behind one stable model name, with usage counted per day."],
          ]} />
        <CliSection />
        <TrustSection />
        <CtaSection />
      </main>
      <Footer />
    </div>
  );
}

/* ---------------------------------------------------------------- pieces */

function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-[#d9541e]">
      <span className="text-[#c9c4b8]">[ · </span>{children}<span className="text-[#c9c4b8]"> · ]</span>
    </p>
  );
}

function Logo() {
  return (
    <span className="flex items-center gap-2">
      <LogoMark size={26} />
      <span className="font-serif text-[22px] leading-none tracking-tight">Ancore</span>
    </span>
  );
}

function AnnouncementBar() {
  return (
    <div className="bg-[#1c1b18] px-4 py-2 text-center text-[13px] text-[#f3f1ea]">
      Deploy any checkpoint behind an OpenAI-compatible endpoint, now with routers and a playground.{" "}
      <Link href="/playground" className="text-[#b8b2a4] hover:text-white">Try it →</Link>
    </div>
  );
}

function Nav() {
  const links = [["Platform", "#platform"], ["Train", "#train"], ["Evaluate", "#evaluate"], ["Serve", "#serve"], ["CLI", "#cli"]];
  return (
    <header className="sticky top-0 z-20 border-b border-[#e7e4dc] bg-[#faf9f5]/90 backdrop-blur">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
        <Link href="/" aria-label="Ancore home"><Logo /></Link>
        <nav className="hidden gap-7 text-[14px] text-[#5b5850] md:flex">
          {links.map(([l, h]) => <a key={h} href={h} className="hover:text-[#1c1b18]">{l}</a>)}
          <Link href="/docs" className="hover:text-[#1c1b18]">Docs</Link>
        </nav>
        <div className="flex items-center gap-4">
          <XLink className="text-[#5b5850] hover:text-[#1c1b18]" />
          <Link href="/projects" className="rounded-full bg-[#1c1b18] px-4 py-2 text-[13px] font-medium text-white hover:bg-[#3a3833]">
            Open console
          </Link>
        </div>
      </div>
    </header>
  );
}

function Hero() {
  return (
    <section className="relative overflow-hidden border-b border-[#e7e4dc] px-6 pb-24 pt-28 text-center">
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-70"
        style={{
          backgroundImage: "radial-gradient(#cfc9bc 1px, transparent 1.2px)",
          backgroundSize: "14px 14px",
          maskImage: "radial-gradient(ellipse 55% 60% at 50% 35%, black 30%, transparent 75%)",
          WebkitMaskImage: "radial-gradient(ellipse 55% 60% at 50% 35%, black 30%, transparent 75%)",
        }} />
      <div className="relative">
        <Eyebrow>The model factory for open models</Eyebrow>
        <h1 className="mx-auto mt-6 max-w-3xl font-serif text-[52px] leading-[1.05] tracking-tight md:text-[76px]">
          The best model is the one <em className="text-[#d9541e]">you</em> forge.
        </h1>
        <p className="mx-auto mt-6 max-w-xl text-[17px] leading-relaxed text-[#5b5850]">
          Create, train, and deploy custom AI models — from dataset preparation and fine-tuning to evaluation, inference, and production.
        </p>
        <div className="mt-9 flex justify-center gap-3">
          <Link href="/projects" className="rounded-full bg-[#1c1b18] px-5 py-2.5 text-[14px] font-medium text-white hover:bg-[#3a3833]">
            Open the console
          </Link>
          <a href="#cli" className="rounded-full border border-[#d8d3c7] px-5 py-2.5 text-[14px] font-medium hover:bg-white">
            See the CLI
          </a>
        </div>
      </div>
    </section>
  );
}

function StackStrip() {
  return (
    <section className="border-b border-[#e7e4dc] px-6 py-8">
      <p className="text-center font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Built on the open-model stack</p>
      <div className="mt-5 flex flex-wrap items-center justify-center gap-x-9 gap-y-3 font-serif text-[19px] text-[#8a857a]">
        {STACK.map((s) => <span key={s}>{s}</span>)}
      </div>
    </section>
  );
}

function SectionHead({ label, title, children }: { label: string; title: ReactNode; children?: ReactNode }) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <Eyebrow>{label}</Eyebrow>
      <h2 className="mt-5 font-serif text-[40px] leading-[1.1] tracking-tight md:text-[52px]">{title}</h2>
      {children && <p className="mt-5 text-[17px] leading-relaxed text-[#5b5850]">{children}</p>}
    </div>
  );
}

function PlatformSection() {
  return (
    <section id="platform" className="border-b border-[#e7e4dc] px-6 py-24">
      <SectionHead label="Ancore platform" title="One loop: train, evaluate, serve, improve">
        Ancore is one platform for the whole life of a model you own: datasets, training runs, evals, checkpoints and
        deployments, driven from a CLI, a web console or an API.
      </SectionHead>
      <ConsoleMock />
      <p className="mt-4 text-center font-mono text-[11px] text-[#9a958a]">
        Real runs: Qwen3-0.6B on one 6 GB GTX 1660 Super, 30 grade-school math problems.
      </p>
    </section>
  );
}

function ConsoleMock() {
  return (
    <div className="mx-auto mt-14 max-w-5xl overflow-hidden rounded-xl border border-[#e2ded4] bg-white shadow-[0_1px_0_#e7e4dc,0_20px_50px_-30px_rgba(28,27,24,0.18)]">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/console-grpo.png"
        alt="Ancore console: a GRPO run of Qwen3-0.6B on math, the grader score by step, and the final eval at 0.767"
        className="block h-auto w-full"
      />
    </div>
  );
}

function RouterSection() {
  const deps = [
    { name: "story-model", ckpt: "a8c4c8ec", weight: 50 },
    { name: "math-model", ckpt: "4e463e1e", weight: 50 },
  ];
  return (
    <section className="border-b border-[#e7e4dc] px-6 py-24">
      <SectionHead label="Routers" title="Send every request to the right model">
        One stable model name in front of your deployments: split traffic by weight, copy a share to a new version
        to test it on real requests, and rate-limit each key.
      </SectionHead>
      <div className="mx-auto mt-14 max-w-3xl">
        <div className="mx-auto max-w-sm rounded-xl border border-[#e2ded4] bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[12px] text-[#9a958a]">router</span>
            <span className="flex items-center gap-1.5 text-[11px] text-[#2f7a3e]"><span className="h-1.5 w-1.5 rounded-full bg-[#2f7a3e]" />running</span>
          </div>
          <div className="mt-1 text-[16px] font-medium">worker-test/chat</div>
          <div className="mt-1 font-mono text-[11px] text-[#9a958a]">weighted · 4 req/min per key · 429 + Retry-After</div>
        </div>
        <svg viewBox="0 0 600 60" className="h-14 w-full" aria-hidden>
          <path d="M300 0 V25 H150 V60 M300 25 H450 V60" fill="none" stroke="#d8d3c7" strokeWidth="1.5" strokeDasharray="4 4" />
        </svg>
        <div className="grid grid-cols-2 gap-6">
          {deps.map((d) => (
            <div key={d.name} className="rounded-xl border border-[#e2ded4] bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between">
                <span className="font-mono text-[12px] text-[#9a958a]">deployment · {d.weight}%</span>
                <span className="flex items-center gap-1.5 text-[11px] text-[#2f7a3e]"><span className="h-1.5 w-1.5 rounded-full bg-[#2f7a3e]" />ready</span>
              </div>
              <div className="mt-1 text-[15px] font-medium">{d.name}</div>
              <div className="mt-1 font-mono text-[11px] text-[#9a958a]">Qwen3-0.6B + LoRA {d.ckpt}</div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function Pillar({ id, label, title, intro, items }: { id: string; label: string; title: string; intro: string; items: [string, string][] }) {
  return (
    <section id={id} className="border-b border-[#e7e4dc]">
      <div className="px-6 pb-12 pt-24">
        <SectionHead label={label} title={title}>{intro}</SectionHead>
      </div>
      <div className="grid border-t border-[#e7e4dc] md:grid-cols-3">
        {items.map(([lead, body], i) => (
          <div key={lead} className={`p-8 ${i ? "border-t border-[#e7e4dc] md:border-l md:border-t-0" : ""}`}>
            <div className="font-mono text-[11px] text-[#d9541e]">0{i + 1}</div>
            <p className="mt-3 text-[15px] leading-relaxed"><span className="font-medium">{lead}</span>{" "}
              <span className="text-[#5b5850]">{body}</span></p>
          </div>
        ))}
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
    ["$", "ancore checkpoints promote --run 26dc165d && ancore inference deploy --name math-model --run 26dc165d"],
    ["", "Checkpoint 4e463e1e is available · Deployment worker-test/math-model is ready"],
    ["$", "ancore inference chat math-model \"What is 17 times 3?\""],
    ["", "17 × 3 = 51 … Answer: 51   ·   3.13s, first token 1.58s"],
  ];
  return (
    <section id="cli" className="border-b border-[#e7e4dc] px-6 py-24">
      <SectionHead label="CLI" title="Short commands. Real GPUs.">
        Everything in the console is one line in the terminal, and the same calls are open in the API.
      </SectionHead>
      <div className="mx-auto mt-12 max-w-4xl overflow-hidden rounded-xl bg-[#1c1b18] shadow-[0_20px_50px_-30px_rgba(28,27,24,0.6)]">
        <div className="flex gap-2 border-b border-white/10 px-4 py-3">
          <span className="h-2.5 w-2.5 rounded-full bg-white/15" /><span className="h-2.5 w-2.5 rounded-full bg-white/15" />
          <span className="h-2.5 w-2.5 rounded-full bg-white/15" />
        </div>
        <pre className="overflow-x-auto p-6 font-mono text-[13px] leading-7">
          {lines.map(([p, t], i) => (
            <div key={i} className={p ? "text-[#f3f1ea]" : "text-[#9d978a]"}>
              {p && <span className="mr-3 text-[#d9541e]">{p}</span>}{t}
            </div>
          ))}
        </pre>
      </div>
    </section>
  );
}

function TrustSection() {
  const cards = [
    ["Your GPU, your perimeter.", "Training and serving run on machines you rent and reach over SSH. Nothing leaves them except the adapter you choose to bring home."],
    ["Secrets stay sealed.", "Project secrets are encrypted at rest and never returned by the API; eval code runs in a process that never sees them."],
    ["You own the weights.", "Every adapter, metric and trace lands in your own storage, local disk or your S3 / R2 bucket, ready to take anywhere."],
  ];
  return (
    <section className="border-b border-[#e7e4dc]">
      <div className="px-6 pb-12 pt-24">
        <SectionHead label="Ownership" title="Your data. Your model. Your GPU." />
      </div>
      <div className="grid border-t border-[#e7e4dc] md:grid-cols-3">
        {cards.map(([lead, body], i) => (
          <div key={lead} className={`p-8 ${i ? "border-t border-[#e7e4dc] md:border-l md:border-t-0" : ""}`}>
            <h3 className="font-serif text-[24px] leading-tight">{lead}</h3>
            <p className="mt-3 text-[15px] leading-relaxed text-[#5b5850]">{body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

function CtaSection() {
  return (
    <section className="px-6 py-24 text-center">
      <h2 className="mx-auto max-w-2xl font-serif text-[44px] leading-[1.08] tracking-tight md:text-[58px]">
        Start forging your first model.
      </h2>
      <p className="mx-auto mt-5 max-w-lg text-[17px] text-[#5b5850]">
        Log in with your Ancore key, upload a dataset and queue a run. The worker takes it from there.
      </p>
      <div className="mt-9 flex justify-center gap-3">
        <Link href="/projects" className="rounded-full bg-[#1c1b18] px-5 py-2.5 text-[14px] font-medium text-white hover:bg-[#3a3833]">
          Open the console
        </Link>
        <Link href="/playground" className="rounded-full border border-[#d8d3c7] px-5 py-2.5 text-[14px] font-medium hover:bg-white">
          Try the playground
        </Link>
      </div>
    </section>
  );
}

function Footer() {
  return (
    <footer className="border-t border-[#e7e4dc] bg-[#f4f2ec]">
      <div className="mx-auto grid max-w-6xl gap-10 px-6 py-14 md:grid-cols-[1fr_auto_auto_auto]">
        <div>
          <Logo />
          <p className="mt-3 max-w-xs text-[14px] text-[#7a756a]">Train, evaluate and serve your own open models.</p>
        </div>
        <div className="text-[14px]">
          <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Product</div>
          <div className="space-y-2 text-[#5b5850]">
            <Link href="/projects" className="block hover:text-[#1c1b18]">Console</Link>
            <Link href="/playground" className="block hover:text-[#1c1b18]">Playground</Link>
            <Link href="/docs" className="block hover:text-[#1c1b18]">Docs</Link>
          </div>
        </div>
        <div className="text-[14px]">
          <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Platform</div>
          <div className="space-y-2 text-[#5b5850]">
            <a href="#train" className="block hover:text-[#1c1b18]">Train</a>
            <a href="#evaluate" className="block hover:text-[#1c1b18]">Evaluate</a>
            <a href="#serve" className="block hover:text-[#1c1b18]">Serve</a>
          </div>
        </div>
        <div className="text-[14px]">
          <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Follow</div>
          <div className="space-y-2 text-[#5b5850]">
            <a href={X_URL} target="_blank" rel="noopener noreferrer" className="flex items-center gap-2 hover:text-[#1c1b18]">
              <XIcon size={14} /> @Ancore_si
            </a>
          </div>
        </div>
      </div>
      <div className="mx-auto flex max-w-6xl justify-between border-t border-[#e7e4dc] px-6 py-5 text-[12px] text-[#9a958a]">
        <span>© 2026 Ancore</span>
        <span className="font-mono">Built on one GTX 1660 Super</span>
      </div>
      <div aria-hidden className="select-none overflow-hidden text-center font-serif text-[22vw] leading-[0.75] tracking-tighter text-[#ebe7dd]">
        Ancore
      </div>
    </footer>
  );
}
