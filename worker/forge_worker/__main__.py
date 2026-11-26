"""The forge worker: takes queued runs one at a time and trains them on the GPU machine.

uv run python -m forge_worker          # keep running, check for work every few seconds
uv run python -m forge_worker --once   # run at most one job, then exit
"""

from __future__ import annotations

import argparse
import time

from .provider import SSHProvider
from .runner import Runner, claim_next
from .settings import get_worker_settings


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="handle at most one run, then exit")
    ap.add_argument("--idle-seconds", type=float, default=5.0)
    args = ap.parse_args()

    s = get_worker_settings()
    runner = Runner(SSHProvider(s), s)
    print(f"forge worker: GPU machine {s.ssh_user}@{s.ssh_host}:{s.ssh_port}, waiting for queued runs")
    while True:
        rid = claim_next()
        if rid is None:
            if args.once:
                print("no queued runs")
                return
            time.sleep(args.idle_seconds)
            continue
        print(f"run {rid}: starting")
        status = runner.execute(rid)
        print(f"run {rid}: {status.value}")
        if args.once:
            return


if __name__ == "__main__":
    main()
