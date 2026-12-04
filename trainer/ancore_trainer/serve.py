"""Minimal OpenAI-compatible server on plain transformers (no vLLM needed).

    python -m ancore_trainer.serve --base Qwen/Qwen3-0.6B \
        --adapter outputs/sft-qwen3-0.6b/adapter --name my-first-model

Serves two model ids from one GPU, like vLLM with --enable-lora:
    my-first-model     base + your LoRA adapter
    Qwen/Qwen3-0.6B    the untouched base model (adapter switched off)

Endpoints: GET /health, GET /v1/models, POST /v1/chat/completions (stream or not).
Binds to 127.0.0.1 by default: reach it through an SSH tunnel. If the env var
ANCORE_SERVE_API_KEY is set, requests must send "Authorization: Bearer <key>".
One request runs at a time; this is a test server, not production serving.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
import uuid
from contextlib import nullcontext
from typing import Any

import torch
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from peft import PeftModel
from pydantic import BaseModel
from transformers import TextIteratorStreamer

from .models import chat_prompt, decision_messages, label_token_ids, load_base, load_tokenizer


class ChatRequest(BaseModel):
    model: str
    messages: list[dict[str, Any]]
    max_tokens: int | None = None
    max_completion_tokens: int | None = None
    temperature: float = 0.7
    top_p: float = 0.8
    stream: bool = False
    # Repetition control. repetition_penalty is the vLLM/transformers knob (1.0 = off, ~1.1-1.3 = discourage
    # repeats). OpenAI's frequency_penalty / presence_penalty (0..2) are mapped onto it when it isn't given.
    repetition_penalty: float | None = None
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0
    # vLLM-style extra: {"enable_thinking": true} turns Qwen3 reasoning back on
    chat_template_kwargs: dict[str, Any] | None = None
    # OpenAI tool calling: the model may answer with tool_calls instead of text
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None


TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def parse_tool_calls(text: str) -> tuple[str, list[dict]]:
    """Qwen-style <tool_call>{"name": ..., "arguments": {...}}</tool_call> blocks -> OpenAI tool_calls."""
    calls = []
    for m in TOOL_CALL.finditer(text):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        calls.append(
            {
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {"name": obj.get("name", ""), "arguments": json.dumps(obj.get("arguments", {}))},
            }
        )
    return (TOOL_CALL.sub("", text).strip() if calls else text), calls


def template_message(m: dict) -> dict:
    """OpenAI message -> what chat templates expect (tool call arguments as objects, tool results as text)."""
    out = {"role": m.get("role", "user"), "content": _text(m.get("content"))}
    if m.get("tool_calls"):
        out["tool_calls"] = [
            {
                "type": "function",
                "function": {
                    "name": c["function"]["name"],
                    "arguments": json.loads(c["function"]["arguments"])
                    if isinstance(c["function"].get("arguments"), str)
                    else c["function"].get("arguments", {}),
                },
            }
            for c in m["tool_calls"]
        ]
    if m.get("tool_call_id"):
        out["tool_call_id"] = m["tool_call_id"]
    return out


def _text(content: Any) -> str:
    """OpenAI allows content as a string or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


class DecideIn(BaseModel):
    model: str
    input: str | None = None
    messages: list[dict[str, Any]] | None = None  # decide about a conversation (rendered as text)
    labels: list[str] | None = None  # default: the labels the decision model was trained with
    instructions: str | None = None


class LoraIn(BaseModel):
    lora_name: str
    lora_path: str | None = None


def build_app(base_name: str, adapter: str | None, name: str, precision: str) -> FastAPI:
    tokenizer = load_tokenizer(adapter or base_name, padding_side="left")
    state: dict[str, Any] = {"model": load_base(base_name, precision, load_in_4bit=False), "peft": False}
    state["model"].eval()
    adapters: dict[str, str] = {}  # served name -> folder; the base model is always served too
    lock = threading.Lock()
    api_key = os.environ.get("ANCORE_SERVE_API_KEY")

    def load_adapter(lora_name: str, path: str) -> None:
        with lock:
            if lora_name in adapters:
                return
            if not state["peft"]:
                state["model"] = PeftModel.from_pretrained(state["model"], path, adapter_name=lora_name)
                state["peft"] = True
            else:
                state["model"].load_adapter(path, adapter_name=lora_name)
            state["model"].eval()
            adapters[lora_name] = path

    if adapter:
        load_adapter(name, adapter)

    app = FastAPI(title="ancore serve")

    def check_auth(authorization: str | None) -> None:
        if api_key and authorization != f"Bearer {api_key}":
            raise HTTPException(401, "invalid API key")

    def served() -> list[str]:
        return [base_name, *adapters]

    @app.get("/health")
    def health():
        return {"status": "ok", "base": base_name, "models": served()}

    @app.get("/v1/models")
    def models(authorization: str | None = Header(None)):
        check_auth(authorization)
        now = int(time.time())
        return {
            "object": "list",
            "data": [{"id": m, "object": "model", "created": now, "owned_by": "ancore"} for m in served()],
        }

    # Same endpoints as vLLM's runtime LoRA loading, so the serving manager can drive either.
    @app.post("/v1/load_lora_adapter")
    def load_lora(body: LoraIn, authorization: str | None = Header(None)):
        check_auth(authorization)
        if not body.lora_path:
            raise HTTPException(422, "lora_path is required")
        try:
            load_adapter(body.lora_name, body.lora_path)
        except (OSError, ValueError) as e:
            raise HTTPException(400, f"could not load adapter: {e}") from e
        return {"status": "ok", "models": served()}

    @app.post("/v1/unload_lora_adapter")
    def unload_lora(body: LoraIn, authorization: str | None = Header(None)):
        check_auth(authorization)
        with lock:
            if body.lora_name not in adapters:
                raise HTTPException(404, f"adapter '{body.lora_name}' is not loaded")
            adapters.pop(body.lora_name)
            m = state["model"]
            if body.lora_name in getattr(m, "peft_config", {}) and len(m.peft_config) > 1:
                if m.active_adapter == body.lora_name:
                    m.set_adapter(next(n for n in m.peft_config if n != body.lora_name))
                m.delete_adapter(body.lora_name)
        return {"status": "ok", "models": served()}

    @app.post("/v1/decide")
    def decide(req: DecideIn, authorization: str | None = Header(None)):
        """Probability of each label (the decision model's first-token logits); label = the most likely."""
        check_auth(authorization)
        if req.model not in served():
            raise HTTPException(404, f"model '{req.model}' not found; have {served()}")
        meta = {}
        path = adapters.get(req.model)
        if path and os.path.exists(os.path.join(path, "decision.json")):
            meta = json.load(open(os.path.join(path, "decision.json")))
        labels = req.labels or meta.get("labels")
        if not labels or len(labels) < 2:
            raise HTTPException(422, "give at least two labels")
        text = req.input
        if text is None and req.messages:
            text = "\n".join(f"{m.get('role', 'user').upper()}: {_text(m.get('content'))}" for m in req.messages)
        if not text:
            raise HTTPException(422, "give input or messages")
        try:
            ids = label_token_ids(tokenizer, labels)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        msgs = decision_messages(
            text, labels, req.instructions if req.instructions is not None else meta.get("instructions", "")
        )
        enc = tokenizer(chat_prompt(tokenizer, msgs), return_tensors="pt", add_special_tokens=False).to(
            state["model"].device
        )
        model = state["model"]
        with lock:
            ctx = nullcontext()
            if req.model in adapters:
                model.set_adapter(req.model)
            elif state["peft"]:
                ctx = model.disable_adapter()
            with ctx, torch.inference_mode():
                logits = model(**enc).logits[0, -1, ids].float()
        probs = torch.softmax(logits, -1).tolist()
        best = max(range(len(labels)), key=lambda k: probs[k])
        return {
            "model": req.model,
            "label": labels[best],
            "probs": {lbl: round(p, 6) for lbl, p in zip(labels, probs, strict=True)},
            "usage": {"prompt_tokens": int(enc["input_ids"].shape[1]), "completion_tokens": 0},
        }

    @app.post("/v1/chat/completions")
    def chat(req: ChatRequest, authorization: str | None = Header(None)):
        check_auth(authorization)
        if req.model not in served():
            raise HTTPException(404, f"model '{req.model}' not found; have {served()}")
        model = state["model"]
        msgs = [template_message(m) for m in req.messages]
        kwargs = req.chat_template_kwargs or {}
        tools = req.tools if req.tool_choice != "none" else None
        prompt = chat_prompt(tokenizer, msgs, enable_thinking=bool(kwargs.get("enable_thinking", False)), tools=tools)
        enc = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        max_new = req.max_completion_tokens or req.max_tokens or 512
        sample = req.temperature > 0
        gen_kwargs = dict(
            **enc,
            max_new_tokens=max_new,
            do_sample=sample,
            temperature=req.temperature if sample else None,
            top_p=req.top_p if sample else None,
            top_k=None if not sample else 20,
            repetition_penalty=req.repetition_penalty
            or 1.0 + 0.15 * max(req.frequency_penalty, req.presence_penalty, 0.0),
            pad_token_id=tokenizer.pad_token_id,
        )
        rid = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created = int(time.time())
        prompt_tokens = enc["input_ids"].shape[1]

        def adapter_ctx():
            """Call with the lock held: picks the adapter (or none) for this request."""
            if req.model in adapters:
                model.set_adapter(req.model)
                return nullcontext()
            return model.disable_adapter() if state["peft"] else nullcontext()

        if not req.stream:
            with lock:
                with adapter_ctx(), torch.inference_mode():
                    out = model.generate(**gen_kwargs)
            new = out[0, prompt_tokens:]
            text = tokenizer.decode(new, skip_special_tokens=True).strip()
            finish = "length" if len(new) >= max_new else "stop"
            message: dict[str, Any] = {"role": "assistant", "content": text}
            if tools:
                text, calls = parse_tool_calls(text)
                if calls:
                    message, finish = {"role": "assistant", "content": text or None, "tool_calls": calls}, "tool_calls"
            return {
                "id": rid,
                "object": "chat.completion",
                "created": created,
                "model": req.model,
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": len(new),
                    "total_tokens": prompt_tokens + len(new),
                },
            }

        def chunk(delta: dict, finish: str | None = None) -> str:
            body = {
                "id": rid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": req.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            return f"data: {json.dumps(body)}\n\n"

        def events():
            streamer = TextIteratorStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True, timeout=300)

            def run():
                # The generating thread owns the lock, so a client that hangs
                # up mid-stream can't leave the server locked.
                try:
                    with adapter_ctx(), torch.inference_mode():
                        model.generate(**gen_kwargs, streamer=streamer)
                finally:
                    lock.release()

            lock.acquire()
            threading.Thread(target=run, daemon=True).start()
            yield chunk({"role": "assistant", "content": ""})
            for piece in streamer:
                if piece:
                    yield chunk({"content": piece})
            yield chunk({}, "stop")
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="Qwen/Qwen3-0.6B")
    ap.add_argument("--adapter", help="LoRA adapter folder; omit to serve the base model only")
    ap.add_argument("--name", default="my-first-model", help="model id clients use for the adapter")
    ap.add_argument("--precision", default="fp16", choices=["fp16", "fp32"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    app = build_app(args.base, args.adapter, args.name, args.precision)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
