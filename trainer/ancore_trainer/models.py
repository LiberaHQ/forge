"""Model and tokenizer loading, tuned for small, older GPUs (no bf16)."""

from __future__ import annotations

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


def torch_dtype(precision: str) -> torch.dtype:
    return torch.float16 if precision == "fp16" else torch.float32


def load_tokenizer(name_or_path: str, padding_side: str = "right"):
    tok = AutoTokenizer.from_pretrained(name_or_path)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    tok.padding_side = padding_side
    return tok


def load_base(model: str, precision: str = "fp16", load_in_4bit: bool = False):
    if not torch.cuda.is_available():
        raise SystemExit("No CUDA GPU found. Run this on the GPU machine.")
    dtype = torch_dtype(precision)
    quant = None
    if load_in_4bit:
        quant = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=dtype,
        )
    return AutoModelForCausalLM.from_pretrained(
        model,
        quantization_config=quant,
        dtype=dtype,
        device_map={"": 0},
        attn_implementation="sdpa",
    )


def chat_prompt(tokenizer, messages: list[dict], enable_thinking: bool = False, tools: list | None = None) -> str:
    """Render a prompt for generation. Qwen3 thinks by default; we turn it off
    so answers are short and comparable to the training data. tools: OpenAI-style tool schemas."""
    extra = {"tools": tools} if tools else {}
    try:
        return tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=enable_thinking,
            **extra,
        )
    except TypeError:  # templates without the flag
        return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, **extra)


def gpu_mem_gb() -> float:
    return torch.cuda.max_memory_allocated() / 1e9 if torch.cuda.is_available() else 0.0


def decision_messages(text: str, labels: list[str], instructions: str = "") -> list[dict]:
    """The prompt a decision model is trained and served with: answer with exactly one label."""
    system = (instructions + "\n" if instructions else "") + "Answer with exactly one of: " + ", ".join(labels) + "."
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


def label_token_ids(tokenizer, labels: list[str]) -> list[int]:
    """First token of each label (with and without a leading space we take the bare form); must differ."""
    ids = [tokenizer(lbl, add_special_tokens=False)["input_ids"][0] for lbl in labels]
    if len(set(ids)) != len(ids):
        raise ValueError(f"labels must start with different tokens: {labels}")
    return ids
