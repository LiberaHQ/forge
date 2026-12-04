"""RunPod: the second place rented GPUs come from (vast.py is the first). The platform's RunPod account pays RunPod;
people pay Ancore from their credit, exactly as for the other source. People never see which source a GPU came
from: error texts say nothing about it, and offers look the same as the other source's.

RunPod sells GPU kinds, not single machines: an offer here is one GPU kind in one cloud tier, and renting it asks
RunPod to place a pod (a container with that GPU) anywhere it has one free. To keep rentals.py one flow, this client
answers in the same shapes as vast.py: offers as vast.offer_out() dicts, instance() as a dict with actual_status,
dph_total and an SSH address that vast.ssh_address() reads.

Tests replace `client()` with a fake that has the same four methods."""

from __future__ import annotations

import httpx

from .settings import get_settings
from .vast import VastError, _bf16, ssh_public_key

BASE = "https://api.runpod.io/v2"
PREFIX = "rp:"  # offer ids from this source: rp:<cloud>:<gpu type id> (the other source's ids are numbers)
DISK_GB_MONTH = 0.10  # container disk while running, $ per GB per month (not charged once the pod is gone)


class RunPodError(VastError):
    """Same handling as the other source's errors (rentals.py catches VastError for both)."""


def enabled() -> bool:
    return bool(get_settings().runpod_api_key)


def is_offer(offer_id: object) -> bool:
    return isinstance(offer_id, str) and offer_id.startswith(PREFIX)


def _clouds() -> list[str]:
    # Rentals need direct SSH for rsync and tunnels; Community Cloud may provide only proxy SSH.
    return ["SECURE"]


def disk_hourly() -> float:
    return DISK_GB_MONTH * get_settings().vast_disk_gb / (30 * 24)


class RunPod:
    def __init__(self, key: str):
        self.http = httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {key}"}, timeout=30)

    def _json(self, r: httpx.Response) -> dict:
        if r.status_code >= 400:
            try:
                d = r.json()
                msg = d.get("error") or d.get("message") or d.get("detail") or d.get("errors") or r.text
            except ValueError:
                msg = r.text
            raise RunPodError(f"GPU capacity answered {r.status_code}: {str(msg)[:300]}")
        return r.json() if r.content else {}

    def offers(self, min_vram_gb: float, max_hourly: float) -> list[dict]:
        """One row per GPU kind and cloud tier that has stock now, cheapest first, priced like the other source's
        offers (dph_total = the GPU plus our container disk, per hour)."""
        rows: list[dict] = []
        for cloud in _clouds():
            try:
                r = self.http.get(
                    "/catalog/gpus", params={"include": "AVAILABILITY", "product": "POD", "cloud": cloud, "count": 1}
                )
            except httpx.HTTPError as e:
                raise RunPodError(f"GPU capacity didn't answer: {e}") from e
            for g in self._json(r).get("gpus") or []:
                price = (g.get("price") or {}).get(cloud.lower())
                if not price or not g.get(cloud.lower()) or (g.get("availability") or "NONE") == "NONE":
                    continue
                if float(g.get("memory") or 0) < min_vram_gb:
                    continue
                total = float(price) + disk_hourly()
                if total > max_hourly:
                    continue
                dcs = [d for d in g.get("dataCenters") or [] if (d.get("availability") or "NONE") != "NONE"]
                rows.append(
                    {
                        "id": f"{PREFIX}{cloud}:{g['id']}",
                        "type_id": g["id"],
                        "cloud": cloud,
                        "gpu_name": g.get("name") or g["id"],
                        "gpu_ram": int(float(g.get("memory") or 0) * 1024),
                        "dph_total": total,
                        "cpu_cores": g.get("minVcpuCount"),
                        "cpu_ram": int(float(g.get("minRam") or 0) * 1024),
                        "geolocation": dcs[0].get("name") or dcs[0].get("id") if dcs else "",
                        "availability": g.get("availability"),
                    }
                )
        rows.sort(key=lambda o: o["dph_total"])
        return rows

    def rent(self, offer_id: str, label: str) -> str:
        """Place a pod of that GPU kind; returns its id. No capacity answers 400 (or 409 at the account's limit)."""
        try:
            _, cloud, type_id = offer_id.split(":", 2)
        except ValueError as e:
            raise RunPodError(f"not an offer of this source: {offer_id}") from e
        s = get_settings()
        key = ssh_public_key()
        if not key:
            raise RunPodError("the platform has no SSH public key to give the GPU (set ANCORE_SSH_PUBLIC_KEY)")
        body = {
            "name": label[:60],
            "cloud": cloud,
            "gpu": {"id": type_id, "count": 1},
            "image": s.runpod_image,
            "disk": s.vast_disk_gb,
            "ports": ["22/tcp"],
            "startSsh": True,
            # Runpod's images use PUBLIC_KEY when startSsh configures sshd.
            "env": {"PUBLIC_KEY": key},
        }
        try:
            d = self._json(self.http.post("/pods", json=body))
        except httpx.HTTPError as e:
            raise RunPodError(f"GPU capacity didn't answer: {e}") from e
        pid = d.get("id")
        if not pid:  # 202 = queued for capacity: not something to wait on here
            raise RunPodError(f"the GPU wasn't assigned: {str(d)[:300]}")
        return str(pid)

    def instance(self, pod_id: str) -> dict | None:
        """The pod in the other source's shape, or None when it's gone."""
        try:
            r = self.http.get(f"/pods/{pod_id}")
        except httpx.HTTPError as e:
            raise RunPodError(f"GPU capacity didn't answer: {e}") from e
        if r.status_code == 404:
            return None
        p = self._json(r)
        st = (p.get("status") or "").upper()
        if st in ("EXITED", "ERROR", "TERMINATED", ""):
            return None
        out: dict = {
            "actual_status": {"RUNNING": "running", "STARTING": "loading", "PROVISIONING": "created"}.get(
                st, st.lower()
            ),
            "dph_total": float(p["cost"]) + disk_hourly() if p.get("cost") is not None else None,
        }
        ssh = p.get("ssh") or {}
        direct = ssh.get("direct") if st == "RUNNING" else None
        host = direct.get("host") if direct else None
        port = direct.get("port") if direct else None
        if not host or not port:
            for mapping in (p.get("runtime") or {}).get("ports") or []:
                if (
                    str(mapping.get("private")) == "22"
                    and (mapping.get("type") or "tcp") == "tcp"
                    and mapping.get("ip")
                    and mapping.get("public")
                ):
                    host, port = mapping["ip"], mapping["public"]
                    break
        if host and port:
            out["public_ipaddr"] = host
            out["ports"] = {"22/tcp": [{"HostPort": str(port)}]}
        elif st == "RUNNING":
            proxy = ssh.get("proxy") or {}
            out["ssh_proxy_available"] = bool(proxy.get("host") and proxy.get("username"))
        return out

    def destroy(self, pod_id: str) -> None:
        try:
            r = self.http.delete(f"/pods/{pod_id}")
        except httpx.HTTPError as e:
            raise RunPodError(f"GPU capacity didn't answer: {e}") from e
        if r.status_code != 404:
            self._json(r)


_client: RunPod | None = None


def client() -> RunPod:
    global _client
    if _client is None:
        if not enabled():
            raise RunPodError("this GPU source is off on this platform (ANCORE_RUNPOD_API_KEY is not set)")
        _client = RunPod(get_settings().runpod_api_key)
    return _client


def offer_out(o: dict, markup: float) -> dict:
    """An offer as the console shows it, the same fields as the other source's."""
    return {
        "id": o["id"],
        "gpu": o.get("gpu_name") or "GPU",
        "vram_gb": round((o.get("gpu_ram") or 0) / 1024, 1),
        "vram_mib": int(o.get("gpu_ram") or 0),
        "price_hourly_usd": round(float(o["dph_total"]) * markup, 4),
        "cpu_ram_gb": round((o.get("cpu_ram") or 0) / 1024),
        "cpu_cores": int(o.get("cpu_cores") or 0),
        "disk_gb": get_settings().vast_disk_gb,
        "location": o.get("geolocation") or "",
        "reliability": None,  # not published for this source
        "download_mbps": 0,
        "cuda": None,
        "bf16": _bf16(o.get("gpu_name") or ""),
    }
