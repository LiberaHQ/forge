"""HTTP client for the forge API with friendly errors."""

from __future__ import annotations

from typing import Any

import httpx
import typer
from rich import print as rprint

from . import config

# Tests swap this for a FastAPI TestClient factory.
_factory = None


def _client() -> httpx.Client:
    key = config.api_key()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if _factory is not None:
        return _factory(headers)
    return httpx.Client(base_url=config.api_url(), headers=headers, timeout=30)


def fail(msg: str) -> typer.Exit:
    rprint(f"[red]error:[/red] {msg}")
    return typer.Exit(1)


def call(method: str, path: str, json: Any = None, params: dict | None = None, need_key: bool = True) -> Any:
    if need_key and not config.api_key():
        raise fail("not logged in. Run [bold]forge login[/bold] first.")
    try:
        with _client() as c:
            r = c.request(method, path, json=json, params=params)
    except httpx.HTTPError as e:
        raise fail(f"can't reach the forge API at {config.api_url()} ({e.__class__.__name__}). Is it running?") from e
    if r.status_code == 401:
        raise fail("your API key was rejected. Run [bold]forge login[/bold] again.")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        if isinstance(detail, list):
            detail = "; ".join(d.get("msg", str(d)) for d in detail)
        raise fail(f"{detail} (HTTP {r.status_code})")
    return None if r.status_code == 204 else r.json()


def get(path: str, **kw: Any) -> Any:
    return call("GET", path, **kw)


def post(path: str, json: Any = None) -> Any:
    return call("POST", path, json=json)


def put(path: str, json: Any) -> Any:
    return call("PUT", path, json=json)


def delete(path: str) -> Any:
    return call("DELETE", path)
