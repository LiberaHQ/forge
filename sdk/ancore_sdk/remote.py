"""Bring your own harness: your environment and grader run on your own servers; ancore calls them over HTTP
while the model and agent run on the platform. Nothing but tasks, actions and messages crosses the wire.

ancore.yaml:
    environments:
      mine:
        class: ancore_sdk.remote:HttpEnvironment
        config: {url: https://harness.example.com, api_key_env: HARNESS_KEY}
    graders:
      mine: {class: ancore_sdk.remote:HttpGrader, config: {url: https://harness.example.com, api_key_env: HARNESS_KEY}}
then pass --secret HARNESS_KEY to ancore eval run (the key is sent as "Authorization: Bearer ...").

Your server answers JSON POSTs (all optional except reset/step/grade):
    /reset      {episode_id, task}                      -> {observation}
    /step       {episode_id, action}                    -> {observation, done}
    /tools      {episode_id}                            -> {tools: [OpenAI tool schemas]}
    /call_tool  {episode_id, name, arguments}           -> {result}
    /grade      {episode_id, task, params, messages, metadata} -> {score, explanation}
    /close      {episode_id}                            -> {}

To host your own Python classes this way:  python -m ancore_sdk.remote --project ancore.yaml --env mine --grader mine
"""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from .base import Environment, Grade, Grader
from .trace import Trace


class HarnessError(RuntimeError):
    pass


class _Client:
    def __init__(self, config: dict[str, Any], transport: httpx.BaseTransport | None = None):
        if not config.get("url"):
            raise HarnessError("remote harness needs config.url")
        key = os.environ.get(config["api_key_env"], "") if config.get("api_key_env") else ""
        self.url = config["url"].rstrip("/")
        self.retries = int(config.get("max_retries", 2))
        self.http = httpx.Client(
            timeout=float(config.get("timeout", 60)),
            transport=transport or config.get("transport"),
            headers={"Authorization": f"Bearer {key}"} if key else {},
        )

    def post(self, path: str, body: dict) -> dict:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self.http.post(f"{self.url}{path}", json=body)
                if r.status_code >= 500:
                    raise HarnessError(f"{path}: HTTP {r.status_code}: {r.text[:200]}")
                if r.status_code >= 400:
                    raise HarnessError(f"{path}: HTTP {r.status_code}: {r.text[:200]}")  # not retried
                return r.json() if r.content else {}
            except (httpx.HTTPError, HarnessError) as e:
                last = e
                if isinstance(e, HarnessError) and "HTTP 4" in str(e):
                    break
                time.sleep(min(8, 0.5 * 2**attempt))
        raise HarnessError(f"remote harness call failed: {last}")


class HttpEnvironment(Environment):
    """An environment that lives on your server. Its tools (if /tools answers) are offered to ToolAgent."""

    def __init__(self, **config: Any):
        super().__init__(**config)
        self.client = _Client(config)
        self.episode_id = uuid.uuid4().hex
        self._tools: list[dict] | None = None

    def reset(self, task: dict[str, Any]) -> Any:
        return self.client.post("/reset", {"episode_id": self.episode_id, "task": task}).get("observation")

    def step(self, action: Any, trace: Trace) -> tuple[Any, bool]:
        r = self.client.post("/step", {"episode_id": self.episode_id, "action": action})
        if r.get("done", True):
            try:
                self.client.post("/close", {"episode_id": self.episode_id})
            except HarnessError:
                pass
        return r.get("observation"), bool(r.get("done", True))

    # used by ancore_sdk.tools
    def remote_tool_schemas(self) -> list[dict]:
        if self._tools is None:
            try:
                self._tools = self.client.post("/tools", {"episode_id": self.episode_id}).get("tools", [])
            except HarnessError:
                self._tools = []
        return self._tools

    def call_remote_tool(self, name: str, arguments: dict) -> str:
        r = self.client.post("/call_tool", {"episode_id": self.episode_id, "name": name, "arguments": arguments})
        res = r.get("result", "")
        return res if isinstance(res, str) else json.dumps(res)


class HttpGrader(Grader):
    def __init__(self, **config: Any):
        super().__init__(**config)
        self.client = _Client(config)

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        r = self.client.post(
            "/grade",
            {
                "episode_id": trace.task_id,
                "task": trace.task,
                "params": params,
                "messages": trace.messages,
                "metadata": {k: v for k, v in trace.metadata.items() if k != "sandbox"},
            },
        )
        return Grade(float(r.get("score", 0.0)), str(r.get("explanation", "")))


# --- hosting your own classes ----------------------------------------------------------


def make_handler(make_env, make_grader, api_key: str | None):
    episodes: dict[str, Environment] = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if api_key and self.headers.get("Authorization") != f"Bearer {api_key}":
                return self._send(401, {"error": "bad key"})
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            eid = body.get("episode_id", "")
            try:
                if self.path == "/reset":
                    episodes[eid] = make_env()
                    return self._send(200, {"observation": episodes[eid].reset(body["task"])})
                if self.path == "/step":
                    obs, done = episodes[eid].step(body.get("action"), Trace(task_id=eid, task={}))
                    return self._send(200, {"observation": obs, "done": done})
                if self.path == "/tools":
                    from .tools import tool_schemas

                    return self._send(200, {"tools": tool_schemas(episodes[eid]) if eid in episodes else []})
                if self.path == "/call_tool":
                    from .tools import call_tool

                    return self._send(
                        200, {"result": call_tool(episodes[eid], body["name"], body.get("arguments", {}))}
                    )
                if self.path == "/grade":
                    t = Trace(task_id=eid, task=body.get("task", {}), messages=body.get("messages", []))
                    t.metadata.update(body.get("metadata") or {})
                    g = make_grader().grade(t, body.get("params", {}))
                    return self._send(200, {"score": g.score, "explanation": g.explanation})
                if self.path == "/close":
                    episodes.pop(eid, None)
                    return self._send(200, {})
                return self._send(404, {"error": "unknown path"})
            except KeyError as e:
                return self._send(400, {"error": f"missing {e}"})
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": f"{e.__class__.__name__}: {e}"})

    return H


def main(argv: list[str] | None = None) -> None:
    from .project import AncoreProject

    ap = argparse.ArgumentParser(description="Serve your environment and grader for ancore over HTTP")
    ap.add_argument("--project", default="ancore.yaml")
    ap.add_argument("--env", required=True)
    ap.add_argument("--grader", required=True)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8090)
    a = ap.parse_args(argv)
    proj = AncoreProject(a.project)
    env, grader = proj.get("environments", a.env), proj.get("graders", a.grader)
    key = os.environ.get("HARNESS_KEY")
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(env.make, grader.make, key))
    print(f"harness on http://{a.host}:{a.port} ({'key required' if key else 'no key: set HARNESS_KEY'})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
