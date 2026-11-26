"""The forge CLI. Phase 2.1 ships only `forge health` and `forge whoami`;
the full command set (login, projects, datasets, train) is Phase 2.5."""

from __future__ import annotations

import os

import httpx
import typer
from rich import print

app = typer.Typer(help="forge: train, eval and serve open models on rented GPUs.", no_args_is_help=True)


def api_url() -> str:
    return os.environ.get("FORGE_API_URL", "http://localhost:8800").rstrip("/")


@app.command()
def health() -> None:
    """Check that the forge API is up."""
    try:
        r = httpx.get(f"{api_url()}/health", timeout=5)
        r.raise_for_status()
    except httpx.HTTPError as e:
        print(f"[red]API not reachable at {api_url()}[/red]: {e}")
        raise typer.Exit(1) from e
    print(f"[green]ok[/green] {api_url()}")


@app.command()
def whoami() -> None:
    """Show the user and org behind FORGE_API_KEY."""
    key = os.environ.get("FORGE_API_KEY")
    if not key:
        print("[red]Set FORGE_API_KEY[/red] (forge login arrives in Phase 2.5)")
        raise typer.Exit(1)
    r = httpx.get(f"{api_url()}/v1/me", headers={"Authorization": f"Bearer {key}"}, timeout=5)
    if r.status_code != 200:
        print(f"[red]{r.status_code}[/red] {r.json().get('detail', r.text)}")
        raise typer.Exit(1)
    me = r.json()
    print(f"{me['email']} in org [bold]{me['org_name']}[/bold]")


if __name__ == "__main__":
    app()
