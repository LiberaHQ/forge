"""Anthropic Messages API format on the gateway."""

import json

from test_deploy import ServeGPU, _two_ready_deployments, upstream  # noqa: F401
from test_worker import queued_run  # noqa: F401

from ancore_api.anthropic_compat import from_openai, sse, to_openai


def test_messages_endpoint(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    key = h["Authorization"].removeprefix("Bearer ")
    body = {"model": "p/v1", "max_tokens": 50, "system": "Be brief.", "messages": [{"role": "user", "content": "hi"}]}
    r = client.post("/v1/messages", json=body, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert (
        m["type"] == "message"
        and m["content"] == [{"type": "text", "text": "Hello!"}]
        and m["stop_reason"] == "end_turn"
    )
    assert m["usage"]["input_tokens"] == 7 and r.headers["x-ancore-trace-id"]
    sent = state["bodies"][-1]
    assert sent["messages"][0] == {"role": "system", "content": "Be brief."} and sent["max_tokens"] == 50
    s = client.post("/v1/messages", json={**body, "stream": True}, headers={"x-api-key": key})
    assert "event: message_start" in s.text and '"text_delta"' in s.text and "event: message_stop" in s.text
    nf = client.post("/v1/messages", json={**body, "model": "p/none"}, headers={"x-api-key": key})
    assert nf.status_code == 404 and nf.json()["error"]["type"] == "not_found_error"
    assert client.post("/v1/messages", json=body, headers={"x-api-key": "nope"}).status_code == 401


def test_tool_use_round_trip():
    body = {
        "model": "p/m",
        "tools": [
            {
                "name": "add",
                "description": "Add",
                "input_schema": {"type": "object", "properties": {"a": {"type": "number"}}},
            }
        ],
        "messages": [
            {"role": "user", "content": "2+2?"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "add", "input": {"a": 2}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "4"}]},
        ],
    }
    o = to_openai(body)
    assert o["tools"][0]["function"]["name"] == "add"
    assert o["messages"][1]["tool_calls"][0]["function"]["arguments"] == json.dumps({"a": 2})
    assert o["messages"][2] == {"role": "tool", "tool_call_id": "t1", "content": "4"}
    back = from_openai(
        {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [{"id": "c", "function": {"name": "add", "arguments": '{"a": 1}'}}],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        "p/m",
    )
    assert (
        back["content"] == [{"type": "tool_use", "id": "c", "name": "add", "input": {"a": 1}}]
        and back["stop_reason"] == "tool_use"
    )
    assert "input_json_delta" in sse(back)
