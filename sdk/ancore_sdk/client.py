"""Python client for the ancore platform, so notebooks and scripts can drive everything the CLI can.

from ancore_sdk import Client

fc = Client()                                   # ANCORE_API_URL / ANCORE_API_KEY, or ~/.ancore from `ancore login`
ds = fc.datasets.create("demo", "math-eval", kind="eval")
fc.datasets.add_tasks(ds, [{"id": "1", "prompt": "2+2?", "grader_params": {"answer": 4}}])
run = fc.eval.run("demo", agent="math", env="math", grader="math", dataset="math-eval",
                  model="Qwen/Qwen3-0.6B", project_file="examples/math/ancore.yaml")
print(fc.runs.wait(run["id"])["result"])
print(fc.inference.chat("demo/math-model", "What is 17 * 3?"))
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

from ancore_common.bundle import make_bundle

TERMINAL = {"succeeded", "failed", "cancelled"}


class AncoreError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"{message} (HTTP {status})")
        self.status = status


def _saved_config() -> dict:
    p = Path(os.environ.get("ANCORE_CONFIG_DIR", Path.home() / ".ancore")) / "config.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


class Client:
    def __init__(self, api_url: str | None = None, api_key: str | None = None, http_client: httpx.Client | None = None):
        """http_client: bring your own httpx.Client (tests pass FastAPI's TestClient)."""
        cfg = _saved_config()
        self.api_url = (
            api_url or os.environ.get("ANCORE_API_URL") or cfg.get("api_url") or "http://localhost:8800"
        ).rstrip("/")
        key = api_key or os.environ.get("ANCORE_API_KEY") or cfg.get("api_key")
        if not key:
            raise AncoreError(401, "no API key: pass api_key=, set ANCORE_API_KEY, or run ancore login")
        self._auth = {"Authorization": f"Bearer {key}"}
        self._http = http_client or httpx.Client(base_url=self.api_url, timeout=60)
        self._raw = http_client or httpx.Client(timeout=None)  # signed upload links carry their own auth
        self.projects = _Projects(self)
        self.datasets = _Datasets(self)
        self.train = _Train(self)
        self.eval = _Eval(self)
        self.runs = _Runs(self)
        self.checkpoints = _Checkpoints(self)
        self.inference = _Inference(self)
        self.workflows = _Workflows(self)

    def request(self, method: str, path: str, **kw: Any) -> Any:
        r = self._http.request(method, path, headers=self._auth, **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.json().get("error", {}).get("message") or r.text
            except ValueError:
                detail = r.text
            raise AncoreError(r.status_code, str(detail))
        return None if r.status_code == 204 else r.json()

    def project_id(self, project: str) -> str:
        return self.projects.get(project)["id"]

    def upload_bundle(self, project: str, project_file: str | Path = "ancore.yaml") -> dict:
        """Pack the folder holding ancore.yaml (code only) and upload it once per unique content."""
        pf = Path(project_file)
        blob, sha, _ = make_bundle(pf.resolve().parent)
        b = self.request("POST", f"/v1/projects/{self.project_id(project)}/bundles", json={"sha256": sha})
        if not b["exists"]:
            r = self._raw.put(b["upload_url"], content=blob)
            if r.status_code >= 300:
                raise AncoreError(r.status_code, "bundle upload failed")
        return {"bundle": b["key"], "project_file": pf.name}


class _Part:
    def __init__(self, c: Client):
        self.c = c


class _Projects(_Part):
    def list(self) -> list[dict]:
        return self.c.request("GET", "/v1/projects")

    def get(self, name: str) -> dict:
        for p in self.list():
            if p["name"] == name or p["id"] == name:
                return p
        raise AncoreError(404, f"project '{name}' not found")

    def create(self, name: str) -> dict:
        try:
            return self.get(name)
        except AncoreError:
            return self.c.request("POST", "/v1/projects", json={"name": name})


class _Datasets(_Part):
    def list(self, project: str) -> list[dict]:
        return self.c.request("GET", f"/v1/projects/{self.c.project_id(project)}/datasets")

    def get(self, project: str, name: str) -> dict:
        for d in self.list(project):
            if d["name"] == name:
                return d
        raise AncoreError(404, f"dataset '{name}' not found")

    def create(self, project: str, name: str, kind: str = "train") -> dict:
        try:
            return self.get(project, name)
        except AncoreError:
            return self.c.request(
                "POST", f"/v1/projects/{self.c.project_id(project)}/datasets", json={"name": name, "kind": kind}
            )

    def add_tasks(self, dataset: dict, tasks: list[dict]) -> dict:
        """Upload rows (chat examples, or tasks with input/env_params/grader_params) and wait until checked.
        Replaces the dataset's current contents."""
        body = "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks).encode()
        return self._put(dataset, body)

    def upload(self, dataset: dict, path: str | Path) -> dict:
        return self._put(dataset, Path(path).read_bytes())

    def _put(self, dataset: dict, body: bytes) -> dict:
        link = self.c.request("POST", f"/v1/datasets/{dataset['id']}/upload")
        r = self.c._raw.put(link["url"], content=body)
        if r.status_code >= 300:
            raise AncoreError(r.status_code, "upload failed")
        d = self.c.request("POST", f"/v1/datasets/{dataset['id']}/finalize")
        if d["status"] != "ready":
            raise AncoreError(422, f"dataset rejected: {d['error']}")
        return d

    def preview(self, dataset: dict, rows: int = 5) -> list[dict]:
        return self.c.request("GET", f"/v1/datasets/{dataset['id']}/preview", params={"limit": rows})


class _Runs(_Part):
    def get(self, run_id: str) -> dict:
        return self.c.request("GET", f"/v1/runs/{run_id}")

    def list(self, project: str, kind: str | None = None) -> list[dict]:
        runs = self.c.request("GET", f"/v1/projects/{self.c.project_id(project)}/runs")
        return [r for r in runs if not kind or r["kind"] == kind]

    def logs(self, run_id: str) -> list[str]:
        return [e["message"] for e in self.c.request("GET", f"/v1/runs/{run_id}/events")]

    def checkpoints(self, run_id: str) -> list[dict]:
        return self.c.request("GET", f"/v1/runs/{run_id}/checkpoints")

    def scores(self, run_id: str) -> list[dict]:
        return self.c.request("GET", f"/v1/runs/{run_id}/scores")

    def stop(self, run_id: str) -> dict:
        return self.c.request("POST", f"/v1/runs/{run_id}/cancel")

    def continue_(self, run_id: str, steps: int, checkpoint_id: str | None = None) -> dict:
        """Train a finished run for more steps (warm-started, same settings)."""
        return self.c.request(
            "POST", f"/v1/runs/{run_id}/continue", json={"steps": steps, "checkpoint_id": checkpoint_id}
        )

    def files(self, run_id: str, prefix: str = "") -> list[dict]:
        return self.c.request("GET", f"/v1/runs/{run_id}/files", params={"prefix": prefix})

    def wait(self, run_id: str, poll: float = 5.0, timeout: float | None = None) -> dict:
        """Block until the run succeeds, fails or is cancelled."""
        t0 = time.time()
        while True:
            r = self.get(run_id)
            if r["status"] in TERMINAL:
                return r
            if timeout and time.time() - t0 > timeout:
                raise TimeoutError(f"run {run_id} still {r['status']}")
            time.sleep(poll)


class _Train(_Part):
    def run(
        self,
        project: str,
        model: str,
        dataset: str,
        method: str = "sft",
        spec: dict | None = None,
        env: str | None = None,
        grader: str | None = None,
        project_file: str | Path = "ancore.yaml",
    ) -> dict:
        """Queue a training run. GRPO needs env and grader (your grader's score is the reward)."""
        body = {**(spec or {}), "model": model, "dataset": dataset}
        if method == "grpo":
            body.update(env=env, grader=grader, **self.c.upload_bundle(project, project_file))
        return self.c.request(
            "POST", f"/v1/projects/{self.c.project_id(project)}/runs", json={"kind": method, "spec": body}
        )


class _Eval(_Part):
    def run(
        self,
        project: str,
        agent: str | None = None,
        env: str | None = None,
        grader: str | None = None,
        dataset: str = "",
        model: str | None = None,
        checkpoint_id: str | None = None,
        project_file: str | Path = "ancore.yaml",
        secrets: list[str] | None = None,
        harness: str | None = None,
        **options: Any,
    ) -> dict:
        """Queue an eval of a base model or a checkpoint. Give a harness, or agent + env + grader.
        options: limit, concurrency, max_tokens, pass_threshold, num_samples, max_retries, on_error, sets, hinter."""
        parts = {"harness": harness} if harness else {"agent": agent, "env": env, "grader": grader}
        spec = {
            **parts,
            "dataset": dataset,
            "secrets": secrets or [],
            **self.c.upload_bundle(project, project_file),
            **options,
        }
        spec.update({"checkpoint_id": checkpoint_id} if checkpoint_id else {"model": model})
        return self.c.request(
            "POST", f"/v1/projects/{self.c.project_id(project)}/runs", json={"kind": "eval", "spec": spec}
        )

    def regrade(
        self,
        project: str,
        run_id: str,
        grader: str,
        project_file: str | Path = "ancore.yaml",
        secrets: list[str] | None = None,
    ) -> dict:
        spec = {
            "source_run": run_id,
            "grader": grader,
            "secrets": secrets or [],
            **self.c.upload_bundle(project, project_file),
        }
        return self.c.request(
            "POST", f"/v1/projects/{self.c.project_id(project)}/runs", json={"kind": "grade", "spec": spec}
        )

    def resume(self, run_id: str) -> dict:
        return self.c.request("POST", f"/v1/runs/{run_id}/resume")

    def judge(
        self,
        project: str,
        run_id: str,
        judge: str,
        project_file: str | Path = "ancore.yaml",
        secrets: list[str] | None = None,
    ) -> dict:
        """Structured annotations for an eval's traces with a judge from ancore.yaml."""
        spec = {
            "source_run": run_id,
            "judge": judge,
            "secrets": secrets or [],
            **self.c.upload_bundle(project, project_file),
        }
        return self.c.request(
            "POST", f"/v1/projects/{self.c.project_id(project)}/runs", json={"kind": "judge", "spec": spec}
        )

    def traces(self, run_id: str, failed_only: bool = False) -> list[dict]:
        """Every saved trace of an eval run."""
        out, offset = [], 0
        while True:
            page = self.c.request(
                "GET", f"/v1/runs/{run_id}/traces", params={"limit": 200, "offset": offset, "failed_only": failed_only}
            )
            out += page["traces"]
            offset += 200
            if offset >= page["total"]:
                return out


class _Checkpoints(_Part):
    def get(self, checkpoint_id: str) -> dict:
        return self.c.request("GET", f"/v1/checkpoints/{checkpoint_id}")

    def attest(self, checkpoint_id: str) -> dict:
        """Fetch an ML-DSA-65 (NIST FIPS 204) post-quantum signed provenance attestation for a checkpoint."""
        return self.c.request("GET", f"/v1/checkpoints/{checkpoint_id}/attestation")

    def promote(self, checkpoint_id: str, wait: bool = True, poll: float = 3.0) -> dict:
        self.c.request("POST", f"/v1/checkpoints/{checkpoint_id}/promote")
        while wait:
            ck = self.get(checkpoint_id)
            if ck["promotion_status"] in ("available", "failed"):
                return ck
            time.sleep(poll)
        return self.get(checkpoint_id)

    def deploy_hf(
        self,
        checkpoint_id: str,
        repo_id: str,
        private: bool = True,
        secret: str = "HF_TOKEN",
        commit_message: str | None = None,
        model_card: str | None = None,
        wait: bool = True,
        poll: float = 3.0,
    ) -> dict:
        """Push a checkpoint's LoRA adapter to Hugging Face Hub. Requires HF_TOKEN (or `secret`) in project secrets."""
        body = {
            "repo_id": repo_id,
            "private": private,
            "secret": secret,
            **({"commit_message": commit_message} if commit_message else {}),
            **({"model_card": model_card} if model_card else {}),
        }
        job = self.c.request("POST", f"/v1/checkpoints/{checkpoint_id}/huggingface", json=body)
        if not wait:
            return job
        return self.c.runs.wait(job["id"], poll=poll)


class _Inference(_Part):
    def list(self, project: str) -> list[dict]:
        return self.c.request("GET", f"/v1/projects/{self.c.project_id(project)}/deployments")

    def deploy(self, project: str, name: str, checkpoint_id: str | None = None, model: str | None = None) -> dict:
        """Serve a promoted checkpoint, or a base model by name (model="Qwen/Qwen3-0.6B")."""
        body = {"name": name, **({"model": model} if model else {"checkpoint_id": checkpoint_id})}
        return self.c.request("POST", f"/v1/projects/{self.c.project_id(project)}/deployments", json=body)

    def chat(self, model: str, prompt: str | list[dict], **params: Any) -> str:
        """One chat completion through the gateway; returns the answer text."""
        messages = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else prompt
        r = self.c.request("POST", "/v1/chat/completions", json={"model": model, "messages": messages, **params})
        return r["choices"][0]["message"]["content"]

    def update(self, deployment_id: str, checkpoint_id: str | None = None, rollback_to: int | None = None) -> dict:
        """New version (no downtime) on another checkpoint, or roll back to an earlier version."""
        body = {"rollback_to": rollback_to} if rollback_to is not None else {"checkpoint_id": checkpoint_id}
        return self.c.request("POST", f"/v1/deployments/{deployment_id}/versions", json=body)

    def versions(self, deployment_id: str) -> list[dict]:
        return self.c.request("GET", f"/v1/deployments/{deployment_id}/versions")

    def set_defaults(self, deployment_id: str, **defaults: float) -> dict:
        return self.c.request("PATCH", f"/v1/deployments/{deployment_id}", json={"defaults": defaults})

    def conversations(self, project: str, **filters: Any) -> list[dict]:
        return self.c.request("GET", f"/v1/projects/{self.c.project_id(project)}/conversations", params=filters)[
            "items"
        ]


class _Workflows(_Part):
    """Steps run in order: training, evals with gates, approvals, promote, deploy (see ancore_api.workflows)."""

    def run(self, project: str, spec: dict | str | Path, project_file: str | Path = "ancore.yaml") -> dict:
        if not isinstance(spec, dict):
            import yaml

            spec = yaml.safe_load(Path(spec).read_text())
        steps = spec.get("steps", [])
        if any(s.get("type") in ("eval", "grade", "grpo", "opsd", "pipeline") for s in steps):
            b = self.c.upload_bundle(project, project_file)
            for s in steps:
                if s.get("type") in ("eval", "grade", "grpo", "opsd", "pipeline") and "bundle" not in s["spec"]:
                    s["spec"] = {**s["spec"], **b}
        return self.c.request("POST", f"/v1/projects/{self.c.project_id(project)}/workflows", json={"spec": spec})

    def get(self, workflow_id: str) -> dict:
        return self.c.request("GET", f"/v1/workflows/{workflow_id}")

    def list(self, project: str) -> list[dict]:
        return self.c.request("GET", f"/v1/projects/{self.c.project_id(project)}/workflows")

    def approve(self, workflow_id: str, note: str | None = None) -> dict:
        return self.c.request("POST", f"/v1/workflows/{workflow_id}/approve", json={"note": note})

    def reject(self, workflow_id: str, note: str | None = None) -> dict:
        return self.c.request("POST", f"/v1/workflows/{workflow_id}/reject", json={"note": note})

    def cancel(self, workflow_id: str) -> dict:
        return self.c.request("POST", f"/v1/workflows/{workflow_id}/cancel")

    def wait(self, workflow_id: str, poll: float = 5.0) -> dict:
        """Until it ends or waits for an approval."""
        while True:
            w = self.get(workflow_id)
            if w["status"] != "running":
                return w
            time.sleep(poll)
