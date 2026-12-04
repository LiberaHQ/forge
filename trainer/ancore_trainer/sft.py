"""LoRA / QLoRA supervised fine-tuning driven by a JSON spec.

    python -m ancore_trainer.sft --config configs/sft_qwen3_0.6b.json
    python -m ancore_trainer.sft --config configs/sft_qwen3_0.6b.json --set max_steps=20

Writes to <output_dir>:
    adapter/            the LoRA adapter (adapter_model.safetensors + config)
    metrics.jsonl       one line per logging step (loss, lr, grad_norm, ...)
    spec.json           the exact spec this run used
    summary.json        first/last loss, runtime, peak GPU memory
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch
from peft import prepare_model_for_kbit_training
from transformers import TrainerCallback
from transformers.trainer_utils import get_last_checkpoint
from trl import SFTConfig, SFTTrainer

from .data import load_split
from .models import gpu_mem_gb, load_base, load_tokenizer
from .spec import load_spec
from .train_common import add_adapter, in_order, load_secrets, schedule_args, short_warmup, tensorboard_callbacks


class JsonlMetrics(TrainerCallback):
    """Append every log event to metrics.jsonl (the platform will tail this)."""

    def __init__(self, path: Path, append: bool = False):
        self.path = path
        if not append:
            self.path.write_text("")
        self.losses: list[float] = []

    def on_log(self, args, state, control, logs=None, **kwargs):
        if not logs:
            return
        row = {"step": state.global_step, "epoch": round(state.epoch or 0, 4), **logs}
        if "loss" in logs:
            self.losses.append(float(logs["loss"]))
        with self.path.open("a") as f:
            f.write(json.dumps(row) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, help="path to a JSON run spec")
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE", help="override spec fields")
    args = ap.parse_args()

    spec = load_spec(args.config, args.set)
    load_secrets(spec)
    out = Path(spec.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "spec.json").write_text(spec.to_json())
    print(spec.to_json())

    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"
    print(f"GPU: {gpu} | precision: {spec.precision} | 4-bit: {spec.load_in_4bit}")

    tokenizer = load_tokenizer(spec.model)
    model = load_base(spec.model, spec.precision, spec.load_in_4bit)
    model.config.use_cache = False

    if spec.load_in_4bit:
        model = prepare_model_for_kbit_training(
            model,
            use_gradient_checkpointing=spec.gradient_checkpointing,
            gradient_checkpointing_kwargs={"use_reentrant": False},
        )

    model = add_adapter(model, spec)
    model.print_trainable_parameters()

    train_ds = load_split(spec, "train")
    print(f"Training examples: {len(train_ds)}")
    eval_ds = load_split(spec, "eval") if (spec.eval_every > 0 or spec.eval_before_train) else None

    cfg = SFTConfig(
        output_dir=str(out / "trainer_state"),
        num_train_epochs=spec.epochs,
        max_steps=spec.max_steps,
        per_device_train_batch_size=spec.per_device_batch_size,
        gradient_accumulation_steps=spec.grad_accum_steps,
        learning_rate=spec.learning_rate,
        warmup_steps=short_warmup(spec),
        logging_steps=spec.logging_steps,
        save_strategy="steps" if spec.save_steps > 0 else "no",
        save_steps=spec.save_steps if spec.save_steps > 0 else 500,
        fp16=spec.precision == "fp16",
        bf16=False,
        max_length=spec.max_seq_length,
        gradient_checkpointing=spec.gradient_checkpointing,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        optim="paged_adamw_8bit" if spec.load_in_4bit else "adamw_torch",
        seed=spec.seed,
        dataloader_num_workers=0,
        **schedule_args(spec),  # LR schedule, weight decay, kept checkpoints, TensorBoard, held-out evals
    )

    state_dir = out / "trainer_state"
    resume = get_last_checkpoint(str(state_dir)) if state_dir.is_dir() else None
    if resume:
        print(f"Resuming from {resume}")
    metrics = JsonlMetrics(out / "metrics.jsonl", append=bool(resume))
    trainer = (SFTTrainer if spec.shuffle else in_order(SFTTrainer))(
        model=model,
        args=cfg,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        processing_class=tokenizer,
        callbacks=[metrics, *tensorboard_callbacks(spec)],
    )
    # TRL casts QLoRA adapters to bf16, which Turing cards can't train with
    # under fp16 AMP (the grad scaler rejects bf16). Put them back in fp32;
    # the optimizer isn't built until train(), so this is safe here.
    for param in trainer.model.parameters():
        if param.requires_grad and param.dtype != torch.float32:
            param.data = param.data.float()

    if spec.eval_before_train and not resume:
        print(f"Held-out loss before training: {trainer.evaluate().get('eval_loss')}")
    t0 = time.time()
    trainer.train(resume_from_checkpoint=resume)
    runtime = time.time() - t0

    trainer.model.save_pretrained(spec.adapter_dir)
    tokenizer.save_pretrained(spec.adapter_dir)

    losses = metrics.losses
    summary = {
        "model": spec.model,
        "examples": len(train_ds),
        "steps": trainer.state.global_step,
        "first_loss": losses[0] if losses else None,
        "last_loss": losses[-1] if losses else None,
        "eval_loss": [
            {"step": r["step"], "eval_loss": r["eval_loss"]}
            for r in map(json.loads, (out / "metrics.jsonl").read_text().splitlines())
            if "eval_loss" in r
        ],
        "runtime_min": round(runtime / 60, 1),
        "peak_gpu_mem_gb": round(gpu_mem_gb(), 2),
        "adapter_dir": spec.adapter_dir,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\n=== done ===")
    print(json.dumps(summary, indent=2))
    if losses and any(x != x for x in losses):  # NaN check
        print("WARNING: loss went NaN. Re-run with --set precision=fp32")


if __name__ == "__main__":
    main()
