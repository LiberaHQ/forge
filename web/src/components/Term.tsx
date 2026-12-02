// A word with a dotted underline that explains itself on hover or focus: for the platform's jargon.

import type { ReactNode } from "react";

export const GLOSSARY: Record<string, string> = {
  sft: "Supervised fine-tuning: the model learns to copy the example answers in your dataset.",
  grpo: "Reinforcement learning: the model tries several answers, your grader scores them, and it learns from the best ones.",
  distillation: "A small model learns from a bigger \"teacher\" model's answers.",
  opsd: "On-policy self-distillation: the model improves from hints on its own attempts.",
  checkpoint: "A saved copy of what the model learned at one point in training. You deploy checkpoints.",
  promote: "A one-time test load of a checkpoint on the GPU, to make sure it works before you deploy it.",
  adapter: "The small set of weights training produces (LoRA). It sits on top of the base model, so many fit on one GPU.",
  "base model": "The open model you start from, like Qwen3-0.6B. Training adapts it to your data.",
  serving: "Keeping your deployed models loaded on a GPU so they can answer. Billed per hour while on.",
  deployment: "A model with a name your apps can call, like project/support-bot, through the API.",
  gateway: "The API that answers requests to your deployments, compatible with OpenAI and Anthropic clients.",
  eval: "A test: your model answers your tasks and a grader scores each answer.",
  agent: "Your code that talks to the model during an eval (prompts, tools, turns).",
  environment: "Your code that sets up each task and what the agent can do.",
  grader: "Your code that scores an answer from 0 to 1. GRPO uses it as the reward.",
  jsonl: "A text file with one JSON object per line. Each line is one example.",
  router: "One model name in front of several deployments, splitting traffic between them.",
  credits: "Your prepaid balance in USD. GPU time and model requests are paid from it.",
  workflow: "Steps that run in order without you: train, evaluate, and deploy only if the score passes a gate.",
};

export function Term({ t, children }: { t: string; children?: ReactNode }) {
  const text = GLOSSARY[t.toLowerCase()];
  if (!text) return <>{children ?? t}</>;
  return (
    <span tabIndex={0} className="group relative cursor-help underline decoration-zinc-400 decoration-dotted underline-offset-4 outline-none">
      {children ?? t}
      <span role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-40 mb-2 hidden w-64 -translate-x-1/2 rounded-lg bg-zinc-900 px-3 py-2 text-left text-xs font-normal leading-relaxed text-white shadow-lg group-hover:block group-focus:block dark:bg-zinc-700">
        {text}
      </span>
    </span>
  );
}
