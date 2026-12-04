"""Prepare a CUDA PyTorch stack for every GPU visible to the trainer."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class TorchStack:
    torch: str
    torchvision: str
    torchaudio: str
    index_url: str


CUDA_124_STACK = TorchStack(
    torch="2.6.0",
    torchvision="0.21.0",
    torchaudio="2.6.0",
    index_url="https://download.pytorch.org/whl/cu124",
)
CUDA_128_STACK = TorchStack(
    torch="2.7.0",
    torchvision="0.22.0",
    torchaudio="2.7.0",
    index_url="https://download.pytorch.org/whl/cu128",
)
CUDA_124_CAPABILITIES = {"7.0", "7.5", "8.0", "8.6", "8.7", "8.9", "9.0"}
CUDA_128_CAPABILITIES = {"7.5", "8.0", "8.6", "8.7", "8.9", "9.0", "10.0", "12.0"}
MIN_TORCH_VERSION = (2, 6, 0)


def parse_gpu_capabilities(output: str) -> tuple[str, ...]:
    capabilities = tuple(sorted({line.strip() for line in output.splitlines() if line.strip()}))
    if not capabilities or any(re.fullmatch(r"\d+\.\d+", item) is None for item in capabilities):
        raise ValueError(f"invalid or empty GPU compute capability list: {output!r}")
    return capabilities


def select_torch_stack(capabilities: tuple[str, ...]) -> TorchStack:
    visible = set(capabilities)
    if not visible:
        raise ValueError("no visible GPU compute capabilities were provided")
    if "7.0" in visible and visible <= CUDA_124_CAPABILITIES:
        return CUDA_124_STACK
    if "7.0" not in visible and visible <= CUDA_128_CAPABILITIES:
        return CUDA_128_STACK
    unsupported = sorted(visible - CUDA_124_CAPABILITIES - CUDA_128_CAPABILITIES)
    reason = f"unsupported GPU compute capabilities: {', '.join(unsupported)}" if unsupported else (
        "the visible GPUs require incompatible CUDA wheel families"
    )
    raise ValueError(
        f"no validated PyTorch wheel is configured for {', '.join(sorted(visible))}: {reason}. "
        "Use a GPU instance with a supported NVIDIA architecture."
    )


def _visible_capabilities() -> tuple[str, ...]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise SystemExit("ERROR: nvidia-smi is unavailable; this server has no usable NVIDIA GPU driver.") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or exc.stdout.strip() or "no details from nvidia-smi"
        raise SystemExit(f"ERROR: unable to query NVIDIA GPU capabilities: {detail}") from exc
    try:
        return parse_gpu_capabilities(result.stdout)
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc


def _version_tuple(version: str) -> tuple[int, int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", version)
    return tuple(map(int, match.groups())) if match else None


def _torch_probe() -> tuple[bool, str | None, str]:
    try:
        torch = importlib.import_module("torch")
    except (ImportError, OSError, RuntimeError) as exc:
        return False, None, f"PyTorch could not be imported: {exc}"
    device = "CUDA runtime"
    try:
        if not torch.cuda.is_available():
            return False, torch.__version__, "PyTorch cannot access a CUDA device"
        count = torch.cuda.device_count()
        if count == 0:
            return False, torch.__version__, "PyTorch reports no visible CUDA devices"
        for index in range(count):
            device = f"cuda:{index}"
            sample = torch.ones((16, 16), device=device, dtype=torch.float16)
            torch.mm(sample, sample)
            torch.cuda.synchronize(index)
    except (OSError, RuntimeError) as exc:
        return False, torch.__version__, f"CUDA kernel probe failed on {device}: {exc}"
    return True, torch.__version__, f"CUDA kernels work on all {count} visible GPU(s)"


def _torch_probe_fresh() -> tuple[bool, str | None, str]:
    """The same probe in a new interpreter: after a reinstall, this process still has the old torch imported."""
    code = "import json; from ancore_trainer.gpu_setup import _torch_probe; print(json.dumps(_torch_probe()))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    try:
        working, version, detail = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        err = (result.stderr.strip().splitlines() or ["no output"])[-1]
        return False, None, f"PyTorch probe crashed: {err}"
    return bool(working), version, str(detail)


def _install_stack(stack: TorchStack) -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", "uninstall", "-y", "torch", "torchvision", "torchaudio"],
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-cache-dir",
            "--index-url",
            stack.index_url,
            f"torch=={stack.torch}",
            f"torchvision=={stack.torchvision}",
            f"torchaudio=={stack.torchaudio}",
        ],
        check=True,
    )


def _remove_broken_optional_vision() -> None:
    try:
        installed = importlib.util.find_spec("torchvision") is not None
    except (ImportError, ValueError):
        installed = True
    if not installed:
        return
    result = subprocess.run(
        [sys.executable, "-c", "import torchvision"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        return
    detail = result.stderr.strip().splitlines()
    print(
        "Removing the incompatible optional torchvision package; this trainer uses text models only."
        + (f" Import error: {detail[-1]}" if detail else ""),
        flush=True,
    )
    subprocess.run(
        [sys.executable, "-m", "pip", "uninstall", "-y", "torchvision"],
        check=True,
    )


def main() -> None:
    capabilities = _visible_capabilities()
    working, version, detail = _torch_probe()
    if not working or version is None or (_version_tuple(version) or (0, 0, 0)) < MIN_TORCH_VERSION:
        print(f"PyTorch GPU check requires a compatible runtime: {detail}", flush=True)
        try:
            stack = select_torch_stack(capabilities)
        except ValueError as exc:
            raise SystemExit(f"ERROR: {exc}") from exc
        print(
            f"Installing PyTorch {stack.torch} with CUDA {stack.index_url.rsplit('cu', 1)[-1]} "
            f"for GPU capability {', '.join(capabilities)}",
            flush=True,
        )
        _install_stack(stack)
        working, version, detail = _torch_probe_fresh()
        if not working or version is None:
            raise SystemExit(f"ERROR: installed PyTorch still cannot use the visible GPU(s): {detail}")
        if (_version_tuple(version) or (0, 0, 0)) < MIN_TORCH_VERSION:
            raise SystemExit(f"ERROR: installed PyTorch {version} is older than the required 2.6.0")
    else:
        print(f"Keeping PyTorch {version}: {detail}", flush=True)
    _remove_broken_optional_vision()


if __name__ == "__main__":
    main()
