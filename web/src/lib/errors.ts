// Turns the raw error text the API, the worker or the GPU produce into a plain sentence and the one thing to do
// next. The raw text stays available under "Details".

export interface Explained {
  title: string;           // what happened, in plain words
  hint?: string;           // why, or what to change
  action?: { label: string; href: string };
  ours?: boolean;          // our side, not something the person did: GPU charges for it are refunded
}

/** Where a project page lives, when we know the project (else the projects list). */
function inProject(pid: string | null, page: string): string {
  return pid ? `/projects/${pid}/${page}` : "/projects";
}

type Rule = [RegExp, (m: RegExpMatchArray, pid: string | null) => Explained];

const RULES: Rule[] = [
  [/can't reach the api|failed to fetch|networkerror/i, () => ({
    title: "Ancore isn't answering right now.",
    hint: "Check your internet connection. If it's fine, the platform may be restarting: try again in a minute.",
  })],
  [/out of credit|not enough credit|add credit|credit.*(ran out|low)|402/i, () => ({
    title: "You don't have enough credit for this.",
    hint: "GPU work and model requests are paid from your credit balance.",
    action: { label: "Add credit", href: "/credits" },
  })],
  [/estimated at \$([\d.]+) of credit/i, (m) => ({
    title: `This needs about $${m[1]} of credit, more than you have.`,
    hint: "Add credit, or make the run smaller (fewer max_steps or a smaller dataset).",
    action: { label: "Add credit", href: "/credits" },
  })],
  [/monthly budget/i, () => ({
    title: "Your workspace reached its monthly GPU budget.",
    hint: "An owner can raise the budget, or new GPU runs wait until next month.",
    action: { label: "Usage & billing", href: "/billing" },
  })],
  [/serving is off|start (it|serving) on the inference page|deployment is offline|the serving machine is off/i, (_m, pid) => ({
    title: "Serving is off for your workspace, so models can't answer yet.",
    hint: "Start serving on the Inference page. It takes about 2 minutes.",
    action: { label: "Start serving", href: inProject(pid, "inference") },
  })],
  [/deployment is provisioning|still loading/i, () => ({
    title: "This model is still loading onto the GPU.",
    hint: "It's usually ready within a minute or two. Try again shortly.",
  })],
  [/this serving machine runs ([^;]+); the checkpoint was trained on (\S+)/i, (m, pid) => ({
    title: `This model was trained on ${m[2]}, but serving runs ${m[1]}.`,
    hint: "Deploy a checkpoint trained on the same base model, or switch serving's base model when nobody else is serving.",
    action: { label: "Open Inference", href: inProject(pid, "inference") },
  })],
  [/checkpoint is not promoted|promote (it|the checkpoint) first/i, (_m, pid) => ({
    title: "This checkpoint has to be promoted before it can be deployed.",
    hint: "Promoting test-loads it on the GPU once. Do it on the Models page.",
    action: { label: "Open Models", href: inProject(pid, "models") },
  })],
  [/rsync|broken pipe|connection refused|ssh|connection reset|timed out|unreachable|gpu machine/i, () => ({
    title: "The GPU machine didn't answer in time.",
    hint: "This is on our side, not a problem with your data or settings. GPU time for it is refunded. Try again; if it keeps happening, the GPU pool may be busy or restarting.",
    ours: true,
  })],
  [/cuda out of memory|outofmemory|out of memory|oom/i, () => ({
    title: "The model didn't fit in the GPU's memory.",
    hint: "Lower per_device_batch_size (or max_seq_len) in the spec and run it again.",
    action: { label: "How to size a run", href: "/docs/training" },
  })],
  [/keyerror: '(\w+)'/i, (m) => ({
    title: `Your data is missing the "${m[1]}" field this run needs.`,
    hint: "Check that the dataset matches the run type: SFT uses messages, GRPO uses prompts your environment understands.",
    action: { label: "Dataset formats", href: "/docs/datasets" },
  })],
  [/dataset[^.]*not (found|ready)|no dataset|unknown dataset/i, (_m, pid) => ({
    title: "The run can't find its dataset.",
    hint: "Upload it on the Datasets page (or check the name in the spec), then start the run again.",
    action: { label: "Open Datasets", href: inProject(pid, "datasets") },
  })],
  [/secret[^.]*(not found|missing|not set)|missing secret/i, (_m, pid) => ({
    title: "A secret the run needs isn't set.",
    hint: "Add it on the Secrets page under the exact name the spec uses.",
    action: { label: "Open Secrets", href: inProject(pid, "secrets") },
  })],
  [/no code|bundle|version:latest|ancore\.yaml|no project version/i, (_m, pid) => ({
    title: "This needs your project's code (agent, environment, grader).",
    hint: "Upload a zip of your project or push it with the CLI.",
    action: { label: "Open Code", href: inProject(pid, "code") },
  })],
  [/max runtime|ran too long|runtime limit|max_cost/i, () => ({
    title: "The run hit its time or cost limit and was stopped.",
    hint: "Lower max_steps, or ask an owner to raise the limit for this GPU.",
    action: { label: "About limits", href: "/docs/compute" },
  })],
  [/project not found/i, () => ({
    title: "This project doesn't exist or you can't open it.",
    hint: "It may have been deleted, or it belongs to another workspace or key.",
    action: { label: "All projects", href: "/projects" },
  })],
  [/not found/i, () => ({
    title: "We couldn't find that.",
    hint: "It may have been deleted, or it belongs to another project.",
    action: { label: "All projects", href: "/projects" },
  })],
  [/invalid api key|not authenticated|unauthori[sz]ed|401/i, () => ({
    title: "You've been signed out.",
    action: { label: "Sign in", href: "/login" },
  })],
  [/forbidden|not allowed|permission|only (owners|admins)|403/i, () => ({
    title: "Your role or key can't do this.",
    hint: "Ask a workspace owner or admin, or use a key with full access.",
  })],
  [/isn't valid json|invalid json|expecting value/i, () => ({
    title: "The spec isn't valid JSON.",
    hint: "Look for a missing comma or quote, or start again from the example.",
  })],
];

export function explain(raw: string, pid: string | null = null): Explained | null {
  for (const [re, f] of RULES) {
    const m = raw.match(re);
    if (m) return f(m, pid);
  }
  return null;
}
