from typer.testing import CliRunner

from forge_cli.main import app


def test_help_lists_commands():
    out = CliRunner().invoke(app, ["--help"]).output
    assert "health" in out and "whoami" in out


def test_whoami_needs_key(monkeypatch):
    monkeypatch.delenv("FORGE_API_KEY", raising=False)
    assert CliRunner().invoke(app, ["whoami"]).exit_code == 1
