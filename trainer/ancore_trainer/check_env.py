"""Sanity-check the GPU machine: python -m ancore_trainer.check_env"""

from __future__ import annotations

import importlib
import shutil


def main() -> None:
    import torch

    print(f"torch {torch.__version__} | CUDA build {torch.version.cuda}")
    if not torch.cuda.is_available():
        raise SystemExit("FAIL: torch can't see a CUDA GPU")
    device_count = torch.cuda.device_count()
    if device_count == 0:
        raise SystemExit("FAIL: torch reports no visible CUDA devices")
    for index in range(device_count):
        p = torch.cuda.get_device_properties(index)
        print(f"GPU {index}: {p.name} | {p.total_memory / 1e9:.1f} GB | compute {p.major}.{p.minor}")
    print(f"bf16 supported: {torch.cuda.is_bf16_supported()} (GTX 16xx may say True via slow emulation; we use fp16)")

    for mod in ["transformers", "trl", "peft", "datasets", "accelerate", "bitsandbytes", "fastapi", "uvicorn"]:
        m = importlib.import_module(mod)
        print(f"  {mod:<13} {getattr(m, '__version__', '?')}")

    import bitsandbytes as bnb

    for index in range(device_count):
        device = f"cuda:{index}"
        a = torch.randn(512, 512, device=device, dtype=torch.float16)
        assert torch.isfinite(a @ a).all(), f"fp16 matmul failed on GPU {index}"
        layer = bnb.nn.Linear4bit(256, 256, compute_dtype=torch.float16, quant_type="nf4").to(device)
        y = layer(torch.randn(4, 256, device=device, dtype=torch.float16))
        assert torch.isfinite(y).all(), f"4-bit layer failed on GPU {index}"
    print(f"fp16 matmul and bitsandbytes 4-bit OK on all {device_count} GPU(s)")

    total, used, free = shutil.disk_usage(".")
    print(f"disk free here: {free / 1e9:.1f} GB")
    if free < 6e9:
        print("WARNING: under 6 GB free. Qwen3-1.7B needs ~3.5 GB of cache; prefer 0.6B.")
    print("ALL GOOD")


if __name__ == "__main__":
    main()
