"""The MCP server's tools against the real API app (in-process) and the protocol over stdio."""

import json
import os
import subprocess
import sys

import anyio
from fastapi.testclient import TestClient

from ancore_api.main import app as api_app
from ancore_cli import mcp_server


def test_tools_read_projects_and_runs(client, make_user, monkeypatch):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "demo"}, headers=h).json()["id"]
    rid = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m"}}, headers=h).json()["id"]
    tc = TestClient(api_app)
    monkeypatch.setenv("ANCORE_API_KEY", h["Authorization"].removeprefix("Bearer "))
    monkeypatch.setattr(
        mcp_server.httpx,
        "get",
        lambda url, **kw: tc.get(
            url.replace("http://localhost:8800", ""), params=kw.get("params"), headers=kw.get("headers")
        ),
    )
    assert [p["name"] for p in mcp_server.list_projects()] == ["demo"]
    runs = mcp_server.list_runs("demo")
    assert runs[0]["id"] == rid and runs[0]["status"] == "queued"
    assert mcp_server.get_run(rid[:8])["spec"] == {"model": "m"}
    assert "sft run queued" in mcp_server.run_logs(rid[:8])[0]


def test_all_tools_are_read_only_and_listed():
    tools = anyio.run(mcp_server.server.list_tools)
    names = {t.name for t in tools}
    assert {"list_projects", "list_runs", "eval_scores", "eval_trace", "compare_evals", "list_deployments"} <= names
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


def test_stdio_handshake():
    """A real MCP client handshake over stdio, as Claude Code would do it."""
    msgs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    p = subprocess.run(
        [sys.executable, "-m", "ancore_cli.main", "mcp"],
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "ANCORE_API_KEY": "x"},
    )
    lines = [json.loads(ln) for ln in p.stdout.splitlines() if ln.strip()]
    assert lines, p.stderr[-2000:]
    assert lines[0]["result"]["serverInfo"]["name"] == "ancore"
    assert any(t["name"] == "compare_evals" for t in lines[1]["result"]["tools"])
