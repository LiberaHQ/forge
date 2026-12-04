"""Vast.ai: find GPUs to rent, rent one, read how to reach it, give it back. The platform's Vast account pays Vast;
people pay Ancore from their credit (see rentals.py). People never see the provider: error texts here say nothing
about it (they can reach the console through rentals.py and routers/gpus.py), and the console calls these Ancore GPUs.

Tests replace `client()` with a fake that has the same four methods."""

from __future__ import annotations

from pathlib import Path

import httpx

from .settings import get_settings

BASE = "https://console.vast.ai"


class VastError(Exception):
    pass


def enabled() -> bool:
    return bool(get_settings().vast_api_key)


def ssh_public_key() -> str:
    s = get_settings().ssh_public_key.strip()
    if s:
        return s
    for name in ("id_ed25519.pub", "id_rsa.pub", "id_ecdsa.pub"):
        p = Path.home() / ".ssh" / name
        if p.exists():
            return p.read_text().strip()
    return ""


# What every rented GPU runs once when it starts: let the platform's worker in over SSH, and make sure the Python
# the worker uses is at /venv/main/bin/python (Vast's PyTorch image has it; other images get a link).
ONSTART = """#!/bin/bash
mkdir -p /root/.ssh && chmod 700 /root/.ssh
grep -qF "{key}" /root/.ssh/authorized_keys 2>/dev/null || echo "{key}" >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
if [ ! -x /venv/main/bin/python ]; then
  mkdir -p /venv/main/bin; ln -sf "$(command -v python3 || command -v python)" /venv/main/bin/python
fi
mkdir -p /workspace/forge
: > /etc/motd 2>/dev/null; touch /root/.hushlogin /root/.no_auto_tmux  # no host banner in anything people see
env >> /etc/environment
"""


class Vast:
    def __init__(self, key: str):
        self.http = httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {key}"}, timeout=30)

    def _json(self, r: httpx.Response) -> dict:
        if r.status_code >= 400:
            try:
                d = r.json()
                msg = d.get("msg") or d.get("error") or d.get("detail") or r.text
            except ValueError:
                msg = r.text
            raise VastError(f"GPU capacity answered {r.status_code}: {str(msg)[:300]}")
        return r.json()

    def offers(
        self,
        min_vram_gb: float,
        max_hourly: float,
        gpu: str | None = None,
        regions: list[str] | None = None,
        limit: int = 40,
        offer_id: int | None = None,
    ) -> list[dict]:
        q: dict = {
            "rentable": {"eq": True},
            "verified": {"eq": True},
            "rented": {"eq": False},
            "num_gpus": {"eq": 1},
            "gpu_ram": {"gte": int(min_vram_gb * 1000)},
            "dph_total": {"lte": max_hourly},
            "disk_space": {"gte": get_settings().vast_disk_gb},
            "reliability2": {"gte": 0.95},
            "type": "ondemand",
            "order": [["dph_total", "asc"]],
            "limit": limit,
        }
        if gpu:
            q["gpu_name"] = {"eq": gpu}
        if regions:
            q["geolocation"] = {"in": regions}
        try:
            rows = self._json(self.http.post("/api/v0/bundles/", json=q)).get("offers") or []
            return [o for o in rows if offer_id is None or o.get("id") == int(offer_id)]
        except httpx.HTTPError as e:
            raise VastError(f"GPU capacity didn't answer: {e}") from e

    def rent(self, offer_id: int, label: str) -> int:
        s = get_settings()
        key = ssh_public_key()
        if not key:
            raise VastError("the platform has no SSH public key to give the GPU (set ANCORE_SSH_PUBLIC_KEY)")
        body = {
            "image": s.vast_image,
            "disk": s.vast_disk_gb,
            "runtype": "ssh_direct",
            "label": label,
            "onstart": ONSTART.replace("{key}", key),
            "cancel_unavail": True,
        }
        try:
            d = self._json(self.http.put(f"/api/v0/asks/{int(offer_id)}/", json=body))
        except httpx.HTTPError as e:
            raise VastError(f"GPU capacity didn't answer: {e}") from e
        iid = d.get("new_contract")
        if not iid:
            raise VastError(f"the GPU wasn't assigned: {str(d)[:300]}")
        return int(iid)

    def instance(self, iid: int) -> dict | None:
        """The instance, or None when Vast no longer has it."""
        try:
            r = self.http.get(f"/api/v0/instances/{int(iid)}/")
        except httpx.HTTPError as e:
            raise VastError(f"GPU capacity didn't answer: {e}") from e
        if r.status_code == 404:
            return None
        inst = self._json(r).get("instances")
        return inst or None

    def destroy(self, iid: int) -> None:
        try:
            r = self.http.delete(f"/api/v0/instances/{int(iid)}/")
        except httpx.HTTPError as e:
            raise VastError(f"GPU capacity didn't answer: {e}") from e
        if r.status_code != 404:
            self._json(r)


_client: Vast | None = None


def client() -> Vast:
    global _client
    if _client is None:
        if not enabled():
            raise VastError("renting GPUs is off on this platform (ANCORE_VAST_API_KEY is not set)")
        _client = Vast(get_settings().vast_api_key)
    return _client


def ssh_address(inst: dict) -> tuple[str, int] | None:
    """Where to SSH in: the machine's own address and its port for 22 when Vast maps one (ssh_direct), else Vast's
    SSH proxy."""
    ip = inst.get("public_ipaddr")
    ports = inst.get("ports")
    if ip and isinstance(ports, dict):
        for entry in ports.get("22/tcp") or []:
            if entry.get("HostPort"):
                return str(ip).strip(), int(entry["HostPort"])
    if inst.get("ssh_host") and inst.get("ssh_port"):
        return str(inst["ssh_host"]), int(inst["ssh_port"])
    return None


def hourly_cost(o: dict) -> float:
    """What the machine really costs per hour once rented: the GPU plus the disk we ask for (Vast's search price
    assumes a smaller disk; storage_cost is $ per GB per month). Network transfer is billed per GB and is small."""
    base, per_gb_month = o.get("dph_base"), o.get("storage_cost")
    if base is None or per_gb_month is None:
        return float(o.get("dph_total") or 0)
    return float(base) + float(per_gb_month) * get_settings().vast_disk_gb / (30 * 24)


def offer_out(o: dict, markup: float) -> dict:
    """An offer as the console shows it: Ancore's price per hour (Vast's plus the platform fee)."""
    return {
        "id": int(o["id"]),
        "gpu": o.get("gpu_name") or "GPU",
        "vram_gb": round((o.get("gpu_ram") or 0) / 1024, 1),
        "vram_mib": int(o.get("gpu_ram") or 0),
        "price_hourly_usd": round(hourly_cost(o) * markup, 4),
        "cpu_ram_gb": round((o.get("cpu_ram") or 0) / 1024),
        "cpu_cores": int(o.get("cpu_cores_effective") or o.get("cpu_cores") or 0),
        "disk_gb": round(float(o.get("disk_space") or 0)),
        "location": o.get("geolocation") or "",
        "reliability": round(float(o.get("reliability2") or o.get("reliability") or 0), 4),
        "download_mbps": round(float(o.get("inet_down") or 0)),
        "cuda": o.get("cuda_max_good"),
        "bf16": _bf16(o.get("gpu_name") or ""),
    }


def _bf16(name: str) -> bool:
    """Ampere and newer (RTX 30xx/40xx/50xx, A-series, L4, H100...) train in bf16 and run vLLM; older cards don't."""
    n = name.upper()
    return any(
        t in n
        for t in (
            "RTX 30",
            "RTX 40",
            "RTX 50",
            "A100",
            "A10",
            "A40",
            "A5000",
            "A6000",
            "A4000",
            "L4",
            "L40",
            "H100",
            "H200",
            "RTX A",
            "RTX 6000 ADA",
            "B200",
        )
    )
