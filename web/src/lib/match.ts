/** Sensible first picks for forms that use pushed code: an environment, the grader and agent of the same name,
 * and datasets named after it (math env -> math grader -> math-train / math). Avoids pairing a math environment
 * with story data, which can only fail. */
export interface CodePick { env: string; grader: string; agent: string; train: string; tasks: string }

type Ds = { name: string; kind: string; status: string };

export function pickCode(comps: Record<string, string[]> | undefined, datasets: Ds[] | null | undefined): CodePick {
  const envs = comps?.environments ?? [];
  const graders = comps?.graders ?? [];
  const agents = comps?.agents ?? [];
  const ready = (datasets ?? []).filter((d) => d.status === "ready");
  const has = (name: string, kind?: string) => ready.some((d) => d.name.toLowerCase().includes(name.toLowerCase()) && (!kind || d.kind === kind));
  const score = (e: string) => (graders.includes(e) ? 2 : 0) + (agents.includes(e) ? 1 : 0) + (has(e, "train") ? 2 : 0) + (has(e, "eval") ? 2 : 0);
  const env = [...envs].sort((a, b) => score(b) - score(a))[0] ?? "";
  const named = (kind: string) =>
    ready.find((d) => d.kind === kind && env && d.name.toLowerCase() === env.toLowerCase())?.name
    ?? ready.find((d) => d.kind === kind && env && d.name.toLowerCase().startsWith(env.toLowerCase()))?.name
    ?? ready.find((d) => d.kind === kind && env && d.name.toLowerCase().includes(env.toLowerCase()))?.name
    ?? ready.find((d) => d.kind === kind)?.name ?? "";
  return {
    env,
    grader: graders.includes(env) ? env : graders[0] ?? "",
    agent: agents.includes(env) ? env : agents[0] ?? "",
    train: named("train"),
    tasks: named("eval"),
  };
}
