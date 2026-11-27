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
    return spec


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
    return GRPOSpec(**data)
