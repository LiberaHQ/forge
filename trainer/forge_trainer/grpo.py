"""GRPO with your Grader as the reward.

    python -m forge_trainer.grpo --config runs/<id>/spec.json

For each prompt the model writes `num_generations` answers; each answer is scored 0..1 by the
Grader from your forge.yaml, and the model is pushed toward the better answers in its group.
Writes the same outputs as sft.py (adapter/, metrics.jsonl with reward and KL, summary.json).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model
from transformers.trainer_utils import get_last_checkpoint
from trl import GRPOConfig, GRPOTrainer

from .models import gpu_mem_gb, load_base, load_tokenizer
from .sft import JsonlMetrics
from .spec import GRPOSpec, load_grpo_spec


def load_project(spec: GRPOSpec):
    """Import forge_sdk + the user's classes from the shipped code bundle."""
    here = Path(__file__).resolve().parents[1]  # forge_sdk is shipped next to forge_trainer
    sys.path.insert(0, str(here))
    from forge_sdk import ForgeProject

    return ForgeProject(Path(spec.project_dir) / spec.project_file)


def build_dataset(spec: GRPOSpec, env_entry):
    ds = load_dataset("json", data_files=spec.dataset, split="train").shuffle(seed=spec.seed)
    if spec.max_train_examples and spec.max_train_examples > 0:
        ds = ds.select(range(min(spec.max_train_examples, len(ds))))
    env = env_entry.make()

    def to_prompt(row):
        task = dict(row)
        msgs = [{"role": "system", "content": spec.system_prompt}] if spec.system_prompt else []
        msgs.append({"role": "user", "content": str(env.reset(task))})
        return {"prompt": msgs, "task_json": json.dumps(task)}

    return ds.map(to_prompt, remove_columns=ds.column_names)


def make_reward(grader_entry):
    from forge_sdk import Trace

    grader = grader_entry.make()

    def grader_reward(prompts, completions, task_json, **_):
        scores = []
        for prompt, completion, tj in zip(prompts, completions, task_json, strict=True):
            task = json.loads(tj)
            text = completion[-1]["content"] if isinstance(completion, list) else str(completion)
            trace = Trace(
                task_id=str(task.get("id", "")), task=task, messages=[*prompt, {"role": "assistant", "content": text}]
            )
            try:
                scores.append(max(0.0, min(1.0, float(grader.grade(trace, task).score))))
            except Exception:  # noqa: BLE001 - a grader crash is a zero, not a dead run
                scores.append(0.0)
        return scores

    return grader_reward


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()
    spec = load_grpo_spec(args.config, args.set)
    out = Path(spec.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "spec.json").write_text(spec.to_json())

    proj = load_project(spec)
    env_entry, grader_entry = proj.get("environments", spec.env), proj.get("graders", spec.grader)
    tokenizer = load_tokenizer(spec.model, padding_side="left")
    model = load_base(spec.model, spec.precision, spec.load_in_4bit)
    model.config.use_cache = True
    model = get_peft_model(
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
    train_ds = build_dataset(spec, env_entry)
    print(f"GRPO on {len(train_ds)} prompts x {spec.num_generations} answers, grader '{spec.grader}'")

    cfg = GRPOConfig(
        output_dir=str(out / "trainer_state"),
        num_train_epochs=spec.epochs,
        max_steps=spec.max_steps,
        per_device_train_batch_size=spec.per_device_batch_size,
        gradient_accumulation_steps=spec.grad_accum_steps,
        num_generations=spec.num_generations,
        max_completion_length=spec.max_completion_length,
        temperature=spec.temperature,
        beta=spec.beta,
        learning_rate=spec.learning_rate,
        logging_steps=spec.logging_steps,
        save_strategy="steps" if spec.save_steps > 0 else "no",
        save_steps=spec.save_steps if spec.save_steps > 0 else 500,
        save_total_limit=1,
        report_to="none",
        fp16=spec.precision == "fp16",
        bf16=False,
        seed=spec.seed,
        chat_template_kwargs={"enable_thinking": False},
    )
    metrics = JsonlMetrics(
        out / "metrics.jsonl",
        append=bool(get_last_checkpoint(cfg.output_dir) if Path(cfg.output_dir).is_dir() else None),
    )
    trainer = GRPOTrainer(
        model=model,
        reward_funcs=[make_reward(grader_entry)],
        args=cfg,
        train_dataset=train_ds,
        processing_class=tokenizer,
        callbacks=[metrics],
    )
    for param in trainer.model.parameters():  # fp16 AMP needs fp32 trainable weights (see sft.py)
        if param.requires_grad and param.dtype != torch.float32:
            param.data = param.data.float()

    state_dir = Path(cfg.output_dir)
    resume = get_last_checkpoint(str(state_dir)) if state_dir.is_dir() else None
    t0 = time.time()
    trainer.train(resume_from_checkpoint=resume)
    trainer.model.save_pretrained(out / "adapter")
    tokenizer.save_pretrained(out / "adapter")

    rows = [json.loads(ln) for ln in (out / "metrics.jsonl").read_text().splitlines() if ln.strip()]
    rewards = [r["reward"] for r in rows if "reward" in r]
    summary = {
        "model": spec.model,
        "method": "grpo",
        "steps": trainer.state.global_step,
        "first_reward": rewards[0] if rewards else None,
        "last_reward": rewards[-1] if rewards else None,
        "first_loss": None,
        "last_loss": None,
        "runtime_min": round((time.time() - t0) / 60, 1),
        "peak_gpu_mem_gb": round(gpu_mem_gb(), 2),
        "adapter_dir": str(out / "adapter"),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\n=== done ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
