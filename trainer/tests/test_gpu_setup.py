import pytest

from ancore_trainer import gpu_setup
from ancore_trainer.gpu_setup import (
    CUDA_124_STACK,
    CUDA_128_STACK,
    parse_gpu_capabilities,
    select_torch_stack,
)


def test_parse_gpu_capabilities_deduplicates_visible_devices():
    assert parse_gpu_capabilities("8.6\n12.0\n8.6\n") == ("12.0", "8.6")


def test_parse_gpu_capabilities_rejects_empty_or_invalid_output():
    with pytest.raises(ValueError, match="invalid or empty"):
        parse_gpu_capabilities("")
    with pytest.raises(ValueError, match="invalid or empty"):
        parse_gpu_capabilities("unknown\n")


@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        (("7.0",), CUDA_124_STACK),
        (("7.0", "8.6"), CUDA_124_STACK),
        (("7.5", "8.9", "10.0", "12.0"), CUDA_128_STACK),
    ],
)
def test_select_torch_stack_for_supported_gpu_families(capabilities, expected):
    assert select_torch_stack(capabilities) == expected


@pytest.mark.parametrize(
    "capabilities",
    [
        ("6.1",),
        ("7.0", "12.0"),
        ("13.0",),
    ],
)
def test_reject_unsupported_or_mixed_gpu_families(capabilities):
    with pytest.raises(ValueError, match="no validated PyTorch wheel"):
        select_torch_stack(capabilities)


@pytest.mark.parametrize("fail_on", [None, "cuda:1"])
def test_torch_probe_checks_every_visible_device(monkeypatch, fail_on):
    seen = []

    class FakeCuda:
        @staticmethod
        def is_available():
            return True

        @staticmethod
        def device_count():
            return 2

        @staticmethod
        def synchronize(index):
            assert index in (0, 1)

    class FakeTorch:
        __version__ = "2.7.0"
        cuda = FakeCuda()
        float16 = "float16"

        @staticmethod
        def ones(shape, *, device, dtype):
            seen.append(device)
            if device == fail_on:
                raise RuntimeError("no kernel image")
            return object()

        @staticmethod
        def mm(left, right):
            return None

    monkeypatch.setattr(gpu_setup.importlib, "import_module", lambda _: FakeTorch)

    working, version, detail = gpu_setup._torch_probe()

    assert version == "2.7.0"
    assert seen == ["cuda:0", "cuda:1"]
    assert working is (fail_on is None)
    if fail_on:
        assert "cuda:1" in detail
