// Small typed client for the Ancore API. The API key lives in this browser's
// localStorage (fine for a local console; Phase 4 moves to proper sessions).

export type RunStatus = "queued" | "provisioning" | "running" | "succeeded" | "failed" | "cancelled";

export interface Me { user_id: string; email: string; org_id: string; org_name: string }
export interface Project { id: string; name: string; created_at: string }
export interface Secret { key: string; created_at: string; updated_at: string }
export interface Dataset {
  id: string; project_id: string; name: string; kind: "train" | "eval";
  status: "pending" | "ready" | "failed"; row_count: number | null; r2_key: string | null;
  error: string | null; created_at: string;
}
export interface Run {
  id: string; project_id: string;
  kind: "sft" | "grpo" | "eval" | "promote" | "grade" | "distill" | "opsd" | "decision" | "judge" | "pipeline" | "hf_deploy";
  spec: Record<string, unknown>; tags?: string[] | null;
  status: RunStatus; cost_estimate_usd: number | null; error: string | null;
  created_at: string; started_at: string | null; finished_at: string | null;
  result: Record<string, unknown> | null; // shape depends on kind: evals have scores, promotions a sample reply
}
export interface EvalResult { mean_score: number; pass_rate: number; tasks: number; errors: number }

/** The eval summary of a run, or null for runs that aren't finished evals. */
export function evalResult(r: Run): EvalResult | null {
  const x = r.result;
  return (r.kind === "eval" || r.kind === "grade") && x && typeof x.mean_score === "number" ? (x as unknown as EvalResult) : null;
}
export interface Score {
  task_id: string; score: number; error: string | null; explanation: string; seconds: number;
  annotations?: Record<string, unknown> | null;
  human_score?: number | null; human_note?: string | null; rated_by?: string | null;
}
export interface ToolCall { id?: string; function: { name: string; arguments: string } }
export interface TraceMessage { role: string; content: string | null; tool_calls?: ToolCall[]; tool_call_id?: string }
export interface Span { id: number; parent: number | null; name: string; start: number; seconds?: number; attributes: Record<string, unknown>; error?: string }
export interface Workflow {
  id: string; project_id: string; name: string; status: "running" | "waiting" | "succeeded" | "failed" | "cancelled";
  step_index: number; steps: { name: string; type: string; message?: string; gate?: Record<string, unknown> }[];
  state: Record<string, { status?: string; run_id?: string; message?: string; checkpoint_id?: string; deployment?: string; result?: Record<string, unknown> }>;
  error: string | null; tags: string[] | null; created_at: string; finished_at: string | null;
}
export const TRAINING_KINDS = ["sft", "grpo", "distill", "opsd", "decision"] as const;
export interface Trace {
  task_id: string; task: Record<string, unknown>; messages: TraceMessage[]; score: number | null;
  explanation: string; error: string | null; seconds: number; metadata?: Record<string, unknown>;
  model_calls: { model: string; seconds: number; prompt_tokens: number; completion_tokens: number; error: string | null }[];
}
export interface Checkpoint {
  id: string; run_id: string; step: number; r2_prefix: string;
  metrics: Record<string, unknown>; promoted: boolean; created_at: string;
  promotion_status: "none" | "pending" | "available" | "failed"; promotion_error: string | null;
}
export interface Deployment {
  id: string; project_id: string; name: string; model: string; checkpoint_id: string | null; base_model: string;
  status: "provisioning" | "ready" | "failed" | "offline"; error: string | null; created_at: string;
  zdr: boolean; online_eval: Record<string, unknown> | null;
  defaults: Record<string, number> | null;
  version?: number; live_version?: number | null; tags?: string[] | null;
  gpu?: string | null; served_on?: string | null;
  serving_enabled?: boolean;
}
export interface Usage { day: string; requests: number; prompt_tokens: number; completion_tokens: number; errors: number }
export interface RunEvent { id: number; time: string; level: string; message: string }

const KEY = "ancore.apiKey";
const URL_KEY = "ancore.apiUrl";
export const DEFAULT_API_URL = process.env.NEXT_PUBLIC_ANCORE_API_URL ?? "http://localhost:8800";

export function getCreds(): { key: string | null; url: string } {
  if (typeof window === "undefined") return { key: null, url: DEFAULT_API_URL };
  return { key: localStorage.getItem(KEY), url: localStorage.getItem(URL_KEY) ?? DEFAULT_API_URL };
}

export function saveCreds(key: string, url: string) {
  localStorage.setItem(KEY, key);
  localStorage.setItem(URL_KEY, url.replace(/\/$/, ""));
}

export function clearCreds() {
  localStorage.removeItem(KEY);
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit = {}, creds = getCreds()): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${creds.url}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(creds.key ? { Authorization: `Bearer ${creds.key}` } : {}),
        ...init.headers,
      },
    });
  } catch {
    throw new ApiError(0, `Can't reach the API at ${creds.url}. Is it running?`);
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body?.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join("; ") : res.statusText;
    throw new ApiError(res.status, msg);
  }
  return body as T;
}

export const post = <T,>(path: string, data?: unknown) =>
  api<T>(path, { method: "POST", body: data === undefined ? undefined : JSON.stringify(data) });
export const put = <T,>(path: string, data: unknown) => api<T>(path, { method: "PUT", body: JSON.stringify(data) });
export const del = (path: string) => api<void>(path, { method: "DELETE" });
