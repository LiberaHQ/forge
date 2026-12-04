"""A hosted harness: the worker runs your environment + grader; the API forwards the harness protocol to it."""

import time

from ancore_common.bundle import make_bundle
from ancore_worker.harnesses import HarnessManager

CODE = """
from ancore_sdk import Environment, Grade, Grader
from ancore_sdk.tools import tool
import os

class Echo(Environment):
    def reset(self, task):
        self.word = task["word"]
        return f"say {self.word}"

    @tool
    def secret_hint(self) -> str:
        "Returns the first letter of a secret."
        return os.environ["HINT"][:1]

    def step(self, action, trace):
        return None, True

class Exact(Grader):
    def grade(self, trace, params):
        return Grade(1.0 if params["word"] in trace.last_assistant else 0.0, "ok")
"""


def test_hosted_harness(client, make_user, tmp_path):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    client.put(f"/v1/projects/{pid}/secrets/HINT", json={"value": "zebra"}, headers=h)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "echo.py").write_text(CODE)
    (proj / "ancore.yaml").write_text("environments:\n  echo: echo:Echo\ngraders:\n  exact: echo:Exact\n")
    blob, sha, _ = make_bundle(proj)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"].replace("http://testserver", ""), content=blob)
    hh = client.post(
        f"/v1/projects/{pid}/harnesses",
        json={"name": "echo", "bundle": b["key"], "env": "echo", "grader": "exact", "secrets": ["HINT"]},
        headers=h,
    ).json()
    assert hh["status"] == "starting" and hh["url"].endswith(f"/v1/harnesses/{hh['id']}/h")
    assert client.post(f"/v1/harnesses/{hh['id']}/h/reset", json={}, headers=h).status_code == 503

    mgr = HarnessManager()
    try:
        for _ in range(50):
            mgr.tick()
            if client.get(f"/v1/projects/{pid}/harnesses", headers=h).json()[0]["status"] == "running":
                break
            time.sleep(0.2)
        assert client.get(f"/v1/projects/{pid}/harnesses", headers=h).json()[0]["status"] == "running"
        base = f"/v1/harnesses/{hh['id']}/h"
        r = client.post(f"{base}/reset", json={"episode_id": "e1", "task": {"word": "hi"}}, headers=h).json()
        assert r["observation"] == "say hi"
        tools = client.post(f"{base}/tools", json={"episode_id": "e1"}, headers=h).json()["tools"]
        assert tools[0]["function"]["name"] == "secret_hint"
        res = client.post(
            f"{base}/call_tool", json={"episode_id": "e1", "name": "secret_hint", "arguments": {}}, headers=h
        )
        assert res.json()["result"] == "z"  # the named secret reached the harness process
        g = client.post(
            f"{base}/grade",
            json={
                "episode_id": "e1",
                "task": {"word": "hi"},
                "params": {"word": "hi"},
                "messages": [{"role": "assistant", "content": "hi there"}],
            },
            headers=h,
        ).json()
        assert g["score"] == 1.0
        assert client.post(f"{base}/reset", json={}, headers={"Authorization": "Bearer nope"}).status_code == 401

        client.post(f"/v1/harnesses/{hh['id']}/stop", headers=h)
        mgr.tick()
        assert client.get(f"/v1/projects/{pid}/harnesses", headers=h).json()[0]["status"] == "stopped"
        assert not mgr.procs
    finally:
        mgr.stop_all()
