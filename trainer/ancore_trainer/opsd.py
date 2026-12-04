"""On-policy self-distillation (OPSD) with hints.

    python -m ancore_trainer.opsd --config runs/<id>/spec.json

Rows: {"prompt": "...", "hint": "..."} (or "messages" ending with the user turn; or a hinter from ancore.yaml
computes the hint from the whole task). See OPSDSpec for the two modes.
Writes the same outputs as sft.py (adapter/, metrics.jsonl, summary.json).
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

import torch
import torch.nn.functional as F

from .models import chat_prompt, gpu_mem_gb, load_base, load_tokenizer
from .spec import OPSDSpec, load_opsd_spec
from .train_common import add_adapter, load_secrets


def load_rows(spec: OPSDSpec) -> list[dict]:
    rows = [json.loads(ln) for ln in Path(spec.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if spec.shuffle:
        random.Random(spec.seed).shuffle(rows)
    if spec.max_train_examples and spec.max_train_examples > 0:
        rows = rows[: spec.max_train_examples]
    return rows


def project(spec: OPSDSpec):
    if not spec.project_dir:
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ancore_sdk import AncoreProject

    return AncoreProject(Path(spec.project_dir) / spec.project_file)


def prompt_text(row: dict) -> str:
    if row.get("prompt"):
        return str(row["prompt"])
    if row.get("input"):
        return str(row["input"])
    msgs = row.get("messages") or []
    return next((m["content"] for m in reversed(msgs) if m.get("role") == "user"), "")


def hint_for(row: dict, hinter) -> str:
    return str(hinter.hint(row)) if hinter is not None else str(row.get("hint") or "")


def encode(tok, text: str, device) -> torch.Tensor:
    p = chat_prompt(tok, [{"role": "user", "content": text}])
    return tok(p, return_tensors="pt", add_special_tokens=False)["input_ids"].to(device)


def log_row(path: Path, row: dict) -> None:
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")


def reverse_kl(spec: OPSDSpec, model, s_ids, t_ids, ans) -> torch.Tensor:
    """Mean per-token KL(student || hinted teacher) over the answer tokens; gradient flows to the student."""
    with torch.no_grad(), torch.autocast("cuda", dtype=torch.float16, enabled=spec.precision == "fp16"):
        t_logits = model(torch.cat([t_ids, ans], 1)).logits[:, t_ids.shape[1] - 1 : -1].float()
    with torch.autocast("cuda", dtype=torch.float16, enabled=spec.precision == "fp16"):
        s_logits = model(torch.cat([s_ids, ans], 1)).logits[:, s_ids.shape[1] - 1 : -1].float()
    s_lp, t_lp = F.log_softmax(s_logits, -1), F.log_softmax(t_logits, -1)
    return (s_lp.exp() * (s_lp - t_lp)).sum(-1).mean()


def sample(spec: OPSDSpec, model, tok, ids) -> torch.Tensor:
    model.eval()
    with torch.no_grad():
        gen = model.generate(
            ids,
            do_sample=True,
            temperature=spec.temperature,
            top_p=0.95,
            max_new_tokens=spec.max_completion_length,
            pad_token_id=tok.pad_token_id,
        )
    model.train()
    return gen[:, ids.shape[1] :]


def step_loss_for(spec: OPSDSpec, model, tok, s_ids, t_ids):
    """online: the student answers, the hinted model scores those tokens (reverse KL).
    one_step: the hinted model answers now, and the student learns that answer (cross-entropy), every step."""
    if spec.mode == "one_step":
        ans = sample(spec, model, tok, t_ids)
        if ans.shape[1] == 0:
            return None
        full = torch.cat([s_ids, ans], 1)
        labels = full.clone()
        labels[:, : s_ids.shape[1]] = -100
        with torch.autocast("cuda", dtype=torch.float16, enabled=spec.precision == "fp16"):
            return model(full, labels=labels).loss.float()
    ans = sample(spec, model, tok, s_ids)
    if ans.shape[1] == 0:
        return None
    return reverse_kl(spec, model, s_ids, t_ids, ans)


def evaluate(spec: OPSDSpec, model, tok, rows: list[dict], hinter, grader) -> dict:
    """How far the model without the hint is from itself with the hint (mean reverse KL, lower = it has learned
    what the hint teaches), and, with a grader, pass rates without and with the hint."""
    from ancore_sdk import Trace

    kls, plain, hinted = [], [], []
    model.eval()
    for n, row in enumerate(rows):
        q = prompt_text(row)
        s_ids = encode(tok, q, model.device)
        t_ids = encode(tok, spec.hint_template.format(prompt=q, hint=hint_for(row, hinter)), model.device)
        ans = sample(spec, model, tok, s_ids)
        model.eval()
        if ans.shape[1]:
            with torch.no_grad():
                kls.append(float(reverse_kl(spec, model, s_ids, t_ids, ans)))
        if grader is not None:
            for ids, bucket in ((s_ids, plain), (t_ids, hinted)):
                a = ans if ids is s_ids else sample(spec, model, tok, ids)
                text = tok.decode(a[0], skip_special_tokens=True).strip()
                tr = Trace(
                    task_id=str(row.get("id", n)),
                    task=row,
                    messages=[{"role": "user", "content": q}, {"role": "assistant", "content": text}],
                )
                try:
                    bucket.append(
                        float(grader.grade(tr, {**row, **(row.get("grader_params") or {})}).score)
                        >= spec.pass_threshold
                    )
                except Exception:  # noqa: BLE001
                    bucket.append(False)
    out = {"eval_only": True, "prompts": len(rows), "mean_reverse_kl": round(sum(kls) / max(1, len(kls)), 5)}
    if grader is not None:
        out.update(
            pass_rate_without_hint=round(sum(plain) / max(1, len(plain)), 4),
            pass_rate_with_hint=round(sum(hinted) / max(1, len(hinted)), 4),
        )
    return out


def online(spec: OPSDSpec, model, tok, rows: list[dict], hinter, out: Path) -> dict:
    """Each step: online = reverse KL toward the hinted model on the student's own answers;
    one_step = the hinted model's fresh answers as SFT targets."""
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=spec.learning_rate, weight_decay=spec.weight_decay)
    per_step = spec.per_device_batch_size * spec.grad_accum_steps
    total = spec.max_steps if spec.max_steps > 0 else max(1, math.ceil(len(rows) * spec.epochs / per_step))
    warm = min(spec.warmup_steps, total // 5)

    def lr_at(step: int) -> float:
        if step < warm:
            return (step + 1) / max(1, warm)
        frac = (step - warm) / max(1, total - warm)
        if spec.lr_scheduler == "constant":
            return 1.0
        if spec.lr_scheduler == "linear":
            return max(spec.min_lr_ratio, 1 - frac)
        return spec.min_lr_ratio + (1 - spec.min_lr_ratio) * 0.5 * (1 + math.cos(math.pi * frac))

    scaler = torch.amp.GradScaler("cuda", enabled=spec.precision == "fp16" and torch.cuda.is_available())
    i, losses = 0, []
    for step in range(total):
        for g in opt.param_groups:
            g["lr"] = spec.learning_rate * lr_at(step)
        opt.zero_grad()
        step_loss = 0.0
        for _ in range(spec.grad_accum_steps):
            batch = [rows[(i + k) % len(rows)] for k in range(spec.per_device_batch_size)]
            i += spec.per_device_batch_size
            for row in batch:
                q = prompt_text(row)
                hint = hint_for(row, hinter)
                s_ids = encode(tok, q, model.device)
                t_ids = encode(tok, spec.hint_template.format(prompt=q, hint=hint), model.device)
                loss_value = step_loss_for(spec, model, tok, s_ids, t_ids)
                if loss_value is None:
                    continue
                loss = loss_value / (spec.grad_accum_steps * len(batch))
                kl = loss_value
                scaler.scale(loss).backward()
                step_loss += float(kl) / len(batch)
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        scaler.step(opt)
        scaler.update()
        losses.append(step_loss / spec.grad_accum_steps)
        log_row(
            out / "metrics.jsonl", {"step": step + 1, "loss": losses[-1], "learning_rate": opt.param_groups[0]["lr"]}
        )
        print(f"step {step + 1}/{total} reverse-KL {losses[-1]:.4f}", flush=True)
        if spec.save_steps and (step + 1) % spec.save_steps == 0 and step + 1 < total:
            ck = out / "trainer_state" / f"checkpoint-{step + 1}"
            model.save_pretrained(ck)
    return {"steps": total, "first_loss": losses[0] if losses else None, "last_loss": losses[-1] if losses else None}


def offline(spec: OPSDSpec, model, tok, rows: list[dict], hinter, grader, out: Path) -> dict:
    """Hinted answers written once (kept only if the grader passes them), then SFT without hints."""
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    from .train_common import schedule_args

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    kept = []
    model.eval()
    for n, row in enumerate(rows):
        q = prompt_text(row)
        ids = encode(tok, spec.hint_template.format(prompt=q, hint=hint_for(row, hinter)), model.device)
        with torch.no_grad():
            gen = model.generate(
                ids,
                do_sample=True,
                temperature=spec.temperature,
                max_new_tokens=spec.max_completion_length,
                num_return_sequences=spec.samples_per_prompt,
                pad_token_id=tok.pad_token_id,
            )
        for g in gen:
            text = tok.decode(g[ids.shape[1] :], skip_special_tokens=True).strip()
            if grader is not None:
                from ancore_sdk import Trace

                tr = Trace(
                    task_id=str(row.get("id", n)),
                    task=row,
                    messages=[{"role": "user", "content": q}, {"role": "assistant", "content": text}],
                )
                try:
                    if float(grader.grade(tr, {**row, **(row.get("grader_params") or {})}).score) < spec.pass_threshold:
                        continue
                except Exception:  # noqa: BLE001
                    continue
            kept.append({"messages": [{"role": "user", "content": q}, {"role": "assistant", "content": text}]})
            break  # one good answer per prompt
        if (n + 1) % 10 == 0:
            print(f"hinted answers: {n + 1}/{len(rows)} prompts, kept {len(kept)}", flush=True)
    log_row(out / "metrics.jsonl", {"step": 0, "kept_examples": len(kept), "prompts": len(rows)})
    if not kept:
        raise SystemExit("no hinted answer passed the grader; lower pass_threshold or check the hints")
    (out / "distilled.jsonl").write_text("".join(json.dumps(r) + "\n" for r in kept))
    model.train()
    cfg = SFTConfig(
        output_dir=str(out / "trainer_state"),
        num_train_epochs=spec.epochs,
        max_steps=spec.max_steps,
        per_device_train_batch_size=spec.per_device_batch_size,
        gradient_accumulation_steps=spec.grad_accum_steps,
        learning_rate=spec.learning_rate,
        warmup_steps=spec.warmup_steps,
        logging_steps=spec.logging_steps,
        save_strategy="steps" if spec.save_steps > 0 else "no",
        save_steps=spec.save_steps if spec.save_steps > 0 else 500,
        fp16=spec.precision == "fp16",
        bf16=False,
        max_length=spec.max_seq_length,
        seed=spec.seed,
        **{k: v for k, v in schedule_args(spec).items() if not k.startswith("eval")},
    )
    from .sft import JsonlMetrics

    metrics = JsonlMetrics(out / "metrics.jsonl", append=True)
    trainer = SFTTrainer(
        model=model, args=cfg, train_dataset=Dataset.from_list(kept), processing_class=tok, callbacks=[metrics]
    )
    for p in trainer.model.parameters():
        if p.requires_grad and p.dtype != torch.float32:
            p.data = p.data.float()
    trainer.train()
    return {
        "steps": trainer.state.global_step,
        "first_loss": metrics.losses[0] if metrics.losses else None,
        "last_loss": metrics.losses[-1] if metrics.losses else None,
        "kept_examples": len(kept),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()
    spec = load_opsd_spec(args.config, args.set)
    load_secrets(spec)
    out = Path(spec.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "spec.json").write_text(spec.to_json())
    (out / "metrics.jsonl").write_text("")
    torch.manual_seed(spec.seed)

    proj = project(spec)
    hinter = proj.get("hinters", spec.hinter).make() if (proj and spec.hinter) else None
    grader = proj.get("graders", spec.grader).make() if (proj and spec.grader) else None
    tok = load_tokenizer(spec.model, padding_side="left")
    model = load_base(spec.model, spec.precision, spec.load_in_4bit)
    model = add_adapter(model, spec)
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    rows = load_rows(spec)
    missing = sum(1 for r in rows if not hint_for(r, hinter))
    if missing == len(rows):
        raise SystemExit("no hints: give rows a 'hint' field or set a hinter from ancore.yaml")
    print(f"OPSD ({spec.mode}) on {len(rows)} prompts" + (f", {missing} without a hint" if missing else ""), flush=True)

    t0 = time.time()
    if spec.mode == "eval":
        info = evaluate(spec, model, tok, rows, hinter, grader)
        summary = {"model": spec.model, "method": "opsd-eval", **info, "runtime_min": round((time.time() - t0) / 60, 1)}
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary, indent=2))
        return
    info = (
        online(spec, model, tok, rows, hinter, out)
        if spec.mode in ("online", "one_step")
        else offline(spec, model, tok, rows, hinter, grader, out)
    )
    model.save_pretrained(out / "adapter")
    tok.save_pretrained(out / "adapter")
    summary = {
        "model": spec.model,
        "method": f"opsd-{spec.mode}",
        **info,
        "runtime_min": round((time.time() - t0) / 60, 1),
        "peak_gpu_mem_gb": round(gpu_mem_gb(), 2),
        "adapter_dir": str(out / "adapter"),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
