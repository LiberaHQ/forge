"""Dataset loading shared by training and evaluation.

Both sides call load_split() with the same spec, so the eval rows are always
the ones training never saw.
"""

from __future__ import annotations

import os

from datasets import Dataset, load_dataset

from .spec import SFTSpec


def _to_messages(row: dict) -> dict:
    if "messages" in row and row["messages"]:
        msgs = [{"role": m["role"], "content": m["content"]} for m in row["messages"]]
    elif "prompt" in row and "completion" in row:
        msgs = [
            {"role": "user", "content": row["prompt"]},
            {"role": "assistant", "content": row["completion"]},
        ]
    else:
        raise ValueError(f"Row has neither 'messages' nor 'prompt'/'completion': {list(row)}")
    return {"messages": msgs}


def _is_local(name: str) -> bool:
    return name.endswith(".jsonl") or os.path.exists(name)


def load_split(spec: SFTSpec, role: str) -> Dataset:
    """role is 'train' or 'eval'. Returns a Dataset with one 'messages' column."""
    if role not in ("train", "eval"):
        raise ValueError(role)

    if _is_local(spec.dataset):
        full = load_dataset("json", data_files=spec.dataset, split="train")
        n_eval = min(spec.max_eval_examples, max(1, len(full) // 10))
        parts = full.train_test_split(test_size=n_eval, seed=spec.seed, shuffle=getattr(spec, "shuffle", True))
        ds = parts["train"] if role == "train" else parts["test"]
    else:
        split = spec.train_split if role == "train" else spec.eval_split
        ds = load_dataset(spec.dataset, split=split)

    limit = spec.max_train_examples if role == "train" else spec.max_eval_examples
    if getattr(spec, "shuffle", True):
        ds = ds.shuffle(seed=spec.seed)
    if limit and limit > 0:
        ds = ds.select(range(min(limit, len(ds))))

    ds = ds.map(_to_messages, remove_columns=ds.column_names)
    # Every example must end with an assistant turn to be useful for SFT/eval.
    ds = ds.filter(lambda r: r["messages"][-1]["role"] == "assistant")
    return ds
