"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { ActionLink, Badge, Button, Card, Empty, ErrorNote, inputCls } from "@/components/ui";
import { api, post, type Checkpoint, type Run, type Secret } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { PageHeader } from "./pages";
import { Icons } from "./icons";

const TRAIN_KINDS = new Set(["sft", "grpo", "distill", "opsd", "decision"]);
const ACTIVE = new Set(["queued", "provisioning", "running"]);

type HfConfig = { org: string | null; configured: boolean };
type TokenMode = "platform" | "secret";

function ago(iso: string) {
  const s = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function HuggingFacePage() {
  const pid = useParams<{ id: string }>().id;
  const { data: runs, reload: reloadRuns } = useApi<Run[]>(`/v1/projects/${pid}/runs`);
  const { data: secrets, reload: reloadSecrets } = useApi<Secret[]>(`/v1/projects/${pid}/secrets`);
  const { data: hfCfg } = useApi<HfConfig>("/v1/huggingface/config");

  const [cksByRun, setCksByRun] = useState<Record<string, Checkpoint[]>>({});
  const [checkpointId, setCheckpointId] = useState("");
  const [mode, setMode] = useState<TokenMode>("platform");
  const [modelName, setModelName] = useState("");
  const [customRepo, setCustomRepo] = useState("");
  const [customToken, setCustomToken] = useState("");
  const [isPrivate, setIsPrivate] = useState(true);
  const [commitMessage, setCommitMessage] = useState("");
  const [modelCard, setModelCard] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const trainedRuns = useMemo(
    () => (runs ?? []).filter((r) => TRAIN_KINDS.has(r.kind) && r.status === "succeeded"),
    [runs],
  );
  const hfRuns = useMemo(
    () => (runs ?? []).filter((r) => r.kind === "hf_deploy"),
    [runs],
  );
  const hasActive = hfRuns.some((r) => ACTIVE.has(r.status));
  const hasSavedSecret = (secrets ?? []).some((s) => s.key === "HF_TOKEN");
  const platformAvailable = Boolean(hfCfg?.configured && hfCfg?.org);

  useEffect(() => {
    if (hfCfg && !platformAvailable) setMode("secret");
  }, [hfCfg, platformAvailable]);

  useEffect(() => {
    trainedRuns.forEach((r) => {
      api<Checkpoint[]>(`/v1/runs/${r.id}/checkpoints`).then((rows) => {
        setCksByRun((m) => ({ ...m, [r.id]: rows.filter((x) => x.r2_prefix.startsWith("runs/")) }));
      });
    });
  }, [trainedRuns]);

  const checkpointOptions = useMemo(
    () =>
      trainedRuns.flatMap((r) =>
        (cksByRun[r.id] ?? []).map((c) => ({
          checkpoint: c,
          run: r,
          label: `${c.id.slice(0, 8)} · ${r.kind}@${r.id.slice(0, 8)} · ${String(r.spec.model ?? "")} (step ${c.step})`,
        })),
      ),
    [trainedRuns, cksByRun],
  );

  useEffect(() => {
    if (!checkpointId && checkpointOptions.length > 0) {
      setCheckpointId(checkpointOptions[0].checkpoint.id);
    }
  }, [checkpointId, checkpointOptions]);

  useEffect(() => {
    if (!hasActive) return;
    const t = setInterval(() => reloadRuns(), 3000);
    return () => clearInterval(t);
  }, [hasActive, reloadRuns]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    setNotice(null);
    if (!checkpointId) {
      setErr("Select a trained checkpoint first.");
      return;
    }
    const target = mode === "platform" ? modelName.trim() : customRepo.trim();
    if (!target) {
      setErr(mode === "platform" ? "Enter a model name." : "Enter a Hugging Face repository (e.g. user/model).");
      return;
    }
    if (mode === "secret" && !hasSavedSecret && !customToken.trim()) {
      setErr("Enter your Hugging Face write token (or save HF_TOKEN in Secrets).");
      return;
    }

    setBusy(true);
    try {
      const job = await post<Run>(`/v1/checkpoints/${checkpointId}/huggingface`, {
        repo_id: target,
        private: mode === "platform" ? false : isPrivate,
        token_source: mode,
        ...(mode === "secret" && customToken.trim() ? { token: customToken.trim() } : {}),
        ...(commitMessage.trim() ? { commit_message: commitMessage.trim() } : {}),
        ...(modelCard.trim() ? { model_card: modelCard.trim() } : {}),
      });
      const resolved = String((job.spec as Record<string, unknown>).repo_id ?? target);
      setNotice(`Queued Hugging Face deployment (${job.id.slice(0, 8)}) → ${resolved}`);
      setModelName("");
      setCustomRepo("");
      setCustomToken("");
      setCommitMessage("");
      setModelCard("");
      reloadRuns();
      if (mode === "secret" && customToken.trim()) reloadSecrets();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function cancelRun(runId: string) {
    try {
      await post(`/v1/runs/${runId}/cancel`);
      reloadRuns();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <>
      <PageHeader
        title="Hugging Face"
        sub="Push trained LoRA checkpoints to Hugging Face Hub using the platform organization or your own token and repo."
      />

      <div className="mb-6 rounded-lg border border-zinc-200 bg-white p-4 text-sm text-zinc-600 dark:border-[#2a2d35] dark:bg-[#16171b] dark:text-zinc-300">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 text-zinc-800 dark:text-zinc-200">
            <Icons.huggingface />
          </span>
          <div className="space-y-1.5">
            <p className="font-medium text-zinc-900 dark:text-zinc-100">
              What is Hugging Face Hub?
            </p>
            <p className="leading-relaxed">
              Hugging Face Hub is the open platform for hosting, versioning, and sharing machine learning models.
              Deploying here publishes your checkpoint&apos;s LoRA adapter weights, tokenizer files, and an
              auto-generated <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-xs dark:bg-zinc-800">README.md</code> model
              card (tagged with the base model and training metrics) directly to a Hugging Face repository.
            </p>
            <p className="text-xs text-zinc-500">
              Uploads run in the background without needing a GPU · Repositories default to private · Load anywhere with{" "}
              <code className="font-mono">peft</code>, <code className="font-mono">transformers</code>, or vLLM.
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-6">
        <Card title="Deploy a custom model">
          {runs !== null && checkpointOptions.length === 0 ? (
            <Empty
              title="No stored checkpoints yet"
              action={<ActionLink href={`/projects/${pid}/training`}>Start a training run</ActionLink>}
            >
              Finish a training run first so its LoRA checkpoint can be pushed to Hugging Face Hub.
            </Empty>
          ) : (
            <form onSubmit={submit} className="space-y-5">
              <div>
                <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                  Checkpoint
                </label>
                <select
                  className={inputCls}
                  value={checkpointId}
                  onChange={(e) => setCheckpointId(e.target.value)}
                >
                  {checkpointOptions.map((o) => (
                    <option key={o.checkpoint.id} value={o.checkpoint.id}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                  Destination &amp; token
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <button
                    type="button"
                    disabled={!platformAvailable}
                    onClick={() => setMode("platform")}
                    className={`rounded-lg border p-3.5 text-left transition ${
                      mode === "platform"
                        ? "border-ember-500 bg-ember-50/50 dark:bg-ember-500/10"
                        : "border-zinc-200 hover:border-zinc-300 dark:border-[#2a2d35]"
                    } ${!platformAvailable ? "cursor-not-allowed opacity-50" : ""}`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium">
                        {hfCfg?.org ? `Push to ${hfCfg.org}` : "Platform organization"}
                      </span>
                      {platformAvailable && <Badge status="ready" />}
                    </div>
                    <p className="mt-1 text-xs text-zinc-500">
                      {platformAvailable
                        ? `Choose a model name and publish under ${hfCfg?.org}/<name> using the platform token.`
                        : "Platform HF organization/token is not configured."}
                    </p>
                  </button>

                  <button
                    type="button"
                    onClick={() => setMode("secret")}
                    className={`rounded-lg border p-3.5 text-left transition ${
                      mode === "secret"
                        ? "border-ember-500 bg-ember-50/50 dark:bg-ember-500/10"
                        : "border-zinc-200 hover:border-zinc-300 dark:border-[#2a2d35]"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium">Use my own token &amp; repo</span>
                      {hasSavedSecret && <Badge status="saved" />}
                    </div>
                    <p className="mt-1 text-xs text-zinc-500">
                      Push to any Hugging Face user or org repo using your own write token.
                    </p>
                  </button>
                </div>
              </div>

              {mode === "platform" ? (
                <div>
                  <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Model name
                  </label>
                  <div className="flex items-center rounded-md border border-zinc-200 bg-white focus-within:border-zinc-400 dark:border-[#2a2d35] dark:bg-[#16171b]">
                    <span className="border-r border-zinc-200 px-3 py-2 font-mono text-sm text-zinc-500 dark:border-[#2a2d35]">
                      {hfCfg?.org}/
                    </span>
                    <input
                      className="w-full bg-transparent px-3 py-2 font-mono text-sm outline-none"
                      placeholder="my-custom-model"
                      value={modelName}
                      onChange={(e) => setModelName(e.target.value)}
                    />
                  </div>
                </div>
              ) : (
                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                      Hugging Face repository
                    </label>
                    <input
                      className={inputCls}
                      placeholder="username/my-custom-model"
                      value={customRepo}
                      onChange={(e) => setCustomRepo(e.target.value)}
                    />
                  </div>
                  <div>
                    <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                      Hugging Face write token
                    </label>
                    <input
                      type="password"
                      className={inputCls}
                      placeholder={hasSavedSecret ? "Using saved HF_TOKEN (enter to replace)" : "hf_..."}
                      value={customToken}
                      onChange={(e) => setCustomToken(e.target.value)}
                    />
                  </div>
                </div>
              )}

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Visibility
                  </label>
                  {mode === "platform" ? (
                    <div className="flex items-center gap-2 py-1.5 text-sm text-zinc-600 dark:text-zinc-300">
                      <span className="rounded-md border border-zinc-900 bg-zinc-900 px-3 py-1 text-xs font-medium text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-900">
                        Public
                      </span>
                      <span className="text-xs text-zinc-500">
                        Platform repositories are always public (use your own token for private repos).
                      </span>
                    </div>
                  ) : (
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => setIsPrivate(true)}
                        className={`rounded-md border px-3 py-1.5 text-sm ${
                          isPrivate
                            ? "border-zinc-900 bg-zinc-900 text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-900"
                            : "border-zinc-200 text-zinc-600 dark:border-[#2a2d35] dark:text-zinc-400"
                        }`}
                      >
                        Private
                      </button>
                      <button
                        type="button"
                        onClick={() => setIsPrivate(false)}
                        className={`rounded-md border px-3 py-1.5 text-sm ${
                          !isPrivate
                            ? "border-zinc-900 bg-zinc-900 text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-900"
                            : "border-zinc-200 text-zinc-600 dark:border-[#2a2d35] dark:text-zinc-400"
                        }`}
                      >
                        Public
                      </button>
                    </div>
                  )}
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Commit message (optional)
                  </label>
                  <input
                    className={inputCls}
                    placeholder="ancore: upload LoRA adapter"
                    value={commitMessage}
                    onChange={(e) => setCommitMessage(e.target.value)}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1.5 flex items-baseline justify-between">
                  <label className="block text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Model card details (optional)
                  </label>
                  <span className="text-xs text-zinc-400">
                    Markdown for README.md (base_model &amp; peft tags are added automatically)
                  </span>
                </div>
                <textarea
                  rows={4}
                  className={inputCls}
                  placeholder="Describe the training dataset, intended use, evaluation results, or limitations..."
                  value={modelCard}
                  onChange={(e) => setModelCard(e.target.value)}
                />
              </div>

              <ErrorNote error={err} />
              {notice && (
                <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:border-emerald-900/40 dark:bg-emerald-950/30 dark:text-emerald-300">
                  {notice}
                </div>
              )}

              <div className="flex justify-end">
                <Button type="submit" disabled={busy}>
                  {busy ? "Queuing…" : "Push to Hugging Face"}
                </Button>
              </div>
            </form>
          )}
        </Card>

        <Card title="Deployment history">
          {runs === null ? (
            <Empty>Loading…</Empty>
          ) : hfRuns.length === 0 ? (
            <Empty title="No Hugging Face deployments yet">
              Pushed checkpoints will appear here with live status and a direct link to the Hugging Face repository.
            </Empty>
          ) : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-zinc-500">
                <tr>
                  <th className="pb-2">Repository</th>
                  <th>Status</th>
                  <th>Visibility</th>
                  <th>Token</th>
                  <th>Checkpoint</th>
                  <th>Started</th>
                  <th />
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-[#25272d]">
                {hfRuns.map((r) => {
                  const spec = r.spec as Record<string, unknown>;
                  const repoId = String(spec.repo_id ?? "");
                  const url = (r.result as Record<string, unknown> | null)?.url as string | undefined;
                  const priv = Boolean(spec.private ?? true);
                  const src = String(spec.token_source ?? "auto");
                  const ckpt = String(spec.checkpoint_id ?? "").slice(0, 8);
                  return (
                    <tr key={r.id}>
                      <td className="py-2.5">
                        {url ? (
                          <a
                            href={url}
                            target="_blank"
                            rel="noreferrer"
                            className="font-mono font-medium text-ember-500 hover:underline"
                          >
                            {repoId} ↗
                          </a>
                        ) : (
                          <span className="font-mono">{repoId}</span>
                        )}
                        {r.error && <div className="mt-0.5 text-xs text-red-600">{r.error}</div>}
                      </td>
                      <td><Badge status={r.status} /></td>
                      <td className="text-zinc-600">{priv ? "private" : "public"}</td>
                      <td className="text-zinc-600">
                        {src === "platform" ? (hfCfg?.org ?? "platform") : src === "secret" ? "own token" : "auto"}
                      </td>
                      <td className="font-mono text-xs text-zinc-600">
                        {ckpt} · {String(spec.model ?? "")}
                      </td>
                      <td className="text-zinc-500">{ago(r.created_at)}</td>
                      <td className="text-right space-x-3">
                        <Link href={`/runs/${r.id}`} className="text-xs font-medium text-zinc-600 hover:underline">
                          Logs
                        </Link>
                        {ACTIVE.has(r.status) && (
                          <button
                            type="button"
                            onClick={() => cancelRun(r.id)}
                            className="text-xs text-red-600 hover:underline"
                          >
                            Cancel
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    </>
  );
}
