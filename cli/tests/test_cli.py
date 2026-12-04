from typer.testing import CliRunner

from ancore_cli.main import app


def test_help_lists_command_groups():
    out = CliRunner().invoke(app, ["--help"]).output
    for cmd in ("login", "project", "secrets", "datasets", "train"):
        assert cmd in out


def test_commands_need_login(monkeypatch, tmp_path):
    monkeypatch.delenv("ANCORE_API_KEY", raising=False)
    monkeypatch.setenv("ANCORE_CONFIG_DIR", str(tmp_path))
    r = CliRunner().invoke(app, ["project", "list"])
    assert r.exit_code == 1 and "ancore login" in r.output
