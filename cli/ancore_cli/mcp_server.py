"""Read-only MCP server over the Ancore API, for coding agents (Claude Code, Cursor, ...).

    ancore mcp                 # stdio server (what agents launch)
    ancore mcp install         # prints/runs the command that registers it with Claude Code

It uses the same API key as the CLI (ancore login or ANCORE_API_KEY) and can only read.
Never print to stdout here: stdout is the protocol channel.
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import config

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

server = MCPServer(
    name="ancore",
    instructions=(
        "Read-only access to the user's Ancore platform: projects, datasets, training and eval runs, logs, "
        "metrics, eval scores and traces, checkpoints, deployments, usage and routers. Run ids may be given as "
        "the first 8 characters shown in tables. Nothing here can start, change or delete anything."
    ),
)


class AncoreError(RuntimeError):
    pass


def _get(path: str, params: dict | None = None) -> Any:
    key = config.api_key()
    if not key:
        raise AncoreError("not logged in: run `ancore login` or set ANCORE_API_KEY")
    try:
        r = httpx.get(
            f"{config.api_url()}{path}", params=params, headers={"Authorization": f"Bearer {key}"}, timeout=30
        )
    except httpx.HTTPError as e:
        raise AncoreError(f"Ancore API at {config.api_url()} is not reachable ({e.__class__.__name__})") from e
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise AncoreError(f"{detail} (HTTP {r.status_code})")
    return r.json()


def _project(name: str) -> dict:
    for p in _get("/v1/projects"):
        if p["name"] == name:
            return p
    raise AncoreError(f"no project named '{name}'")


def _run(run_id: str, project: str | None = None) -> dict:
    if re.fullmatch(r"[0-9a-f-]{36}", run_id):
        return _get(f"/v1/runs/{run_id}")
    projects = [_project(project)] if project else _get("/v1/projects")
    hits = [r for p in projects for r in _get(f"/v1/projects/{p['id']}/runs") if r["id"].startswith(run_id)]
    if len(hits) != 1:
        raise AncoreError(f"{'no' if not hits else 'several'} runs start with '{run_id}'")
    return hits[0]


def _brief_run(r: dict) -> dict:
    return {
        "id": r["id"],
        "kind": r["kind"],
        "status": r["status"],
        "model": r["spec"].get("model"),
        "dataset": r["spec"].get("dataset"),
        "checkpoint_id": r["spec"].get("checkpoint_id"),
        "result": r.get("result"),
        "error": r.get("error"),
        "created_at": r["created_at"],
        "started_at": r["started_at"],
        "finished_at": r["finished_at"],
    }


@server.tool(annotations=READ_ONLY)
def whoami() -> dict:
    """The user and organization behind the configured API key."""
    return _get("/v1/me")


@server.tool(annotations=READ_ONLY)
def list_projects() -> list[dict]:
    """All projects in the organization."""
    return _get("/v1/projects")


@server.tool(annotations=READ_ONLY)
def list_datasets(project: str) -> list[dict]:
    """Datasets in a project, with kind (train/eval), status and row count."""
    return _get(f"/v1/projects/{_project(project)['id']}/datasets")


@server.tool(annotations=READ_ONLY)
def preview_dataset(project: str, name: str, rows: int = 5) -> list[dict]:
    """The first rows (max 100) of a ready dataset."""
    ds = next((d for d in list_datasets(project) if d["name"] == name), None)
    if ds is None:
        raise AncoreError(f"no dataset '{name}' in {project}")
    return _get(f"/v1/datasets/{ds['id']}/preview", {"limit": rows})


@server.tool(annotations=READ_ONLY)
def list_runs(project: str, kind: str | None = None, status: str | None = None) -> list[dict]:
    """Runs in a project, newest first. kind: sft, grpo, eval or promote. status: queued, running, succeeded..."""
    runs = _get(f"/v1/projects/{_project(project)['id']}/runs", {"status": status} if status else None)
    return [_brief_run(r) for r in runs if not kind or r["kind"] == kind]


@server.tool(annotations=READ_ONLY)
def get_run(run_id: str, project: str | None = None) -> dict:
    """One run with its full spec and result."""
    return _run(run_id, project)


@server.tool(annotations=READ_ONLY)
def run_logs(run_id: str, last: int = 50, project: str | None = None) -> list[str]:
    """The last log events of a run (status changes, loss/reward per step, errors)."""
    r = _run(run_id, project)
    events = _get(f"/v1/runs/{r['id']}/events", {"limit": 1000})
    return [f"{e['time'][:19]} [{e['level']}] {e['message']}" for e in events[-max(1, min(last, 500)) :]]


@server.tool(annotations=READ_ONLY)
def training_metrics(run_id: str, project: str | None = None) -> list[dict]:
    """Per-step training metrics of a finished training run (loss, reward, learning rate, ...)."""
    return _get(f"/v1/runs/{_run(run_id, project)['id']}/metrics")


@server.tool(annotations=READ_ONLY)
def list_checkpoints(run_id: str, project: str | None = None) -> list[dict]:
    """A run's checkpoints, their metrics and promotion status."""
    return _get(f"/v1/runs/{_run(run_id, project)['id']}/checkpoints")


@server.tool(annotations=READ_ONLY)
def eval_scores(run_id: str, failed_only: bool = False, project: str | None = None) -> dict:
    """An eval run's summary and per-task scores with the grader's explanation."""
    r = _run(run_id, project)
    scores = _get(f"/v1/runs/{r['id']}/scores")
    if failed_only:
        scores = [s for s in scores if s["score"] < 1 or s["error"]]
    return {"summary": r.get("result"), "scores": scores}


@server.tool(annotations=READ_ONLY)
def eval_trace(run_id: str, task_id: str, project: str | None = None) -> dict:
    """One task's full trace from an eval: every message, model calls, score, explanation and error."""
    rows = _get(f"/v1/runs/{_run(run_id, project)['id']}/traces", {"task_id": task_id})["traces"]
    if not rows:
        raise AncoreError(f"no trace for task {task_id}")
    return rows[0]


@server.tool(annotations=READ_ONLY)
def compare_evals(run_a: str, run_b: str, project: str | None = None) -> dict:
    """Compare two eval runs task by task: summaries plus which tasks got better or worse in B."""
    a, b = _run(run_a, project), _run(run_b, project)
    sa = {s["task_id"]: s["score"] for s in _get(f"/v1/runs/{a['id']}/scores")}
    sb = {s["task_id"]: s["score"] for s in _get(f"/v1/runs/{b['id']}/scores")}
    common = sorted(set(sa) & set(sb), key=lambda t: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", t)])
    return {
        "a": _brief_run(a),
        "b": _brief_run(b),
        "better_in_b": [t for t in common if sb[t] > sa[t]],
        "worse_in_b": [t for t in common if sb[t] < sa[t]],
        "same": sum(sa[t] == sb[t] for t in common),
    }


@server.tool(annotations=READ_ONLY)
def list_deployments(project: str) -> list[dict]:
    """Deployments (model "<project>/<name>"), their status and checkpoint."""
    return _get(f"/v1/projects/{_project(project)['id']}/deployments")


@server.tool(annotations=READ_ONLY)
def deployment_usage(project: str, name: str) -> list[dict]:
    """Requests, tokens in/out and errors per day for one deployment."""
    d = next((x for x in list_deployments(project) if x["name"] == name), None)
    if d is None:
        raise AncoreError(f"no deployment '{name}' in {project}")
    return _get(f"/v1/deployments/{d['id']}/usage")


@server.tool(annotations=READ_ONLY)
def list_routers(project: str) -> list[dict]:
    """Routers: traffic split between deployments, shadow copies and rate limits."""
    return _get(f"/v1/projects/{_project(project)['id']}/routers")


@server.tool(annotations=READ_ONLY)
def list_workflows(project: str) -> list[dict]:
    """Workflows (train → eval → gate → approval → deploy) with each step's state."""
    return _get(f"/v1/projects/{_project(project)['id']}/workflows")


@server.tool(annotations=READ_ONLY)
def deployment_versions(project: str, name: str) -> list[dict]:
    """A deployment's versions (checkpoint per version, which is live)."""
    p = _project(project)
    d = next((x for x in _get(f"/v1/projects/{p['id']}/deployments") if x["name"] == name), None)
    if d is None:
        raise AncoreError(f"no deployment '{name}' in {project}")
    return _get(f"/v1/deployments/{d['id']}/versions")


@server.tool(annotations=READ_ONLY)
def list_collections(project: str) -> list[dict]:
    """Collections: named groups of runs, deployments, datasets and workflows."""
    return _get(f"/v1/projects/{_project(project)['id']}/collections")


@server.tool(annotations=READ_ONLY)
def code_versions(project: str) -> list[dict]:
    """Pushed versions of the project's code (ancore project push)."""
    return _get(f"/v1/projects/{_project(project)['id']}/versions")


@server.tool(annotations=READ_ONLY)
def usage_and_billing(days: int = 30) -> dict:
    """GPU cost estimates of runs and hosted-inference usage for the last N days, and the monthly budget."""
    return _get("/v1/billing", {"days": days})


def main() -> None:
    server.run("stdio")
