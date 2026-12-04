"""A small client for any OpenAI-compatible chat endpoint (vLLM, ancore serve, OpenAI, ...)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from .trace import ModelCall, Trace


class ModelError(RuntimeError):
    pass


class ChatModel:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 512,
        timeout: float = 300,
        extra_body: dict[str, Any] | None = None,
        transport: httpx.BaseTransport | None = None,  # tests pass a fake endpoint here
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_body = extra_body or {}
        self._http = httpx.Client(
            timeout=timeout, transport=transport, headers={"Authorization": f"Bearer {api_key}"} if api_key else {}
        )

    def chat(self, messages: list[dict[str, Any]], trace: Trace | None = None, **overrides: Any) -> str:
        """Send messages, return the reply text. The call (timing, tokens) is recorded on the trace."""
        return self.complete(messages, trace, **overrides).get("content") or ""

    def complete(self, messages: list[dict[str, Any]], trace: Trace | None = None, **overrides: Any) -> dict[str, Any]:
        """Like chat(), but returns the whole assistant message (content, and tool_calls when tools= is given)."""
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            **self.extra_body,
            **overrides,
        }
        t0 = time.time()
        call = ModelCall(model=self.model, seconds=0.0)
        try:
            r = self._http.post(f"{self.base_url}/chat/completions", json=body)
            if r.status_code >= 400:
                raise ModelError(f"HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            usage = data.get("usage") or {}
            call.prompt_tokens = usage.get("prompt_tokens", 0)
            call.completion_tokens = usage.get("completion_tokens", 0)
            msg = data["choices"][0]["message"]
            return {
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {}),
            }
        except (httpx.HTTPError, KeyError, ValueError) as e:
            call.error = str(e)
            raise ModelError(f"model call failed: {e}") from e
        except ModelError as e:
            call.error = str(e)
            raise
        finally:
            call.seconds = round(time.time() - t0, 3)
            if trace is not None:
                trace.model_calls.append(call)

    def decide(self, text: str | None = None, labels: list[str] | None = None, messages: list | None = None) -> dict:
        """Call a decision model (POST /decide): returns {"label", "probs"}."""
        body = {"model": self.model, **({"input": text} if text is not None else {"messages": messages or []})}
        if labels:
            body["labels"] = labels
        try:
            r = self._http.post(f"{self.base_url}/decide", json=body)
        except httpx.HTTPError as e:
            raise ModelError(f"decision call failed: {e}") from e
        if r.status_code >= 400:
            raise ModelError(f"HTTP {r.status_code}: {r.text[:300]}")
        return r.json()
