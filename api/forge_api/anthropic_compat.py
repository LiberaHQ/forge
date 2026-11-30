"""Anthropic Messages API <-> OpenAI chat format, so Anthropic SDK clients can call ancore deployments."""

from __future__ import annotations

import json
import uuid
from typing import Any


def _blocks(content: Any) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def to_openai(body: dict[str, Any]) -> dict[str, Any]:
    msgs: list[dict] = []
    system = body.get("system")
    if system:
        text = system if isinstance(system, str) else "".join(b.get("text", "") for b in _blocks(system))
        msgs.append({"role": "system", "content": text})
    for m in body.get("messages") or []:
        role = m.get("role", "user")
        texts, calls = [], []
        for b in _blocks(m.get("content")):
            t = b.get("type")
            if t == "text":
                texts.append(b.get("text", ""))
            elif t == "tool_use":
                calls.append(
                    {
                        "id": b.get("id") or f"toolu_{uuid.uuid4().hex[:12]}",
                        "type": "function",
                        "function": {"name": b.get("name", ""), "arguments": json.dumps(b.get("input") or {})},
                    }
                )
            elif t == "tool_result":
                c = b.get("content")
                c = c if isinstance(c, str) else "".join(x.get("text", "") for x in _blocks(c))
                msgs.append({"role": "tool", "tool_call_id": b.get("tool_use_id", ""), "content": c})
        if texts or calls:
            out: dict[str, Any] = {"role": role, "content": "".join(texts)}
            if calls:
                out["tool_calls"] = calls
            msgs.append(out)
    oai: dict[str, Any] = {"model": body.get("model"), "messages": msgs, "max_tokens": body.get("max_tokens", 1024)}
    for k in ("temperature", "top_p"):
        if body.get(k) is not None:
            oai[k] = body[k]
    if body.get("stop_sequences"):
        oai["stop"] = body["stop_sequences"]
    if body.get("tools"):
        oai["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                },
            }
            for t in body["tools"]
        ]
    return oai


STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}


def from_openai(data: dict[str, Any], model: str) -> dict[str, Any]:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content: list[dict] = []
    if msg.get("content"):
        content.append({"type": "text", "text": msg["content"]})
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        content.append({"type": "tool_use", "id": c.get("id", ""), "name": c["function"]["name"], "input": args})
    usage = data.get("usage") or {}
    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": STOP.get(choice.get("finish_reason") or "stop", "end_turn"),
        "stop_sequence": None,
        "usage": {"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)},
    }


def sse(message: dict[str, Any]) -> str:
    """The whole reply as Anthropic stream events (the gateway asks the model without streaming)."""

    def ev(name: str, obj: dict) -> str:
        return f"event: {name}\ndata: {json.dumps(obj)}\n\n"

    head = {**message, "content": [], "stop_reason": None, "usage": {**message["usage"], "output_tokens": 0}}
    out = [ev("message_start", {"type": "message_start", "message": head})]
    for i, block in enumerate(message["content"]):
        if block["type"] == "text":
            out.append(
                ev(
                    "content_block_start",
                    {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
                )
            )
            out.append(
                ev(
                    "content_block_delta",
                    {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": block["text"]}},
                )
            )
        else:
            start = {**block, "input": {}}
            out.append(ev("content_block_start", {"type": "content_block_start", "index": i, "content_block": start}))
            out.append(
                ev(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": i,
                        "delta": {"type": "input_json_delta", "partial_json": json.dumps(block["input"])},
                    },
                )
            )
        out.append(ev("content_block_stop", {"type": "content_block_stop", "index": i}))
    out.append(
        ev(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": message["usage"]["output_tokens"]},
            },
        )
    )
    out.append(ev("message_stop", {"type": "message_stop"}))
    return "".join(out)
