// Sidebar order. Each page is src/docs/pages/<slug>.md; its first line is "# Title" and the second a one-line
// description.

export const NAV: { group: string; pages: string[] }[] = [
  { group: "Get started", pages: ["introduction", "quickstart", "concepts", "agents-md"] },
  { group: "Data", pages: ["datasets", "pipelines", "task-files"] },
  { group: "Training", pages: ["training", "sft", "grpo", "distillation", "opsd", "decision-models", "checkpoints"] },
  { group: "Evaluation", pages: ["evals", "graders", "judges", "harnesses", "tools-and-sandboxes", "custom-harnesses", "tracing"] },
  { group: "Serving", pages: ["deployments", "gateway", "routers", "online-evals", "metrics"] },
  { group: "Automation", pages: ["workflows"] },
  { group: "Platform", pages: ["projects", "teams", "compute", "rent-a-gpu", "credits", "billing", "self-hosting"] },
  { group: "Reference", pages: ["cli", "python-sdk", "rest-api", "mcp", "ancore-yaml"] },
];
