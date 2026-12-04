"""Before-and-after test: base model vs base + LoRA adapter on held-out rows.

    python -m ancore_trainer.compare --config configs/sft_qwen3_0.6b.json

Writes <output_dir>/compare.jsonl (one row per question: prompt, reference,
base answer, tuned answer, scores) and prints a summary. This grows into the
eval runner in Phase 3, where the token-F1 score becomes a pluggable Grader.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

import torch
from peft import PeftModel

from .data import load_split
from .models import chat_prompt, load_base, load_tokenizer
from .spec import load_spec


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def token_f1(pred: str, ref: str) -> float:
    """Cheap overlap score against the reference answer (0 to 1)."""
    p, r = _tokens(pred), _tokens(ref)
    if not p or not r:
        return 0.0
    common = sum((Counter(p) & Counter(r)).values())
    if common == 0:
        return 0.0
    prec, rec = common / len(p), common / len(r)
    return 2 * prec * rec / (prec + rec)


@torch.inference_mode()
def generate(model, tokenizer, prompts: list[str], max_new_tokens: int) -> list[str]:
    enc = tokenizer(prompts, return_tensors="pt", padding=True, add_special_tokens=False).to(model.device)
    out = model.generate(
        **enc,
        max_new_tokens=max_new_tokens,
        do_sample=False,
        temperature=None,
        top_p=None,
        top_k=None,
        repetition_penalty=1.1,
        pad_token_id=tokenizer.pad_token_id,
    )
    new = out[:, enc["input_ids"].shape[1] :]
    return [t.strip() for t in tokenizer.batch_decode(new, skip_special_tokens=True)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    ap.add_argument("--adapter", help="adapter folder (default: <output_dir>/adapter)")
    ap.add_argument("--n", type=int, default=30, help="number of held-out questions")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--max-new-tokens", type=int, default=256)
    ap.add_argument("--out", help="output JSONL (default: <output_dir>/compare.jsonl)")
    args = ap.parse_args()

    spec = load_spec(args.config, args.set + [f"max_eval_examples={args.n}"])
    adapter = args.adapter or spec.adapter_dir
    out_path = Path(args.out or Path(spec.output_dir) / "compare.jsonl")

    tokenizer = load_tokenizer(spec.model, padding_side="left")
    # Inference without 4-bit: small models fit in fp16 and run faster unquantized.
    base = load_base(spec.model, spec.precision, load_in_4bit=False)
    model = PeftModel.from_pretrained(base, adapter)
    model.eval()

    rows = load_split(spec, "eval")
    print(f"Comparing on {len(rows)} held-out questions (adapter: {adapter})")

    results = []
    t0 = time.time()
    for i in range(0, len(rows), args.batch_size):
        batch = rows.select(range(i, min(i + args.batch_size, len(rows))))
        prompts, refs, questions = [], [], []
        for r in batch:
            msgs = r["messages"]
            prompts.append(chat_prompt(tokenizer, msgs[:-1]))
            refs.append(msgs[-1]["content"])
            questions.append(next((m["content"] for m in reversed(msgs[:-1]) if m["role"] == "user"), ""))
        with model.disable_adapter():
            base_ans = generate(model, tokenizer, prompts, args.max_new_tokens)
        tuned_ans = generate(model, tokenizer, prompts, args.max_new_tokens)
        for q, ref, b, t in zip(questions, refs, base_ans, tuned_ans, strict=True):
            results.append(
                {
                    "id": len(results),
                    "question": q,
                    "reference": ref,
                    "base": b,
                    "tuned": t,
                    "base_f1": round(token_f1(b, ref), 4),
                    "tuned_f1": round(token_f1(t, ref), 4),
                }
            )
        print(f"  {len(results)}/{len(rows)} done")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n = len(results) or 1
    mean = lambda k: sum(r[k] for r in results) / n  # noqa: E731
    words = lambda k: sum(len(r[k].split()) for r in results) / n  # noqa: E731
    wins = sum(r["tuned_f1"] > r["base_f1"] for r in results)
    summary = {
        "questions": len(results),
        "base_f1": round(mean("base_f1"), 4),
        "tuned_f1": round(mean("tuned_f1"), 4),
        "tuned_better_on": wins,
        "base_avg_words": round(words("base"), 1),
        "tuned_avg_words": round(words("tuned"), 1),
        "reference_avg_words": round(words("reference"), 1),
        "identical_answers": sum(r["base"] == r["tuned"] for r in results),
        "minutes": round((time.time() - t0) / 60, 1),
        "file": str(out_path),
    }
    (out_path.with_suffix(".summary.json")).write_text(json.dumps(summary, indent=2))

    print("\n=== summary ===")
    print(json.dumps(summary, indent=2))
    for r in results[:2]:
        print("\n---", r["question"][:200])
        print("BASE :", r["base"][:300])
        print("TUNED:", r["tuned"][:300])


if __name__ == "__main__":
    main()
