import Link from "next/link";
import type { ReactNode } from "react";

// Marketing homepage. Every number on it comes from real forge runs on the practice GPU
// (Qwen3-0.6B on a GTX 1660 Super), so nothing here is a made-up customer or claim.

const LOSS = [
  [5, 4.016], [10, 3.598], [15, 3.334], [20, 3.107], [25, 3.155], [30, 3.132], [35, 3.066], [40, 3.041],
  [45, 3.023], [50, 3.097], [55, 3.058], [60, 2.996], [65, 3.072], [70, 3.039], [75, 3.051], [80, 3.14],
  [85, 3.013], [90, 3.028], [95, 3.057], [100, 3.056], [105, 3.051], [110, 3.132], [115, 3.054], [120, 3.062],
  [125, 3.048],
] as const;

const EVALS = [
  { run: "2308a7e9", target: "Qwen/Qwen3-0.6B", note: "base", score: 0.8 },
  { run: "ed6bf369", target: "ckpt 4e463e1e", note: "GRPO, grader as reward", score: 0.767 },
  { run: "54ddd97d", target: "ckpt a8c4c8ec", note: "SFT on stories", score: 0.367 },
];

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
          intro="Bring examples or a grader, pick an open model, and forge rents the GPU time, trains a LoRA adapter, checkpoints as it goes and brings the weights home."
          items={[
            ["Supervised fine-tuning from your data.", "Upload chat or prompt/answer JSONL; every line is checked before and after upload, and a broken file names the exact line."],
            ["Reinforcement learning from your grader.", "GRPO samples several answers per prompt and learns from the scores your own Grader class gives them."],
            ["Survives a stopped machine.", "Checkpoints every 25 steps and resumes automatically, with time and cost limits that stop runaway jobs."],
          ]} />
        <Pillar id="evaluate" label="Evaluate" title="Measure what matters to you."
          intro="Write an Agent, an Environment and a Grader in plain Python. forge runs them against any model or checkpoint and keeps every trace."
          items={[
            ["Your evals, not a leaderboard.", "Register classes in forge.yaml; the same code scores base models, checkpoints and, during GRPO, training samples."],
            ["Every answer is inspectable.", "Per-task scores in Postgres, full traces in storage, a failed-only trace viewer and task-by-task comparison of any two runs."],
            ["Your code runs without your secrets.", "Eval code ships as a hashed bundle and runs in its own process with no platform keys, under a per-task time limit."],
          ]} />
        <Pillar id="serve" label="Serve" title="Production endpoints in minutes."
          intro="Promote a checkpoint, deploy it, and call it like any OpenAI model with your forge key, as <project>/<name>."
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
      <svg width="26" height="20" viewBox="0 0 26 20" aria-hidden className="text-[#d9541e]">
        <path d="M2 4h17l5 4h-6v3.5c0 2.5-2 4.5-4.5 4.5H11l2 3H6l2-3H6.5C4 16 2 14 2 11.5z" fill="currentColor" />
      </svg>
      <span className="font-serif text-[22px] leading-none tracking-tight">forge</span>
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
        <Link href="/" aria-label="forge home"><Logo /></Link>
        <nav className="hidden gap-7 text-[14px] text-[#5b5850] md:flex">
          {links.map(([l, h]) => <a key={h} href={h} className="hover:text-[#1c1b18]">{l}</a>)}
          <a href="http://localhost:8800/docs" className="hover:text-[#1c1b18]">API docs</a>
        </nav>
        <Link href="/projects" className="rounded-full bg-[#1c1b18] px-4 py-2 text-[13px] font-medium text-white hover:bg-[#3a3833]">
          Open console
        </Link>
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
          Train, evaluate and serve open models on GPUs you rent, with your own data, your own graders and an
          OpenAI-compatible endpoint at the end.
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
      <SectionHead label="forge platform" title="One loop: train, evaluate, serve, improve">
        forge is one platform for the whole life of a model you own: datasets, training runs, evals, checkpoints and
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
  const W = 520, H = 170, x0 = 5, x1 = 125, y0 = 2.9, y1 = 4.1;
  const sx = (x: number) => 36 + ((x - x0) / (x1 - x0)) * (W - 48);
  const sy = (y: number) => 10 + (1 - (y - y0) / (y1 - y0)) * (H - 34);
  const d = LOSS.map(([x, y], i) => `${i ? "L" : "M"}${sx(x).toFixed(1)},${sy(y).toFixed(1)}`).join("");
  const nav = [["Data", ["Datasets", "Models"]], ["Runs", ["Training", "Evals", "Compare"]], ["Deploy", ["Deployments", "Routers", "Playground"]]] as const;
  return (
    <div className="mx-auto mt-14 max-w-5xl overflow-hidden rounded-xl border border-[#e2ded4] bg-white shadow-[0_1px_0_#e7e4dc,0_20px_50px_-30px_rgba(28,27,24,0.35)]">
      <div className="flex items-center gap-2 border-b border-[#eeebe4] px-4 py-2.5">
        <span className="h-2.5 w-2.5 rounded-full bg-[#e7e4dc]" /><span className="h-2.5 w-2.5 rounded-full bg-[#e7e4dc]" />
        <span className="h-2.5 w-2.5 rounded-full bg-[#e7e4dc]" />
        <span className="ml-3 font-mono text-[11px] text-[#9a958a]">forge · worker-test</span>
      </div>
      <div className="grid md:grid-cols-[180px_1fr]">
        <aside className="hidden border-r border-[#eeebe4] p-4 text-[13px] md:block">
          {nav.map(([group, items]) => (
            <div key={group} className="mb-4">
              <div className="mb-1.5 font-medium text-[#1c1b18]">{group}</div>
              {items.map((i) => (
                <div key={i} className={`rounded px-2 py-1 ${i === "Training" ? "bg-[#f4f2ec] text-[#1c1b18]" : "text-[#7a756a]"}`}>{i}</div>
              ))}
            </div>
          ))}
        </aside>
        <div className="p-5">
          <div className="flex items-baseline justify-between">
            <div>
              <div className="font-mono text-[12px] text-[#9a958a]">sft · 125 steps · 2,000 stories</div>
              <div className="mt-0.5 text-[15px] font-medium">Training loss</div>
            </div>
            <span className="rounded-full bg-[#e8f3ea] px-2 py-0.5 text-[11px] font-medium text-[#2f7a3e]">succeeded</span>
          </div>
          <svg viewBox={`0 0 ${W} ${H}`} className="mt-3 w-full" role="img" aria-label="Training loss falling from 4.02 to 3.05 over 125 steps">
            {[3.0, 3.4, 3.8].map((t) => (
              <g key={t}>
                <line x1={36} x2={W - 12} y1={sy(t)} y2={sy(t)} stroke="#efece6" />
                <text x={30} y={sy(t)} dy="0.32em" textAnchor="end" fontSize="10" fill="#a29d91">{t.toFixed(1)}</text>
              </g>
            ))}
            {[5, 65, 125].map((t) => <text key={t} x={sx(t)} y={H - 6} textAnchor="middle" fontSize="10" fill="#a29d91">{t}</text>)}
            <path d={d} fill="none" stroke="#d9541e" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            <circle cx={sx(125)} cy={sy(3.048)} r="3.5" fill="#d9541e" stroke="white" strokeWidth="2" />
            <text x={sx(125) - 6} y={sy(3.048) - 10} textAnchor="end" fontSize="10.5" fill="#1c1b18">3.05</text>
          </svg>
          <table className="mt-4 w-full text-[13px]">
            <thead className="font-mono text-[10.5px] uppercase tracking-wider text-[#a29d91]">
              <tr className="border-b border-[#eeebe4]"><th className="pb-2 text-left font-normal">Eval</th><th className="text-left font-normal">Model</th>
                <th className="hidden text-left font-normal sm:table-cell">What</th><th className="text-right font-normal">math grader</th></tr>
            </thead>
            <tbody>
              {EVALS.map((e) => (
                <tr key={e.run} className="border-b border-[#f4f2ec] last:border-0">
                  <td className="py-2 font-mono text-[#2a5fb8]">{e.run}</td>
                  <td className="text-[#5b5850]">{e.target}</td>
                  <td className="hidden text-[#7a756a] sm:table-cell">{e.note}</td>
                  <td className="text-right font-mono">
                    <span className="mr-2 inline-block h-1.5 rounded-full bg-[#d9541e]/80 align-middle" style={{ width: `${e.score * 60}px` }} />
                    {e.score.toFixed(3)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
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
    ["$", "forge datasets upload wp.jsonl --name wp"],
    ["", "wp.jsonl: 2,030 valid rows, 1.9 MB · Dataset wp is ready with 2,030 rows."],
    ["$", "forge train run --model Qwen/Qwen3-0.6B --train-dataset wp"],
    ["", "Queued sft run dbc12e13 · step 20 loss 3.136 · adapter saved · succeeded"],
    ["$", "forge eval run --agent math --env math --grader math --dataset math --run 26dc165d"],
    ["", "mean score 0.767, pass rate 76.7%, 0 errors over 30 tasks"],
    ["$", "forge checkpoints promote --run 26dc165d && forge inference deploy --name math-model --run 26dc165d"],
    ["", "Checkpoint 4e463e1e is available · Deployment worker-test/math-model is ready"],
    ["$", "forge inference chat math-model \"What is 17 times 3?\""],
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
        Log in with your forge key, upload a dataset and queue a run. The worker takes it from there.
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
      <div className="mx-auto grid max-w-6xl gap-10 px-6 py-14 md:grid-cols-[1fr_auto_auto]">
        <div>
          <Logo />
          <p className="mt-3 max-w-xs text-[14px] text-[#7a756a]">Train, evaluate and serve your own open models.</p>
        </div>
        <div className="text-[14px]">
          <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.2em] text-[#9a958a]">Product</div>
          <div className="space-y-2 text-[#5b5850]">
            <Link href="/projects" className="block hover:text-[#1c1b18]">Console</Link>
            <Link href="/playground" className="block hover:text-[#1c1b18]">Playground</Link>
            <a href="http://localhost:8800/docs" className="block hover:text-[#1c1b18]">API docs</a>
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
      </div>
      <div className="mx-auto flex max-w-6xl justify-between border-t border-[#e7e4dc] px-6 py-5 text-[12px] text-[#9a958a]">
        <span>© 2026 forge</span>
        <span className="font-mono">Built on one GTX 1660 Super</span>
      </div>
      <div aria-hidden className="select-none overflow-hidden text-center font-serif text-[22vw] leading-[0.75] tracking-tighter text-[#ebe7dd]">
        forge
      </div>
    </footer>
  );
}
