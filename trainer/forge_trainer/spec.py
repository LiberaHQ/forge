"""Run spec: one JSON file describes a training run.

The platform (Phase 2) will store this same JSON on the Run row and hand it to
the GPU job, so keep every field a plain JSON value.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


@dataclass
class SFTSpec:
    # Model
    model: str = "Qwen/Qwen3-0.6B"
    load_in_4bit: bool = True  # QLoRA: base weights in 4-bit NF4
    precision: str = "fp16"  # "fp16" or "fp32". Turing GPUs have no bf16.

    # Data: a Hugging Face dataset name, or a local .jsonl path.
    # Rows are {"messages": [...]} or {"prompt": ..., "completion": ...}.
    dataset: str = "HuggingFaceH4/no_robots"
    train_split: str = "train"
    eval_split: str = "test"  # ignored for local .jsonl (a held-out slice is used)
    max_train_examples: int = 2000
    max_eval_examples: int = 30

    # LoRA
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    target_modules: list = field(
        default_factory=lambda: [
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ]
    )

    # Optimisation
    learning_rate: float = 2e-4
    epochs: float = 1.0
    max_steps: int = -1  # >0 overrides epochs (handy for a smoke test)
    per_device_batch_size: int = 2
    grad_accum_steps: int = 8
    max_seq_length: int = 768
    warmup_steps: int = 10
    gradient_checkpointing: bool = True  # saves memory, costs ~30% speed
    logging_steps: int = 10
    save_steps: int = 25  # checkpoint often so a stopped GPU can resume (0 = only at the end)
    seed: int = 42

    # Warm start: a LoRA adapter to keep training, a local folder or "hf:<repo>[@revision]".
    init_adapter: str = ""
    # Learning-rate schedule: cosine, linear, constant, inverse_sqrt. min_lr_ratio > 0 keeps cosine above
    # learning_rate * min_lr_ratio. weight_decay for AdamW.
    lr_scheduler: str = "cosine"
    min_lr_ratio: float = 0.0
    weight_decay: float = 0.0
    # Held-out loss every eval_every steps (0 = off), and once before training starts.
    eval_every: int = 0
    eval_before_train: bool = False
    shuffle: bool = True  # False = keep the dataset order (a curriculum)
    keep_checkpoints: int = 1  # step checkpoints kept on the GPU (the worker can eval each one)
    tensorboard: bool = False  # also write TensorBoard event files (outputs/.../tb)
    secrets_file: str = ""  # JSON {NAME: value} the worker writes (e.g. HF_TOKEN); read once, then deleted

    output_dir: str = "outputs/sft-qwen3-0.6b"

    @property
    def adapter_dir(self) -> str:
        return str(Path(self.output_dir) / "adapter")

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def load_spec(path: str | None, overrides: list[str] | None = None) -> SFTSpec:
    """Load a spec from JSON, then apply key=value overrides from the CLI."""
    data: dict = {}
    if path:
        data = json.loads(Path(path).read_text())
    known = {f.name: f for f in fields(SFTSpec)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"Unknown spec keys: {sorted(unknown)}")
    for item in overrides or []:
        key, _, raw = item.partition("=")
        if key not in known:
            raise ValueError(f"Unknown override key: {key}")
        try:
            data[key] = json.loads(raw)
        except json.JSONDecodeError:
            data[key] = raw  # bare strings like model=Qwen/Qwen3-1.7B
    spec = SFTSpec(**data)
    if spec.precision not in ("fp16", "fp32"):
        raise ValueError("precision must be 'fp16' or 'fp32'")
    if spec.lr_scheduler not in LR_SCHEDULES:
        raise ValueError(f"lr_scheduler must be one of {', '.join(LR_SCHEDULES)}")
    return spec


LR_SCHEDULES = ("cosine", "linear", "constant", "inverse_sqrt")


@dataclass
class GRPOSpec(SFTSpec):
    """GRPO: the model writes several answers per prompt and learns from your Grader's scores.
    Rollouts are single turn: Environment.reset(task) gives the user message, the model answers once."""

    output_dir: str = "outputs/grpo-qwen3-0.6b"
    load_in_4bit: bool = False  # generation dominates GRPO time; 4-bit makes it slower
    project_dir: str = ""  # folder holding forge.yaml and your classes (the worker fills this in)
    project_file: str = "forge.yaml"
    env: str = ""
    grader: str = ""
    harness: str = ""  # instead of env + grader: a harness from forge.yaml
    system_prompt: str = ""
    num_generations: int = 4  # answers per prompt; rewards are compared within each group
    max_completion_length: int = 256
    temperature: float = 1.0
    beta: float = 0.0  # KL penalty; 0 = no reference model (saves memory)
    max_prompt_length: int = 512
    learning_rate: float = 5e-6
    per_device_batch_size: int = 4
    grad_accum_steps: int = 1
    logging_steps: int = 1
    save_steps: int = 25
    # Loss variant: "grpo", "dr_grpo" (no length/std bias), "bnpo", "dapo". gspo=True scores whole sequences
    # (GSPO: sequence-level importance ratios).
    loss_type: str = "grpo"
    gspo: bool = False
    clip_low: float = 0.2  # importance-ratio clip bounds (1 - clip_low, 1 + clip_high)
    clip_high: float = 0.2
    scale_rewards: bool = True  # divide advantages by the group's reward std (Dr. GRPO turns this off)
    filter_truncated: bool = False  # answers cut off by max_completion_length don't count in the loss
    # Drop prompts that are too easy or too hard before training: each is tried probe_samples times and kept
    # only if its pass rate (score >= pass_threshold) is within [min_passrate, max_passrate].
    probe_samples: int = 0
    min_passrate: float = 0.0
    max_passrate: float = 1.0
    pass_threshold: float = 1.0


def load_grpo_spec(path: str | None, overrides: list[str] | None = None) -> GRPOSpec:
    data: dict = json.loads(Path(path).read_text()) if path else {}
    known = {f.name: f for f in fields(GRPOSpec)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"Unknown spec keys: {sorted(unknown)}")
    for item in overrides or []:
        key, _, raw = item.partition("=")
        if key not in known:
            raise ValueError(f"Unknown override key: {key}")
        try:
            data[key] = json.loads(raw)
        except json.JSONDecodeError:
            data[key] = raw
    spec = GRPOSpec(**data)
    if spec.loss_type not in ("grpo", "dr_grpo", "bnpo", "dapo"):
        raise ValueError("loss_type must be grpo, dr_grpo, bnpo or dapo")
    return spec
