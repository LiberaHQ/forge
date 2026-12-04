"""Renting a GPU for one workspace: offers at Ancore's price, credit needed up front, the GPU joins the pool as the
workspace's private machine once it answers, its runs and serving go there (nobody else's), billed per minute,
given back on stop, when credit runs out, or when it never comes up (not charged)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from ancore_api import db, rentals, runpod, vast
from ancore_api.models import (
    ComputeTarget,
    CreditEntry,
    GpuRental,
    MachineStatus,
    Run,
    RunKind,
    User,
)
from ancore_api.settings import get_settings


class FakeVast:
    def __init__(self):
        self.status = "loading"
        self.rented, self.destroyed = [], []
        self.gone = False

    def offers(self, min_vram_gb, max_hourly, gpu=None, regions=None, limit=40, offer_id=None):
        rows = [
            {"id": 13, "gpu_name": "RTX 3090", "gpu_ram": 24576, "dph_total": 0.30, "geolocation": "CA"},
            {
                "id": 11,
                "gpu_name": "RTX 3090",
                "gpu_ram": 24576,
                "dph_total": 0.20,
                "geolocation": "US",
                "reliability2": 0.99,
                "disk_space": 100,
                "cpu_ram": 32768,
            },
            {
                "id": 12,
                "gpu_name": "RTX 2080 Ti",
                "gpu_ram": 11264,
                "dph_total": 0.10,
                "geolocation": "DE",
                "reliability2": 0.97,
                "disk_space": 80,
                "cpu_ram": 16384,
            },
        ]
        rows = [r for r in rows if r["gpu_ram"] >= min_vram_gb * 1000 and r["dph_total"] <= max_hourly]
        if offer_id is not None:
            rows = [r for r in rows if r["id"] == offer_id]
        return rows

    def rent(self, offer_id, label):
        self.rented.append(offer_id)
        return 900 + offer_id

    def instance(self, iid):
        if self.gone:
            return None
        inst = {"id": iid, "actual_status": self.status}
        if self.status == "running":
            inst |= {"public_ipaddr": "10.0.0.5", "ports": {"22/tcp": [{"HostPort": "41022"}]}}
        return inst

    def destroy(self, iid):
        self.destroyed.append(iid)


@pytest.fixture
def fake(monkeypatch):
    s = get_settings()
    for k, v in {
        "vast_api_key": "test",
        "runpod_api_key": "",  # tests never reach the second source (a real key may be in .env)
        "credits_enabled": True,
        "credit_exempt_admins": False,
        "credit_markup": 1.05,
        "credit_min_run_usd": 0.5,
        "rental_prepay_hours": 1.0,
    }.items():
        monkeypatch.setattr(s, k, v)
    f = FakeVast()
    monkeypatch.setattr(vast, "_client", f)
    monkeypatch.setattr(rentals, "_offers_cache", None)
    monkeypatch.setattr(rentals, "_last_good", {})
    monkeypatch.setattr(runpod, "_client", None)
    return f


def _grant(email, usd):
    with db.SessionLocal() as s:
        u = s.scalar(select(User).where(User.email == email))
        s.add(CreditEntry(user_id=u.id, cents=int(usd * 100), kind="grant", note="test"))
        s.commit()


def _healthy(name):
    with db.SessionLocal() as s:
        s.merge(MachineStatus(name=name, healthy=True, checked_at=datetime.now(UTC), gpu="RTX 3090"))
        s.commit()


def _tick():
    with db.SessionLocal() as s:
        return rentals.tick(s)


def test_runpod_offers_only_secure_cloud_for_direct_ssh():
    assert runpod._clouds() == ["SECURE"]


def test_runpod_uses_runtime_ssh_port_when_direct_endpoint_is_missing():
    class FakeResponse:
        status_code = 200
        content = b"{}"

        def json(self):
            return {
                "status": "RUNNING",
                "cost": 0.3,
                "ssh": {
                    "proxy": {"host": "ssh.runpod.io", "port": 22, "username": "pod-user"},
                    "direct": None,
                },
                "runtime": {"ports": [{"private": 22, "public": 45678, "ip": "192.0.2.10", "type": "tcp"}]},
            }

    class FakeHTTP:
        def get(self, path):
            assert path == "/pods/pod-id"
            return FakeResponse()

    api = object.__new__(runpod.RunPod)
    api.http = FakeHTTP()

    instance = api.instance("pod-id")

    assert instance["public_ipaddr"] == "192.0.2.10"
    assert instance["ports"] == {"22/tcp": [{"HostPort": "45678"}]}
    assert "ssh_proxy_available" not in instance


def test_runpod_reports_proxy_while_waiting_for_direct_ssh():
    class FakeResponse:
        status_code = 200
        content = b"{}"

        def json(self):
            return {
                "status": "RUNNING",
                "cost": 0.3,
                "ssh": {"proxy": {"host": "ssh.runpod.io", "port": 22, "username": "pod-user"}, "direct": None},
                "runtime": {"ports": [{"private": 19123, "public": 60847, "ip": "100.65.26.50", "type": "http"}]},
            }

    class FakeHTTP:
        def get(self, path):
            return FakeResponse()

    api = object.__new__(runpod.RunPod)
    api.http = FakeHTTP()

    instance = api.instance("pod-id")

    assert instance["ssh_proxy_available"] is True
    assert vast.ssh_address(instance) is None


def test_rent_a_gpu_use_it_and_give_it_back(client, make_user, fake):
    from ancore_worker.runner import claim_next

    h = make_user("a@x.com")
    other = make_user("b@x.com")
    offers = client.get("/v1/gpus/offers", headers=h).json()
    assert offers["enabled"] is True
    # the console's list: one row per kind of GPU, cheapest first, with how many are free
    assert [(o["id"], o["available"]) for o in offers["offers"]] == [(12, 1), (11, 2)]
    assert offers["offers"][1]["price_hourly_usd"] == pytest.approx(0.21)  # Vast's price + the fee
    assert offers["offers"][1]["bf16"] is True and offers["offers"][0]["bf16"] is False

    r = client.post("/v1/gpus/rent", json={"offer_id": 11}, headers=h)
    assert r.status_code == 402 and "add credit" in r.json()["detail"]
    _grant("a@x.com", 5)
    r = client.post("/v1/gpus/rent", json={"offer_id": 11}, headers=h)
    assert r.status_code == 201, r.text
    rental = r.json()
    assert rental["status"] == "starting" and fake.rented == [11]
    assert client.post("/v1/gpus/rent", json={"offer_id": 99}, headers=other).status_code in (402, 404)

    _tick()  # Vast still loading
    assert client.get("/v1/gpus/rentals", headers=h).json()["active"][0]["status"] == "starting"
    fake.status = "running"
    _tick()  # running: joins the pool as a private machine
    name = rental["target"]
    with db.SessionLocal() as s:
        c = s.scalar(select(ComputeTarget).where(ComputeTarget.name == name))
        assert (c.ssh_host, c.ssh_port, c.hourly_usd) == ("10.0.0.5", 41022, 0.0)
    _healthy(name)  # its worker reached the GPU
    _tick()
    cur = client.get("/v1/gpus/rentals", headers=h).json()["active"][0]
    assert cur["status"] == "ready"
    assert client.get("/v1/serving", headers=h).json()["own_gpu"] is True
    assert client.get("/v1/serving", headers=other).json()["own_gpu"] is False

    # the workspace's runs go to its GPU, others' don't
    pa = client.post("/v1/projects", json={"name": "a"}, headers=h).json()["id"]
    pb = client.post("/v1/projects", json={"name": "b"}, headers=other).json()["id"]
    with db.SessionLocal() as s:
        ua = s.scalar(select(User).where(User.email == "a@x.com"))
        ra = Run(project_id=pa, kind=RunKind.sft, spec={"model": "m"}, user_id=ua.id)
        rb = Run(project_id=pb, kind=RunKind.sft, spec={"model": "m"})
        s.add_all([ra, rb])
        s.commit()
        ra_id, rb_id = ra.id, rb.id
    assert claim_next(None) == rb_id  # the shared GPU skips the workspace with its own GPU
    assert claim_next(None) is None
    assert claim_next(name) == ra_id
    with db.SessionLocal() as s:
        run = s.get(Run, ra_id)
        from ancore_api.credits import cost_cents

        run.started_at = datetime.now(UTC) - timedelta(minutes=30)
        assert cost_cents(run, s) == 0  # the rental is billed instead

    # billed per minute at Ancore's price
    with db.SessionLocal() as s:
        g = s.scalar(select(GpuRental))
        g.billed_at = datetime.now(UTC) - timedelta(hours=1)
        s.commit()
        rentals.bill_rentals(s)
        e = s.scalar(select(CreditEntry).where(CreditEntry.ref == f"gpu:{g.id}"))
        assert e.cents == -21

    assert client.post(f"/v1/gpus/rentals/{rental['id']}/stop", headers=other).status_code == 404
    assert client.post(f"/v1/gpus/rentals/{rental['id']}/stop", headers=h).json()["status"] == "stopping"
    _tick()
    assert fake.destroyed == [911]
    body = client.get("/v1/gpus/rentals", headers=h).json()
    assert body["active"] == [] and body["past"][0]["status"] == "ended"
    with db.SessionLocal() as s:
        assert s.scalar(select(ComputeTarget).where(ComputeTarget.name == name)) is None
        assert s.get(MachineStatus, name) is None
    assert client.get("/v1/serving", headers=h).json()["own_gpu"] is False


def test_out_of_credit_stops_the_gpu(client, make_user, fake):
    h = make_user("a@x.com")
    _grant("a@x.com", 0.25)
    r = client.post("/v1/gpus/rent", json={"offer_id": 12}, headers=h).json()  # $0.105/h, needs $0.11
    fake.status = "running"
    _tick()
    _healthy(r["target"])
    _tick()
    with db.SessionLocal() as s:
        g = s.scalar(select(GpuRental))
        assert g.status == "ready"
        g.billed_at = datetime.now(UTC) - timedelta(hours=3)
        s.commit()
        said = rentals.bill_rentals(s)
        assert said and "out of credit" in said[0]
    _tick()
    assert fake.destroyed == [912]
    with db.SessionLocal() as s:
        assert s.scalar(select(GpuRental)).status == "ended"


def test_a_gpu_that_never_comes_up_is_given_back_free(client, make_user, fake):
    h = make_user("a@x.com")
    _grant("a@x.com", 5)
    client.post("/v1/gpus/rent", json={"offer_id": 11}, headers=h)
    with db.SessionLocal() as s:
        g = s.scalar(select(GpuRental))
        g.created_at = datetime.now(UTC) - timedelta(minutes=60)
        s.commit()
    _tick()
    with db.SessionLocal() as s:
        g = s.scalar(select(GpuRental))
        assert g.status == "failed" and "not charged" in g.message
        assert s.scalar(select(CreditEntry).where(CreditEntry.ref == f"gpu:{g.id}")) is None
    assert fake.destroyed == [911]


def test_renting_is_off_without_a_key(client, make_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "vast_api_key", "")
    monkeypatch.setattr(vast, "_client", None)
    monkeypatch.setattr(get_settings(), "runpod_api_key", "")
    monkeypatch.setattr(runpod, "_client", None)
    h = make_user("a@x.com")
    assert client.get("/v1/gpus/offers", headers=h).json()["enabled"] is False
    assert client.post("/v1/gpus/rent", json={"offer_id": 1}, headers=h).status_code == 503


def test_a_taken_gpu_is_swapped_for_the_same_kind(client, make_user, fake):
    h = make_user("a@x.com")
    _grant("a@x.com", 5)
    # the machine on the list (id 99) is gone: another RTX 3090 at the price shown is rented instead
    body = {"offer_id": 99, "gpu": "RTX 3090", "vram_gb": 24, "price_hourly_usd": 0.21}
    r = client.post("/v1/gpus/rent", json=body, headers=h)
    assert r.status_code == 201, r.text
    assert fake.rented == [11] and r.json()["gpu"] == "RTX 3090"
    # nothing like it left at that price: a clear message, nothing rented
    h2 = make_user("b@x.com")
    _grant("b@x.com", 5)
    body = {"offer_id": 98, "gpu": "RTX 4090", "vram_gb": 24, "price_hourly_usd": 0.5}
    r = client.post("/v1/gpus/rent", json=body, headers=h2)
    assert r.status_code == 404 and "taken" in r.json()["detail"]
    assert fake.rented == [11]


def test_renting_moves_on_when_the_machine_is_taken_meanwhile(client, make_user, fake):
    h = make_user("a@x.com")
    _grant("a@x.com", 5)
    real = fake.rent
    fake.taken = {12}

    def rent(offer_id, label):
        if offer_id in fake.taken:
            raise vast.VastError("no longer available")
        return real(offer_id, label)

    fake.rent = rent
    r = client.post("/v1/gpus/rent", json={"offer_id": 12}, headers=h)
    assert r.status_code == 502 and "taken" in r.json()["detail"]  # no other RTX 2080 Ti: nothing rented
    assert fake.rented == []


def test_several_gpus_a_default_and_picking_one(client, make_user, fake):
    from ancore_api import serving_switch
    from ancore_worker.runner import claim_next

    h = make_user("a@x.com")
    _grant("a@x.com", 5)
    a = client.post("/v1/gpus/rent", json={"offer_id": 12}, headers=h).json()
    b = client.post("/v1/gpus/rent", json={"offer_id": 11}, headers=h).json()
    assert a["is_default"] is True and b["is_default"] is False  # the first one is the default
    fake.status = "running"
    _tick()
    _healthy(a["target"])
    _healthy(b["target"])
    _tick()
    body = client.get("/v1/gpus/rentals", headers=h).json()
    assert [x["status"] for x in body["active"]] == ["ready", "ready"] and body["default"] == a["target"]
    opts = client.get("/v1/gpus/choices", headers=h).json()["options"]
    assert [o["id"] for o in opts] == ["", "shared", a["target"], b["target"]]

    # runs: no GPU named -> the default; a GPU named -> that one; "shared" -> the shared GPU
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    ids = {}
    for name, gpu in (("plain", None), ("on_b", b["target"]), ("shared", "shared")):
        spec = {"model": "Qwen/Qwen3-0.6B", "dataset": "x", **({"gpu": gpu} if gpu else {})}
        r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h)
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]
    assert str(claim_next(b["target"])) == ids["on_b"]
    assert claim_next(b["target"]) is None  # not the default: takes only what names it
    assert str(claim_next(None)) == ids["shared"]
    assert str(claim_next(a["target"])) == ids["plain"]
    bad = {"model": "m", "dataset": "x", "gpu": "gpu-nope"}
    assert client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": bad}, headers=h).status_code == 422

    # deployments: served on the GPU they name, else the default; the default can change, even to the shared GPU
    d = client.post(f"/v1/projects/{pid}/deployments", json={"name": "base", "model": "Qwen/Qwen3-0.6B"}, headers=h)
    assert d.status_code == 201, d.text
    assert d.json()["served_on"] == a["target"]
    moved = client.post(f"/v1/deployments/{d.json()['id']}/gpu", json={"gpu": b["target"]}, headers=h).json()
    assert moved["gpu"] == b["target"] and moved["served_on"] == b["target"]
    client.post("/v1/gpus/default", json={"target": None}, headers=h)
    with db.SessionLocal() as s:
        u = s.scalar(select(User).where(User.email == "a@x.com"))
        assert serving_switch.node_id_for(s, u.org_id) == "default"
        assert serving_switch.nodes_for_org(s, u.org_id) == {"default", b["target"]}

    # giving back the GPU a deployment names: it falls back to the default
    client.post(f"/v1/gpus/rentals/{b['id']}/stop", headers=h)
    _tick()
    dep = client.get(f"/v1/deployments/{d.json()['id']}", headers=h).json()
    assert dep["served_on"] == "shared"


def test_only_the_sources_listed_are_offered(client, make_user, fake, monkeypatch):
    h = make_user("a@x.com")
    monkeypatch.setattr(get_settings(), "gpu_sources", "runpod")  # Vast's key is set, but it isn't offered
    assert client.get("/v1/gpus/offers", headers=h).json()["enabled"] is False
    assert client.post("/v1/gpus/rent", json={"offer_id": 11}, headers=h).status_code == 503
    assert fake.rented == []
    monkeypatch.setattr(get_settings(), "gpu_sources", "vast,runpod")
    monkeypatch.setattr(rentals, "_offers_cache", None)
    assert client.get("/v1/gpus/offers", headers=h).json()["offers"]
