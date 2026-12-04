"""Decision models: a LoRA classifier on a chat model.

    python -m ancore_trainer.decision --config runs/<id>/spec.json

Loss: cross-entropy over the labels' first tokens at the answer position, against a hard label or target
probabilities. Held-out accuracy is logged. Serve it like any deployment and call /v1/decide.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path

import torch
import torch.nn.functional as F

from .models import chat_prompt, decision_messages, gpu_mem_gb, label_token_ids, load_base, load_tokenizer
from .spec import load_decision_spec
from .train_common import add_adapter, load_secrets


def target(row: dict, labels: list[str]) -> torch.Tensor:
    if isinstance(row.get("probs"), dict):
        t = torch.tensor([float(row["probs"].get(lbl, 0.0)) for lbl in labels])
        return t / t.sum() if t.sum() > 0 else torch.full((len(labels),), 1 / len(labels))
    t = torch.zeros(len(labels))
    t[labels.index(row["label"])] = 1.0
    return t


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()
    spec = load_decision_spec(args.config, args.set)
    load_secrets(spec)
    out = Path(spec.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "spec.json").write_text(spec.to_json())
    (out / "metrics.jsonl").write_text("")
    torch.manual_seed(spec.seed)

    labels = list(spec.labels)
    rows = [json.loads(ln) for ln in Path(spec.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
    rows = [r for r in rows if r.get("label") in labels or isinstance(r.get("probs"), dict)]
    if spec.shuffle:
        random.Random(spec.seed).shuffle(rows)
    n_eval = min(spec.max_eval_examples, max(1, len(rows) // 10)) if len(rows) > 10 else 0
    held, train = rows[:n_eval], rows[n_eval:]
    if spec.max_train_examples and spec.max_train_examples > 0:
        train = train[: spec.max_train_examples]
    print(f"decision model, labels {labels}: {len(train)} training rows, {len(held)} held out", flush=True)

    tok = load_tokenizer(spec.model, padding_side="left")
    ids = label_token_ids(tok, labels)
    model = add_adapter(load_base(spec.model, spec.precision, spec.load_in_4bit), spec)
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=spec.learning_rate, weight_decay=spec.weight_decay)
    scaler = torch.amp.GradScaler("cuda", enabled=spec.precision == "fp16" and torch.cuda.is_available())
    bs = spec.per_device_batch_size
    total = (
        spec.max_steps
        if spec.max_steps > 0
        else max(1, math.ceil(len(train) * spec.epochs / (bs * spec.grad_accum_steps)))
    )

    def logits_for(batch: list[dict]) -> torch.Tensor:
        texts = [
            chat_prompt(tok, decision_messages(str(r.get("input", r.get("prompt"))), labels, spec.instructions))
            for r in batch
        ]
        enc = tok(
            texts,
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=spec.max_seq_length,
            add_special_tokens=False,
        ).to(model.device)
        with torch.autocast("cuda", dtype=torch.float16, enabled=spec.precision == "fp16"):
            return model(**enc).logits[:, -1, ids].float()

    def evaluate() -> float | None:
        if not held:
            return None
        model.eval()
        right = 0
        with torch.no_grad():
            for k in range(0, len(held), bs):
                b = held[k : k + bs]
                pred = logits_for(b).argmax(-1).tolist()
                right += sum(int(target(r, labels).argmax()) == p for r, p in zip(b, pred, strict=True))
        model.train()
        return right / len(held)

    before = evaluate()
    if before is not None:
        print(f"held-out accuracy before training: {before:.3f}", flush=True)
    t0, i, losses = time.time(), 0, []
    model.train()
    for step in range(total):
        frac = step / max(1, total)
        for g in opt.param_groups:
            g["lr"] = spec.learning_rate * (
                0.5 * (1 + math.cos(math.pi * frac))
                if spec.lr_scheduler == "cosine"
                else 1 - frac
                if spec.lr_scheduler == "linear"
                else 1
            )
        opt.zero_grad()
        tot = 0.0
        for _ in range(spec.grad_accum_steps):
            b = [train[(i + k) % len(train)] for k in range(bs)]
            i += bs
            tgt = torch.stack([target(r, labels) for r in b]).to(model.device)
            loss = -(tgt * F.log_softmax(logits_for(b), -1)).sum(-1).mean() / spec.grad_accum_steps
            scaler.scale(loss).backward()
            tot += float(loss)
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        scaler.step(opt)
        scaler.update()
        losses.append(tot)
        row = {"step": step + 1, "loss": tot, "learning_rate": opt.param_groups[0]["lr"]}
        if spec.eval_every and (step + 1) % spec.eval_every == 0:
            row["eval_accuracy"] = evaluate()
        with (out / "metrics.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")
        if (step + 1) % max(1, spec.logging_steps) == 0:
            print(f"step {step + 1}/{total} loss {tot:.4f}", flush=True)
    after = evaluate()
    model.save_pretrained(out / "adapter")
    tok.save_pretrained(out / "adapter")
    (out / "adapter" / "decision.json").write_text(json.dumps({"labels": labels, "instructions": spec.instructions}))
    summary = {
        "model": spec.model,
        "method": "decision",
        "labels": labels,
        "steps": total,
        "first_loss": losses[0] if losses else None,
        "last_loss": losses[-1] if losses else None,
        "accuracy_before": before,
        "accuracy_after": after,
        "runtime_min": round((time.time() - t0) / 60, 1),
        "peak_gpu_mem_gb": round(gpu_mem_gb(), 2),
        "adapter_dir": str(out / "adapter"),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
