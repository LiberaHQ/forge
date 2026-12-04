"""Tools, sandbox, task files, subagents, orchestrators and harnesses (examples/agentic) with a fake model."""

import hashlib
import json
import sys
from pathlib import Path

import httpx

from ancore_sdk import AncoreProject, ChatModel, run_eval
from ancore_sdk.sandbox import Sandbox
from ancore_sdk.tools import tool_schemas

EX = Path(__file__).resolve().parents[2] / "examples" / "agentic"
sys.path.insert(0, str(EX))


def scripted_model(script):
    """Each request gets the next scripted reply: a tool call {"call": name, "args": {...}} or text."""
    it = iter(script)
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        step = next(it)
        if isinstance(step, dict):
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": step["call"], "arguments": json.dumps(step["args"])},
                    }
                ],
            }
        else:
            msg = {"role": "assistant", "content": step}
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {}})

    return ChatModel("http://fake/v1", "fake", transport=httpx.MockTransport(handler)), seen


def test_sandbox_process_backend(tmp_path):
    with Sandbox(backend="process") as box:
        box.write_file("a.txt", "hi")
        r = box.run("cat a.txt; echo err >&2; exit 3")
        assert (r.exit_code, r.stdout, r.stderr.strip()) == (3, "hi", "err")
        assert box.run("sleep 5", timeout=0.5).timed_out
        assert box.list() == ["a.txt"]
        try:
            box.write_file("../escape", "x")
            raise AssertionError("escaped")
        except ValueError:
            pass
        assert [a["action"] for a in box.actions] == ["create", "write", "run", "run"]


def test_tool_agent_with_blob_sandbox_subagent_and_harness(tmp_path, monkeypatch):
    data = (EX / "sales.csv").read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    (tmp_path / sha).write_bytes(data)
    monkeypatch.setenv("ANCORE_BLOB_DIR", str(tmp_path))
    proj = AncoreProject(EX / "ancore.yaml")
    h = proj.harness("analyst")
    assert h == {"agent": "analyst", "env": "analyst", "grader": "number"}

    code = "import csv; print(sum(int(r['units']) for r in csv.DictReader(open('data.csv')) if r['month']=='jan'))"
    model, seen = scripted_model(
        [
            {"call": "python", "args": {"code": code}},
            {"call": "ask_reviewer", "args": {"answer": "320"}},
            "OK",  # the reviewer subagent
            "January total: 320",
        ]
    )
    task = {"id": "q1", "question": "Units sold in January?", "file": f"blob:{sha}", "answer": 320}
    agent, env, grader = (
        proj.get("agents", h["agent"]),
        proj.get("environments", h["env"]),
        proj.get("graders", h["grader"]),
    )
    r = run_eval([task], lambda: agent.make(model), lambda: env.make(backend="process"), grader.make, concurrency=1)
    t = r.traces[0]
    assert t.score == 1.0, (t.error, t.explanation)
    calls = t.metadata["tool_calls"]
    assert calls[0]["name"] == "python" and calls[0]["result"].strip() == "320"
    assert t.metadata["subagents"][0]["answer"] == "OK"
    assert any(a["action"] == "run" for a in t.metadata["sandbox"]["actions"])
    assert [x["function"]["name"] for x in seen[0]["tools"]] == ["ask_reviewer", "python"]
    assert {m["role"] for m in t.messages} >= {"system", "user", "assistant", "tool"}


def test_orchestrator_gives_a_second_try(tmp_path, monkeypatch):
    data = (EX / "sales.csv").read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    (tmp_path / sha).write_bytes(data)
    monkeypatch.setenv("ANCORE_BLOB_DIR", str(tmp_path))
    proj = AncoreProject(EX / "ancore.yaml")
    h = proj.harness("analyst-retry")
    model, _ = scripted_model(["I am not sure", "350"])
    task = {"id": "q2", "question": "Units sold in February?", "file": f"blob:{sha}", "answer": 230}
    r = run_eval(
        [task],
        lambda: proj.get("agents", h["agent"]).make(model),
        lambda: proj.get("environments", h["env"]).make(backend="process"),
        proj.get("graders", h["grader"]).make,
        concurrency=1,
        make_orchestrator=proj.get("orchestrators", h["orchestrator"]).make,
    )
    t = r.traces[0]
    assert t.metadata["second_try"] and t.score == 0.0 and "wrong" in t.explanation


def test_tool_schema_from_type_hints():
    from ancore_sdk import Environment
    from ancore_sdk.tools import tool

    class E(Environment):
        def reset(self, task):
            return ""

        def step(self, a, t):
            return None, True

        @tool
        def add(self, a: int, b: float = 1.0, note: str = "") -> float:
            "Add numbers."
            return a + b

    (s,) = tool_schemas(E())
    assert s["function"]["parameters"] == {
        "type": "object",
        "properties": {"a": {"type": "integer"}, "b": {"type": "number"}, "note": {"type": "string"}},
        "required": ["a"],
    }


def test_byoh_over_http(tmp_path, monkeypatch):
    """examples/agentic hosted with ancore_sdk.remote, used through HttpEnvironment/HttpGrader."""
    import threading
    from http.server import ThreadingHTTPServer

    from ancore_sdk.remote import HttpEnvironment, HttpGrader, make_handler

    data = (EX / "sales.csv").read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    (tmp_path / sha).write_bytes(data)
    monkeypatch.setenv("ANCORE_BLOB_DIR", str(tmp_path))
    monkeypatch.setenv("HARNESS_KEY", "s3cret")
    proj = AncoreProject(EX / "ancore.yaml")
    env_e, grader_e = proj.get("environments", "analyst"), proj.get("graders", "number")
    srv = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(lambda: env_e.make(backend="process"), grader_e.make, "s3cret")
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        code = "print(80+150)"
        model, seen = scripted_model([{"call": "python", "args": {"code": code}}, "February: 230"])
        from ancore_sdk.tools import ToolAgent

        r = run_eval(
            [{"id": "q", "question": "Units in Feb?", "file": f"blob:{sha}", "answer": 230}],
            lambda: ToolAgent(model),
            lambda: HttpEnvironment(url=url, api_key_env="HARNESS_KEY"),
            lambda: HttpGrader(url=url, api_key_env="HARNESS_KEY"),
            concurrency=1,
        )
        t = r.traces[0]
        assert t.score == 1.0, (t.error, t.explanation)
        assert t.metadata["tool_calls"][0]["result"].strip() == "230"
        assert "python" in [x["function"]["name"] for x in seen[0]["tools"]]
        monkeypatch.setenv("HARNESS_KEY", "wrong")
        bad = run_eval(
            [{"id": "q", "question": "?", "file": f"blob:{sha}", "answer": 1}],
            lambda: ToolAgent(model),
            lambda: HttpEnvironment(url=url, api_key_env="HARNESS_KEY", max_retries=0),
            lambda: HttpGrader(url=url, api_key_env="HARNESS_KEY", max_retries=0),
            concurrency=1,
        )
        assert bad.traces[0].error and "401" in bad.traces[0].error
    finally:
        srv.shutdown()
