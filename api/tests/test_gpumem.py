"""Serving keeps running next to a job that fits in the GPU's free memory; a job that still runs out of memory is
refunded and queued again to run alone."""

from datetime import UTC, datetime

from sqlalchemy import select

from ancore_api import db
from ancore_api.models import CreditEntry, Run, RunKind, RunStatus, User


class FakeGPU:
    def __init__(self, total=8192, used=2000):
        self.total, self.used = total, used

    def sh(self, cmd, timeout=120, check=True):
        return f"{self.total}, {self.used}\n"


def _project(client, h):
    return client.post("/v1/projects", json={"name": "mem"}, headers=h).json()["id"]


def test_jobs_share_the_gpu_when_they_fit(client, make_user):
    from ancore_worker.gpumem import fits_next_to_serving, need_mib, record_peak

    h = make_user("a@x.com")
    pid = _project(client, h)
    spec = {"model": "Qwen/Qwen3-0.6B"}
    # nothing measured yet: cautious defaults; SFT fits next to serving on 8 GB, GRPO doesn't
    assert fits_next_to_serving(FakeGPU(), RunKind.sft, spec)[0] is True
    ok, why = fits_next_to_serving(FakeGPU(), RunKind.grpo, spec)
    assert ok is False and "only" in why
    assert fits_next_to_serving(FakeGPU(), RunKind.pipeline, spec)[0] is True  # no GPU at all
    assert fits_next_to_serving(FakeGPU(), RunKind.sft, {**spec, "exclusive": True})[0] is False
    assert need_mib(RunKind.sft, {"model": "Qwen/Qwen3-8B"}) > 8192  # big models never share an 8 GB card
    # a measured GRPO run of 2.5 GB: the next one is expected at about that, and now fits
    with db.SessionLocal() as s:
        r = Run(project_id=pid, kind=RunKind.grpo, spec=spec, status=RunStatus.succeeded)
        s.add(r)
        s.commit()
        rid = r.id
    record_peak(rid, 2500)
    assert need_mib(RunKind.grpo, spec) == int(2500 * 1.15 + 300)
    assert fits_next_to_serving(FakeGPU(), RunKind.grpo, spec)[0] is True


def test_out_of_memory_next_to_serving_is_refunded_and_retried_alone(client, make_user):
    from ancore_worker.gpumem import retry_alone

    h = make_user("a@x.com")
    pid = _project(client, h)
    with db.SessionLocal() as s:
        u = s.scalar(select(User).where(User.email == "a@x.com"))
        r = Run(
            project_id=pid,
            kind=RunKind.sft,
            spec={"model": "m"},
            status=RunStatus.failed,
            user_id=u.id,
            error="torch.OutOfMemoryError: CUDA out of memory",
            finished_at=datetime.now(UTC),
        )
        s.add(r)
        s.flush()
        s.add(CreditEntry(user_id=u.id, cents=-7, kind="charge", run_id=r.id, note="sft"))
        s.commit()
        rid, created = r.id, r.created_at
    new = retry_alone(rid)
    assert new is not None
    assert retry_alone(rid) is None  # only once: no second copy, no second refund
    with db.SessionLocal() as s:
        again = s.get(Run, new)
        assert again.status == RunStatus.queued and again.spec["exclusive"] is True and again.created_at == created
        refunds = s.scalars(select(CreditEntry).where(CreditEntry.run_id == rid, CreditEntry.kind == "refund")).all()
        assert [e.cents for e in refunds] == [7]
    assert retry_alone(new) is None  # an exclusive run is never retried again
