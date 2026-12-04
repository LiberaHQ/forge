"""Pieces SFT and GRPO share: warm start, secrets, LR schedule, curriculum order, TensorBoard."""

from __future__ import annotations

import json
import os
from pathlib import Path

from peft import LoraConfig, PeftModel, get_peft_model
from torch.utils.data import SequentialSampler


def load_secrets(spec) -> None:
    """The worker may write a small JSON of secrets the run asked for (e.g. HF_TOKEN); read and delete it."""
    if not spec.secrets_file:
        return
    p = Path(spec.secrets_file)
    if p.exists():
        os.environ.update({k: str(v) for k, v in json.loads(p.read_text()).items()})
        p.unlink()


def add_adapter(model, spec):
    """A fresh LoRA adapter, or keep training one (warm start from a checkpoint or Hugging Face)."""
    if spec.init_adapter:
        src, rev = spec.init_adapter, None
        if src.startswith("hf:"):
            src, _, rev = src[3:].partition("@")
        print(f"Warm start from adapter {spec.init_adapter}")
        return PeftModel.from_pretrained(
            model, src, revision=rev or None, is_trainable=True, token=os.environ.get("HF_TOKEN")
        )
    return get_peft_model(
        model,
        LoraConfig(
            r=spec.lora_r,
            lora_alpha=spec.lora_alpha,
            lora_dropout=spec.lora_dropout,
            target_modules=spec.target_modules,
            bias="none",
            task_type="CAUSAL_LM",
        ),
    )


def schedule_args(spec) -> dict:
    """TrainingArguments for the learning-rate schedule, weight decay, checkpoints and logging."""
    name = {"constant": "constant_with_warmup", "inverse_sqrt": "inverse_sqrt"}.get(
        spec.lr_scheduler, spec.lr_scheduler
    )
    kw: dict = {"lr_scheduler_type": name, "weight_decay": spec.weight_decay}
    if spec.lr_scheduler == "cosine" and spec.min_lr_ratio > 0:
        kw.update(lr_scheduler_type="cosine_with_min_lr", lr_scheduler_kwargs={"min_lr_rate": spec.min_lr_ratio})
    kw["save_total_limit"] = max(1, spec.keep_checkpoints)
    kw["report_to"] = "none"  # TensorBoard is added as a callback (tensorboard_callbacks), with our own folder
    if getattr(spec, "eval_every", 0) > 0:
        kw.update(eval_strategy="steps", eval_steps=spec.eval_every)
    return kw


def in_order(trainer_cls):
    """Same trainer, but examples are used in dataset order (curriculum) instead of shuffled."""

    class Ordered(trainer_cls):
        def _get_train_sampler(self, *args, **kwargs):
            return SequentialSampler(self.train_dataset)

    return Ordered


def tensorboard_callbacks(spec) -> list:
    """A TensorBoard writer into <output_dir>/tb when spec.tensorboard is on."""
    if not getattr(spec, "tensorboard", False):
        return []
    from torch.utils.tensorboard import SummaryWriter
    from transformers.integrations import TensorBoardCallback

    return [TensorBoardCallback(tb_writer=SummaryWriter(log_dir=str(Path(spec.output_dir) / "tb")))]


def short_warmup(spec) -> int:
    """Warmup never takes more than a tenth of a run that has a fixed number of steps."""
    if spec.max_steps and spec.max_steps > 0:
        return min(spec.warmup_steps, spec.max_steps // 10)
    return spec.warmup_steps
