"""GRPO with your Grader as the reward.

    python -m ancore_trainer.grpo --config runs/<id>/spec.json

For each prompt the model writes `num_generations` answers; each answer is scored 0..1 by the
Grader from your ancore.yaml, and the model is pushed toward the better answers in its group.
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
from transformers.trainer_utils import get_last_checkpoint
from trl import GRPOConfig, GRPOTrainer

from .models import gpu_mem_gb, load_base, load_tokenizer
from .sft import JsonlMetrics
from .spec import GRPOSpec, load_grpo_spec
from .train_common import add_adapter, in_order, load_secrets, schedule_args, short_warmup, tensorboard_callbacks


def load_project(spec: GRPOSpec):
    """Import ancore_sdk + the user's classes from the shipped code bundle."""
    here = Path(__file__).resolve().parents[1]  # ancore_sdk is shipped next to ancore_trainer
    sys.path.insert(0, str(here))
    from ancore_sdk import AncoreProject

    return AncoreProject(Path(spec.project_dir) / spec.project_file)


def build_dataset(spec: GRPOSpec, env_entry):
    ds = load_dataset("json", data_files=spec.dataset, split="train")
    if spec.shuffle:
        ds = ds.shuffle(seed=spec.seed)
    if spec.max_train_examples and spec.max_train_examples > 0:
        ds = ds.select(range(min(spec.max_train_examples, len(ds))))
    env = env_entry.make()
    if len(ds):  # try the first row now, so a dataset that doesn't fit the environment fails with a clear reason
        first = dict(ds[0])
        try:
            env.reset(first)
        except (KeyError, TypeError, ValueError) as e:
            fields = ", ".join(sorted(first)) or "none"
            raise SystemExit(
                f"the environment can't read this dataset's rows ({e.__class__.__name__}: {e}). "
                f"Rows have the fields: {fields}. GRPO needs a dataset of tasks this environment understands, "
                f"like the ones you evaluate it on."
            ) from e

    def to_prompt(row):
        task = dict(row)
        msgs = [{"role": "system", "content": spec.system_prompt}] if spec.system_prompt else []
        msgs.append({"role": "user", "content": str(env.reset(task))})
        return {"prompt": msgs, "task_json": json.dumps(task)}

    return ds.map(to_prompt, remove_columns=ds.column_names)


def drop_long_prompts(ds, tokenizer, max_len: int):
    """Prompts longer than max_prompt_length tokens are left out (rather than cut mid-question)."""
    if not max_len:
        return ds

    def fits(row):
        text = tokenizer.apply_chat_template(
            row["prompt"], add_generation_prompt=True, tokenize=False, enable_thinking=False
        )
        return len(tokenizer(text, add_special_tokens=False)["input_ids"]) <= max_len

    kept = ds.filter(fits)
    if len(kept) < len(ds):
        print(f"left out {len(ds) - len(kept)} prompts longer than {max_len} tokens", flush=True)
    return kept


def make_reward(grader_entry, group_size: int):
    """Your grader as the reward. If it has grade_group (e.g. a length penalty), each prompt's answers are
    scored together; GRPO hands them over in consecutive groups of num_generations."""
    from ancore_sdk import Trace
    from ancore_sdk.groups import grade_all

    grader = grader_entry.make()

    def grader_reward(prompts, completions, task_json, **_):
        traces, tasks = [], []
        for prompt, completion, tj in zip(prompts, completions, task_json, strict=True):
            task = json.loads(tj)
            text = completion[-1]["content"] if isinstance(completion, list) else str(completion)
            traces.append(
                Trace(
                    task_id=str(task.get("id", "")),
                    task=task,
                    messages=[*prompt, {"role": "assistant", "content": text}],
                )
            )
            tasks.append(task)
        return [max(0.0, min(1.0, g.score)) for g in grade_all(grader, traces, tasks, group_size)]

    return grader_reward


def with_entropy_bonus(trainer_cls, coef: float):
    """GRPO plus an entropy bonus: loss -= coef * mean entropy of the answer tokens, so the policy keeps
    exploring instead of collapsing onto one answer. TRL computes per-token entropies in its forward pass; we
    keep the last ones and add the term to its loss."""

    class EntropyBonus(trainer_cls):
        def _get_per_token_logps_and_entropies(self, *args, **kwargs):
            out = super()._get_per_token_logps_and_entropies(*args, **kwargs)
            if kwargs.get("compute_entropy"):
                self._last_entropies = out[1]
            return out

        def _compute_loss(self, model, inputs):
            self._last_entropies = None
            loss = super()._compute_loss(model, inputs)
            ent = self._last_entropies
            if ent is not None and ent.requires_grad:
                mask = inputs["completion_mask"].to(ent.dtype)
                mean_ent = (ent * mask).sum() / mask.sum().clamp(min=1)
                loss = loss - coef * mean_ent
                self._metrics["train"].setdefault("entropy_bonus", []).append(float(coef * mean_ent))
            elif not getattr(self, "_warned_entropy", False):
                print("entropy_bonus: TRL gave no differentiable entropies; the bonus is off", flush=True)
                self._warned_entropy = True
            return loss

    return EntropyBonus


def probe_filter(spec: GRPOSpec, ds, model, tokenizer, grader_entry):
    """Keep only prompts whose pass rate over probe_samples tries is within [min_passrate, max_passrate]:
    prompts the model always or never solves teach GRPO nothing."""
    from ancore_sdk import Trace

    grader = grader_entry.make()
    keep = []
    model.eval()
    for i, row in enumerate(ds):
        text = tokenizer.apply_chat_template(
            row["prompt"], add_generation_prompt=True, tokenize=False, enable_thinking=False
        )
        enc = tokenizer(text, return_tensors="pt", add_special_tokens=False)["input_ids"].to(model.device)
        with torch.no_grad():
            outs = model.generate(
                enc,
                do_sample=True,
                temperature=spec.temperature,
                max_new_tokens=spec.max_completion_length,
                num_return_sequences=spec.probe_samples,
                pad_token_id=tokenizer.pad_token_id,
            )
        task = json.loads(row["task_json"])
        passed = 0
        for o in outs:
            text = tokenizer.decode(o[enc.shape[1] :], skip_special_tokens=True)
            tr = Trace(
                task_id=str(task.get("id", i)),
                task=task,
                messages=[*row["prompt"], {"role": "assistant", "content": text}],
            )
            try:
                passed += float(grader.grade(tr, task).score) >= spec.pass_threshold
            except Exception:  # noqa: BLE001
                pass
        rate = passed / spec.probe_samples
        if spec.min_passrate <= rate <= spec.max_passrate:
            keep.append(i)
    model.train()
    print(
        f"probe filter kept {len(keep)} of {len(ds)} prompts "
        f"(pass rate within {spec.min_passrate}..{spec.max_passrate})"
    )
    if not keep:
        raise SystemExit("probe filter removed every prompt; widen min_passrate/max_passrate")
    return ds.select(keep)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()
    spec = load_grpo_spec(args.config, args.set)
    load_secrets(spec)
    out = Path(spec.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "spec.json").write_text(spec.to_json())

    proj = load_project(spec)
    if spec.harness:
        h = proj.harness(spec.harness)
        spec.env, spec.grader = h["env"], h["grader"]
    env_entry, grader_entry = proj.get("environments", spec.env), proj.get("graders", spec.grader)
    tokenizer = load_tokenizer(spec.model, padding_side="left")
    model = load_base(spec.model, spec.precision, spec.load_in_4bit)
    model.config.use_cache = True
    model = add_adapter(model, spec)
    train_ds = drop_long_prompts(build_dataset(spec, env_entry), tokenizer, spec.max_prompt_length)
    if spec.probe_samples > 0:
        train_ds = probe_filter(spec, train_ds, model, tokenizer, grader_entry)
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
        fp16=spec.precision == "fp16",
        bf16=False,
        seed=spec.seed,
        chat_template_kwargs={"enable_thinking": False},
        loss_type=spec.loss_type,
        importance_sampling_level="sequence" if spec.gspo else "token",
        epsilon=spec.clip_low,
        epsilon_high=spec.clip_high,
        scale_rewards="group" if spec.scale_rewards else "none",
        mask_truncated_completions=spec.filter_truncated,
        top_entropy_quantile=spec.top_entropy_quantile,
        **({"generation_batch_size": spec.generation_batch_size} if spec.generation_batch_size else {}),
        **({"steps_per_generation": spec.steps_per_generation} if spec.steps_per_generation else {}),
        warmup_steps=short_warmup(spec),
        **{k: v for k, v in schedule_args(spec).items() if not k.startswith("eval")},
    )
    metrics = JsonlMetrics(
        out / "metrics.jsonl",
        append=bool(get_last_checkpoint(cfg.output_dir) if Path(cfg.output_dir).is_dir() else None),
    )
    trainer_cls = GRPOTrainer if spec.shuffle else in_order(GRPOTrainer)
    if spec.entropy_bonus:
        trainer_cls = with_entropy_bonus(trainer_cls, spec.entropy_bonus)
    trainer = trainer_cls(
        model=model,
        reward_funcs=[make_reward(grader_entry, spec.num_generations)],
        args=cfg,
        train_dataset=train_ds,
        processing_class=tokenizer,
        callbacks=[metrics, *tensorboard_callbacks(spec)],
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
