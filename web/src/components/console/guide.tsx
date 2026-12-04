"use client";

// Helps people find their way: the project overview with its getting-started checklist, and the map of what each
// page is for.

import Link from "next/link";
import { useParams } from "next/navigation";
import { ActionLink, Card } from "@/components/ui";
import type { Dataset, Deployment, Run } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { setLocal, useLocal } from "@/lib/project";
import { ActivityRow, useActivity } from "./activity";
import { PageHeader } from "./pages";

interface Credits { enabled: boolean; exempt: boolean; balance_usd: number }
interface Serving { state: "serving" | "starting" | "stopping" | "off" }

interface Step { key: string; title: string; body: string; href: string; cta: string; done: boolean; busy?: string }

const TRAIN = new Set(["sft", "grpo", "distill", "opsd", "decision"]);

/** The steps from an empty project to chatting with your own model, each ticked off from what's really there. */
function useSteps(pid: string): Step[] | null {
  const { data: credits } = useApi<Credits>("/v1/credits", 30000);
  const { data: datasets } = useApi<Dataset[]>(`/v1/projects/${pid}/datasets`, 15000);
  const { data: runs } = useApi<Run[]>(`/v1/projects/${pid}/runs`, 10000);
  const { data: deps } = useApi<Deployment[]>(`/v1/projects/${pid}/deployments`, 10000);
  const { data: serving } = useApi<Serving>("/v1/serving", 10000);
  const { data: convs } = useApi<{ total: number }>(`/v1/projects/${pid}/conversations?limit=1`, 30000);
  if (!credits || !datasets || !runs || !deps || !serving) return null;

  const trains = runs.filter((r) => TRAIN.has(r.kind));
  const training = trains.find((r) => ["queued", "provisioning", "running"].includes(r.status));
  const trained = trains.some((r) => r.status === "succeeded");
  const evals = runs.filter((r) => r.kind === "eval");
  const evaluating = evals.find((r) => ["queued", "provisioning", "running"].includes(r.status));
  const p = `/projects/${pid}`;
  const steps: Step[] = [];
  if (credits.enabled && !credits.exempt) {
    steps.push({
      key: "credit", title: "Add credit", href: "/credits", cta: "Add credit",
      body: "GPU time and model requests are paid from your balance. Top up with USDC; you only pay for what you use.",
      done: credits.balance_usd > 0,
    });
  }
  steps.push(
    {
      key: "data", title: "Upload a dataset", href: `${p}/datasets`, cta: "Upload a dataset",
      body: "The examples your model learns from: a .jsonl file with one chat per line. There's a sample to copy.",
      done: datasets.some((d) => d.status === "ready"),
    },
    {
      key: "train", title: "Train a model", href: `${p}/training`, cta: "Start training",
      body: "Fine-tune a base model on your dataset. You'll see the time and cost before it starts.",
      done: trained, busy: training ? `run ${training.id.slice(0, 8)} is ${training.status}` : undefined,
    },
    {
      key: "eval", title: "Check it with an eval", href: `${p}/evals`, cta: "Run an eval",
      body: "Score the trained model against the base model on your own tasks, so you know training helped. Optional.",
      done: evals.some((r) => r.status === "succeeded"), busy: evaluating ? `eval ${evaluating.id.slice(0, 8)} is ${evaluating.status}` : undefined,
    },
    {
      key: "deploy", title: "Deploy it", href: `${p}/models`, cta: "Deploy a model",
      body: "Promote the finished checkpoint and deploy it, so it gets a name your apps and Chat can call.",
      done: deps.length > 0,
    },
    {
      key: "serve", title: "Start serving", href: `${p}/inference`, cta: "Start serving",
      body: "Load your deployments onto the GPU. Takes about 2 minutes; you pay per hour while it's on.",
      done: serving.state === "serving", busy: serving.state === "starting" ? "starting now" : undefined,
    },
    {
      key: "chat", title: "Chat with your model", href: "/chat", cta: "Open Chat",
      body: "Talk to it in Chat, or call it from your app with the OpenAI-compatible API.",
      done: (convs?.total ?? 0) > 0,
    },
  );
  return steps;
}

export function GettingStarted({ pid, compact = false }: { pid: string; compact?: boolean }) {
  const steps = useSteps(pid);
  const hidden = useLocal(`ancore.guide.${pid}`) === "hidden";
  const barHidden = useLocal(`ancore.guidebar.${pid}`) === "hidden";
  if (!steps || (compact && barHidden)) return null;
  const done = steps.filter((s) => s.done).length;
  const next = steps.find((s) => !s.done);
  if (!next) return null;  // all done: nothing to guide
  if (compact || hidden) {
    return (
      <div className="mb-6 flex flex-wrap items-center gap-3 rounded-xl border border-zinc-200 bg-white px-4 py-3 text-sm dark:border-[#25272d] dark:bg-[#1c1d22]">
        <Progress done={done} total={steps.length} />
        <span className="text-zinc-600 dark:text-zinc-300">Next: <b className="text-zinc-900 dark:text-zinc-100">{next.title}</b></span>
        <span className="ml-auto flex items-center gap-3">
          <ActionLink href={next.href}>{next.cta}</ActionLink>
          {compact ? <Link href={`/projects/${pid}`} className="text-zinc-500 hover:text-zinc-800">All steps</Link>
            : <button className="text-zinc-500 hover:text-zinc-800" onClick={() => setLocal(`ancore.guide.${pid}`, "shown")}>Show all steps</button>}
          {compact && <button aria-label="Hide the getting-started bar" title="Hide (it stays on the project's Overview)"
            className="text-zinc-400 hover:text-zinc-700" onClick={() => setLocal(`ancore.guidebar.${pid}`, "hidden")}>✕</button>}
        </span>
      </div>
    );
  }
  return (
    <Card title={<span className="flex items-center gap-3">Getting started <Progress done={done} total={steps.length} /></span>}
      actions={<button className="text-sm text-zinc-500 hover:text-zinc-800" onClick={() => setLocal(`ancore.guide.${pid}`, "hidden")}>Hide</button>}>
      <ol className="space-y-1">
        {steps.map((s, i) => {
          const isNext = s === next;
          return (
            <li key={s.key} className={`flex items-start gap-4 rounded-lg px-3 py-3 ${isNext ? "bg-ember-50 dark:bg-ember-500/10" : ""}`}>
              <span className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
                s.done ? "bg-green-600 text-white" : isNext ? "bg-ember-500 text-white" : "border border-zinc-300 text-zinc-500"}`}>
                {s.done ? "✓" : i + 1}
              </span>
              <div className="min-w-0 flex-1">
                <div className={`text-[15px] font-medium ${s.done ? "text-zinc-500 line-through decoration-zinc-300" : ""}`}>{s.title}</div>
                {!s.done && <div className="mt-0.5 text-sm text-zinc-500">{s.body}</div>}
                {s.busy && <div className="mt-1 text-sm text-blue-700 dark:text-blue-300">In progress: {s.busy}</div>}
              </div>
              {!s.done && (isNext ? <ActionLink href={s.href}>{s.cta}</ActionLink>
                : <Link href={s.href} className="shrink-0 text-sm text-zinc-500 hover:text-zinc-900 hover:underline">Open</Link>)}
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

function Progress({ done, total }: { done: number; total: number }) {
  return (
    <span className="flex items-center gap-2 text-sm font-normal text-zinc-500">
      <span className="h-1.5 w-24 overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-700">
        <span className="block h-full rounded-full bg-ember-500" style={{ width: `${(done / total) * 100}%` }} />
      </span>
      {done} of {total} done
    </span>
  );
}

/** What each page is for: the overview's map of the project. */
export const PAGES: { key: string; label: string; path: string; body: string; docs: string }[] = [
  { key: "datasets", label: "Datasets", path: "datasets", body: "Examples to train on and test with.", docs: "datasets" },
  { key: "training", label: "Training", path: "training", body: "Fine-tune a base model on your data.", docs: "training" },
  { key: "evals", label: "Evals", path: "evals", body: "Score models on your own tasks.", docs: "evals" },
  { key: "models", label: "Models", path: "models", body: "Trained checkpoints, ready to promote and deploy.", docs: "checkpoints" },
  { key: "inference", label: "Inference", path: "inference", body: "Serving on the GPU and your deployments.", docs: "deployments" },
  { key: "workflows", label: "Workflows", path: "workflows", body: "Train, test and deploy in one go, behind a quality gate.", docs: "workflows" },
  { key: "code", label: "Code", path: "code", body: "Your agent, environment and grader.", docs: "projects" },
  { key: "routers", label: "Routers", path: "routers", body: "One model name over several deployments.", docs: "routers" },
  { key: "conversations", label: "Conversations", path: "conversations", body: "Every request to your models, scored and searchable.", docs: "online-evals" },
  { key: "secrets", label: "Secrets", path: "secrets", body: "API keys your code needs while it runs.", docs: "projects" },
  { key: "collections", label: "Collections", path: "collections", body: "Group runs, checkpoints and datasets.", docs: "projects" },
];

export function ProjectOverview() {
  const pid = useParams<{ id: string }>().id;
  const { items } = useActivity();
  const mine = items.filter((i) => i.project_id === pid).slice(0, 6);
  return (
    <>
      <PageHeader title="Overview" sub="Where this project is, what's running, and where everything lives." />
      <div className="space-y-6">
        <GettingStarted pid={pid} />
        <Card title="What's happening">
          {mine.length === 0 ? <p className="text-sm text-zinc-500">Nothing running right now. Runs, deploys and workflows show up here while they work and for 2 hours after they finish.</p> : (
            <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">{mine.map((i) => <ActivityRow key={i.id} item={i} />)}</ul>
          )}
        </Card>
        <Card title="Everything in this project">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {PAGES.map((p) => (
              <Link key={p.key} href={`/projects/${pid}/${p.path}`}
                className="rounded-lg border border-zinc-200 px-4 py-3 transition hover:border-ember-500/50 hover:bg-ember-50/40 dark:border-[#2c2e35] dark:hover:bg-ember-500/5">
                <div className="text-[15px] font-medium">{p.label}</div>
                <div className="mt-0.5 text-sm text-zinc-500">{p.body}</div>
              </Link>
            ))}
          </div>
        </Card>
      </div>
    </>
  );
}
