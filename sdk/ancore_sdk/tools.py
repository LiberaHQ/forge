"""Tools: expose Environment methods to the model, and a ready-made agent that uses them.

    from ancore_sdk import Environment
    from ancore_sdk.tools import tool, ToolAgent

    class Shop(Environment):
        def reset(self, task):
            self.stock = task["stock"]
            return task["question"]

        @tool
        def check_stock(self, item: str) -> int:
            "How many of an item are in stock."
            return self.stock.get(item, 0)

        def step(self, action, trace):        # ToolAgent calls step() only with its final answer
            return None, True

ancore.yaml:   agents: {shopper: ancore_sdk.tools:ToolAgent}   (config: system_prompt, max_tool_calls)

Tool results are recorded on the trace (trace.tool_calls) so graders can check what the agent did.
"""

from __future__ import annotations

import inspect
import json
import time
import typing
from collections.abc import Callable
from typing import Any

from .base import Agent, Environment
from .trace import Trace

_JSON = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


def tool(fn: Callable | None = None, *, name: str | None = None, description: str | None = None):
    """Mark an Environment method as a tool the agent may call. Type hints become the JSON schema."""

    def wrap(f: Callable) -> Callable:
        f.__ancore_tool__ = {"name": name or f.__name__, "description": description or (inspect.getdoc(f) or "")}
        return f

    return wrap(fn) if fn is not None else wrap


def _schema(f: Callable) -> dict:
    hints = typing.get_type_hints(f)
    props, required = {}, []
    for pname, p in inspect.signature(f).parameters.items():
        if pname == "self" or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        t = hints.get(pname, str)
        origin = typing.get_origin(t) or t
        props[pname] = {"type": _JSON.get(origin, "string")}
        if p.default is inspect.Parameter.empty:
            required.append(pname)
    return {"type": "object", "properties": props, "required": required}


def tools_of(env: Environment) -> dict[str, Callable]:
    out = {}
    for _, m in inspect.getmembers(env, predicate=callable):
        meta = getattr(m, "__ancore_tool__", None)
        if meta:
            out[meta["name"]] = m
    return out


def tool_schemas(env: Environment) -> list[dict]:
    remote = getattr(env, "remote_tool_schemas", None)
    if remote is not None:  # a harness on your own servers (ancore_sdk.remote)
        return remote()
    return [
        {
            "type": "function",
            "function": {
                "name": n,
                "description": m.__ancore_tool__["description"],
                "parameters": _schema(m),
            },
        }
        for n, m in sorted(tools_of(env).items())
    ]


def call_tool(env: Environment, name: str, arguments: dict | str, trace: Trace | None = None) -> str:
    """Run one tool call; errors come back as text the model can read (and are recorded)."""
    fns = tools_of(env)
    t0 = time.time()
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
        if hasattr(env, "call_remote_tool"):
            fns = {name: lambda **kw: env.call_remote_tool(name, kw)}
        if name not in fns:
            raise KeyError(f"no tool named {name!r} (have: {', '.join(sorted(fns))})")
        result = fns[name](**args)
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        error = None
    except Exception as e:  # noqa: BLE001 - the model sees the error and may try again
        text, error, args = f"error: {e.__class__.__name__}: {e}", str(e), arguments
    if trace is not None:
        trace.metadata.setdefault("tool_calls", []).append(
            {
                "name": name,
                "arguments": args,
                "result": text[:2000],
                "error": error,
                "seconds": round(time.time() - t0, 3),
            }
        )
    return text


class ToolAgent(Agent):
    """Calls the model with the environment's tools until it answers without a tool call.
    config: system_prompt, max_tool_calls (10). Needs the environment: run_episode hands it over."""

    env: Environment | None = None

    def act(self, observation: Any, trace: Trace) -> Any:
        if not trace.messages and self.config.get("system_prompt"):
            trace.add_message("system", self.config["system_prompt"])
        if observation is not None:
            trace.add_message("user", str(observation))
        schemas = tool_schemas(self.env) if self.env is not None else []
        for _ in range(int(self.config.get("max_tool_calls", 10)) + 1):
            msg = self.model.complete(trace.messages, trace, **({"tools": schemas} if schemas else {}))
            calls = msg.get("tool_calls") or []
            trace.messages.append(msg)
            if not calls:
                return msg.get("content", "")
            for c in calls:
                result = call_tool(self.env, c["function"]["name"], c["function"].get("arguments", "{}"), trace)
                trace.messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
        return "stopped: too many tool calls"


def run_subagent(agent: Agent, prompt: str, trace: Trace | None = None, env: Environment | None = None) -> str:
    """Run another agent on its own conversation (e.g. from inside a tool) and return its answer.
    Its messages are kept on the parent trace under metadata["subagents"]."""
    sub = Trace(task_id=f"{trace.task_id if trace else 'sub'}/sub", task={"prompt": prompt})
    if env is not None and hasattr(agent, "env"):
        agent.env = env
    answer = agent.act(prompt, sub)
    if trace is not None:
        trace.metadata.setdefault("subagents", []).append(
            {"prompt": prompt, "answer": answer, "messages": sub.messages, "model_calls": len(sub.model_calls)}
        )
        trace.model_calls.extend(sub.model_calls)
    return answer if isinstance(answer, str) else str(answer)
