"""The Ancore worker: runs queued jobs on the GPU machine and, when serving is switched on
(console Inference page, or `ancore serving start`), keeps your deployments served there too.

    uv run python -m ancore_worker              # jobs + serving switch, plus a worker for every compute target
    uv run python -m ancore_worker --once       # run at most one job, then exit
    uv run python -m ancore_worker --no-serving # jobs only (serving handled elsewhere)
    uv run python -m ancore_worker --no-pool    # only the .env machine; start compute workers yourself

All GPU machines form one pool (see pool.py): runs go to whichever healthy machine is free, a machine that's down
takes nothing, and serving moves to a healthy machine when its machine goes away.

One small GPU can't train and serve at once, so serving pauses while a job runs and resumes
right after; deployments answer 503 with Retry-After in between.
"""

from __future__ import annotations

import argparse
import signal
import time

from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import GpuRental, Run, ServingNode
from ancore_api.workflows import advance as advance_workflows

from .checks import run_check
from .gpumem import NO_GPU, PeakSampler, fits_next_to_serving, record_peak, retry_alone
from .harnesses import HarnessManager
from .online import score_conversations
from .pool import DEFAULT, Probe, Supervisor, another_idle_machine, choose_serving_machine, serving_machine, set_busy
from .provider import ProviderError, SSHProvider
from .runner import TRAINER_DIR, Runner, claim_next, orphaned_runs, reap, reap_job_servers
from .serving import ServingManager
from .settings import get_worker_settings

NODE = "default"


def serving_switch(node_id: str = NODE) -> tuple[bool, str]:
    with SessionLocal() as db:
        n = db.get(ServingNode, node_id)
        return (bool(n and n.desired), (n.base_model if n else None) or "Qwen/Qwen3-0.6B")


_last_chain_scan = 0.0
_last_serving_bill = 0.0
_last_rental_tick = 0.0


def rented_gpu(name: str) -> bool:
    """Is this worker's machine a workspace's rented GPU? It then serves that workspace on itself."""
    from ancore_api.rentals import is_rental_target

    with SessionLocal() as db:
        return is_rental_target(db, name)


def background_duties(harness_mgr: HarnessManager) -> None:
    try:
        harness_mgr.tick()
    except Exception as e:  # noqa: BLE001 - hosted harnesses must never stop the worker
        print(f"hosted harness problem: {e}")
    try:
        with SessionLocal() as db:
            if n := advance_workflows(db, run_check):
                print(f"workflows: {n} step change(s)")
    except Exception as e:  # noqa: BLE001 - a bad workflow must never stop the worker
        print(f"workflow problem: {e}")
    try:
        from ancore_api.chains import enabled, scan

        global _last_chain_scan
        if enabled() and time.time() - _last_chain_scan > 30:  # new blocks every few seconds; no need to ask more
            _last_chain_scan = time.time()
            with SessionLocal() as db:
                for chain, n in scan(db).items():
                    if isinstance(n, str):
                        print(f"deposits on {chain}: {n}")
                    elif n:
                        print(f"credits: {n} deposit(s) found on {chain}")
    except Exception as e:  # noqa: BLE001 - a node hiccup must never stop jobs
        print(f"USDC deposit watcher problem: {e}")
    try:
        from ancore_api.credits import bill_serving

        global _last_serving_bill
        if time.time() - _last_serving_bill > 60:
            _last_serving_bill = time.time()
            with SessionLocal() as db:
                node = db.get(ServingNode, NODE)
                if node is not None and (msg := bill_serving(db, node)):
                    print(f"serving: {msg}")
                from ancore_api.credits import low_balance_sweep

                if n := low_balance_sweep(db):
                    print(f"credits: low-balance alert sent to {n} person(s)")
    except Exception as e:  # noqa: BLE001 - billing must never stop jobs
        print(f"serving billing problem: {e}")
    try:
        from ancore_api.rentals import bill_rentals
        from ancore_api.rentals import tick as rentals_tick

        global _last_rental_tick
        if time.time() - _last_rental_tick > 20:
            _last_rental_tick = time.time()
            with SessionLocal() as db:
                for line in rentals_tick(db) + bill_rentals(db):
                    print(f"rented GPU {line}")
    except Exception as e:  # noqa: BLE001 - a Vast hiccup must never stop jobs
        print(f"rented GPU problem: {e}")
    try:
        if n := score_conversations():
            print(f"online eval: scored {n} conversation(s)")
    except Exception as e:  # noqa: BLE001 - scoring must never stop jobs or serving
        print(f"online eval problem: {e}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="handle at most one run, then exit")
    ap.add_argument("--no-serving", action="store_true", help="ignore the serving switch")
    ap.add_argument("--idle-seconds", type=float, default=5.0)
    ap.add_argument("--no-pool", action="store_true", help="don't start workers for the compute targets")
    ap.add_argument(
        "--compute",
        help="run jobs for this compute target (ancore compute add) instead of the .env machine; "
        "only the default worker serves, hosts harnesses and advances workflows",
    )
    args = ap.parse_args()

    compute = args.compute
    if compute:
        from .settings import settings_for_compute

        s = settings_for_compute(compute)
    else:
        s = get_worker_settings()
    name = compute or DEFAULT
    private = bool(compute) and rented_gpu(compute)
    node_id = compute if private else NODE  # a rented GPU runs its own model server for its workspace
    provider = SSHProvider(s)
    runner = Runner(provider, s, name=name)
    probe = Probe(provider, name)
    pool = Supervisor() if not compute and not args.no_pool and not args.once else None
    mgr: ServingManager | None = None
    harness_mgr = HarnessManager()
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print(
        f"Ancore worker{f' [{compute}]' if compute else ''}: GPU machine {s.ssh_user}@{s.ssh_host}:{s.ssh_port}, "
        "waiting for jobs" + ("" if args.no_serving else " and the serving switch")
    )
    try:
        if private:
            with SessionLocal() as db:
                rental = db.scalar(select(GpuRental).where(GpuRental.target_name == compute))
                if rental is not None and rental.status == "starting":
                    rental.message = "installing required GPU software"
                    db.commit()
        if compute:
            if private:
                print(f"gpu: preparing rented machine {name} before marking it ready", flush=True)
            else:
                print(f"gpu: preparing compute machine {name} before accepting work", flush=True)
            said = ""
            while True:  # a machine that just came up may not answer SSH yet: keep trying, don't crash the worker
                try:
                    provider.prepare(TRAINER_DIR)
                    break
                except ProviderError as e:
                    if str(e) != said:
                        print(f"gpu: setup of {name} failed, trying again: {e}", flush=True)
                    said = str(e)
                    time.sleep(15)
        elif s.ssh_host:
            try:
                print(f"gpu: preparing configured machine {name}", flush=True)
                provider.prepare(TRAINER_DIR)
            except ProviderError as e:
                print(f"gpu: setup failed; it will retry before GPU work: {e}", flush=True)
        for rid in orphaned_runs(compute):  # runs a crashed or restarted worker was watching
            print(f"run {rid}: re-attaching")
            print(f"run {rid}: {runner.resume(rid).value}")
        try:
            for rid in reap_job_servers(provider):
                print(f"run {rid}: stopped its leftover model server on the GPU")
        except ProviderError as e:
            print(f"could not check the GPU for leftover servers: {e}")
        last_reap_error = ""
        while True:
            try:
                if compute:
                    from .settings import heartbeat_compute

                    heartbeat_compute(compute)
                for rid in reap(provider, compute):  # a stop in the console always reaches the GPU
                    print(f"run {rid}: stopped its GPU process")
            except ProviderError as e:
                if str(e) != last_reap_error:  # say it once, not every few seconds
                    print(f"could not check GPU processes (GPU machine unreachable?): {e}")
                last_reap_error = str(e)
            else:
                last_reap_error = ""
            if pool is not None:
                pool.tick()
            up = probe.healthy()
            if not args.no_serving and not private and (moved := choose_serving_machine()):
                print(f"serving: moving to machine {moved}")
            if not args.no_serving:
                want, base = serving_switch(node_id)
                # shared serving lives on one machine of the pool; a rented GPU serves its workspace itself
                want = want and up and (private or serving_machine() == name)
                if want:
                    if mgr is None or mgr.base != base:
                        if mgr is not None:
                            mgr.stop_server()
                        mgr = ServingManager(provider, base, node_id=node_id)
                        print(f"serving: starting {base}")
                    try:
                        mgr.tick()
                    except ProviderError as e:
                        print(f"serving problem, retrying: {e}")
                        mgr._set_node(healthy=False, message=f"problem, retrying: {str(e)[:200]}")
                elif mgr is not None:
                    mgr.stop_server()
                    mgr._set_node(healthy=False, message="stopped")
                    mgr = None
                    print("serving: stopped")

            if not compute:  # hosted harnesses, workflows and online evals: the default worker only
                background_duties(harness_mgr)

            # offline machines skip GPU jobs; the default worker still runs no-GPU jobs (hf_deploy, grade, ...)
            serving_here = mgr is not None and mgr.pid is not None
            rid = (
                claim_next(
                    compute,
                    pinned_only=serving_here and not private and another_idle_machine(name),
                    no_gpu_only=not up,
                )
                if (up or not compute)
                else None
            )
            if rid is None:
                if args.once:
                    print("no queued runs")
                    return
                time.sleep(args.idle_seconds)
                continue
            with SessionLocal() as db:
                r = db.get(Run, rid)
                rkind, rspec = r.kind, dict(r.spec or {})
            kind = rkind.value
            gpu_job = rkind not in NO_GPU
            shared, beat = False, None
            if mgr is not None and mgr.pid is not None and gpu_job:
                # serving keeps answering when the job fits in the GPU's free memory; else it pauses for the job
                fits, why = fits_next_to_serving(provider, rkind, rspec)
                if fits:
                    shared = True
                    mgr._set_node(healthy=True, message=f"serving, sharing the GPU with a {kind} run")
                    beat = mgr._beating()  # the loop is busy with the job: keep serving's heartbeat fresh
                    print(f"serving: keeps running next to run {rid} ({why})")
                else:
                    mgr.pause(f"paused: {kind} run {str(rid)[:8]} is using the GPU; resumes when it ends")
                    print(f"serving: paused for run {rid} ({why})")
            print(f"run {rid}: starting on {name}")
            set_busy(name, rid)
            sampler = PeakSampler(provider) if gpu_job else None
            try:
                status = runner.execute(rid)
            finally:
                set_busy(name, None)
                if beat is not None:
                    beat.set()
                if sampler is not None:
                    record_peak(rid, sampler.stop())
            print(f"run {rid}: {status.value}")
            if shared and status.value == "failed" and (again := retry_alone(rid)):
                print(f"run {rid}: ran out of GPU memory next to serving; queued again alone as {again}")
            if status.value == "queued":
                probe.healthy(force=True)  # it failed before training: check the machine before taking more
            if args.once:
                return
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        harness_mgr.stop_all()
        if pool is not None:
            pool.stop_all()
        if mgr is not None:
            mgr.stop_server()
            mgr._set_node(healthy=False, message="worker stopped")
        print("worker stopped")


if __name__ == "__main__":
    main()
