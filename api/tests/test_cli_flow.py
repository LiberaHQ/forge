"""The CLI end to end against the real API app (in-process, real test database)."""

import json
import stat

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ancore_api.main import app as api_app
from ancore_cli import client as cli_client
from ancore_cli.main import app


@pytest.fixture
def ancore(monkeypatch, tmp_path):
    monkeypatch.setenv("ANCORE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("ANCORE_API_KEY", raising=False)
    monkeypatch.delenv("ANCORE_PROJECT", raising=False)
    monkeypatch.setattr(cli_client, "_factory", lambda headers: TestClient(api_app, headers=headers))
    runner = CliRunner()

    def run(*args, input=None):
        r = runner.invoke(app, list(args), input=input)
        return r

    return run


def test_full_flow(ancore, make_user, tmp_path):
    key = make_user()["Authorization"].removeprefix("Bearer ")
    r = ancore("login", input=key + "\n")
    assert r.exit_code == 0, r.output
    cfg_file = tmp_path / "cfg" / "config.json"
    assert stat.S_IMODE(cfg_file.stat().st_mode) == 0o600

    assert ancore("project", "init", "writing").exit_code == 0
    assert "writing" in ancore("project", "list").output

    r = ancore("secrets", "put", "--key", "HF_TOKEN", input="hf_abc\n")
    assert r.exit_code == 0 and "hf_abc" not in ancore("secrets", "list").output

    data = tmp_path / "wp.jsonl"
    row = {"messages": [{"role": "user", "content": "story"}, {"role": "assistant", "content": "once"}]}
    data.write_text("\n".join(json.dumps(row) for _ in range(3)))
    r = ancore("datasets", "upload", str(data), "--name", "wp")
    assert r.exit_code == 0 and "3 valid rows" in r.output and "ready with 3 rows" in r.output, r.output
    assert ancore("datasets", "upload", str(data), "--name", "wp").exit_code == 1  # needs --replace
    assert ancore("datasets", "upload", str(data), "--name", "wp", "--replace").exit_code == 0
    assert '"once"' in ancore("datasets", "preview", "wp", "-n", "1").output

    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"lora_r": 16, "output_dir": "outputs/x"}))
    r = ancore(
        "train",
        "run",
        "--model",
        "Qwen/Qwen3-0.6B",
        "--train-dataset",
        "wp",
        "--config",
        str(spec),
        "--set",
        "epochs=2",
    )
    assert r.exit_code == 0, r.output
    short = r.output.split("run ")[1].split()[0]

    r = ancore("train", "get", short)
    assert '"epochs": 2' in r.output and '"lora_r": 16' in r.output and "output_dir" not in r.output
    assert "sft run queued" in ancore("train", "logs", short).output
    assert "cancelled" in ancore("train", "stop", short).output
    r = ancore("train", "logs", short, "-f")  # ends straight away: the run is finished
    assert r.exit_code == 0 and "Run ended" in r.output


def test_train_run_needs_known_dataset(ancore, make_user):
    key = make_user()["Authorization"].removeprefix("Bearer ")
    ancore("login", "--key", key)
    ancore("project", "init", "p")
    r = ancore("train", "run", "--model", "m", "--train-dataset", "missing")
    assert r.exit_code == 1 and "not in project" in r.output


def test_bad_key_is_not_saved(ancore):
    r = ancore("login", "--key", "ancore_wrong")
    assert r.exit_code == 1
    assert "ancore login" in ancore("whoami").output
