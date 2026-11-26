"""The job runner arrives in Phase 2.4: it will claim queued runs from Postgres
(SELECT ... FOR UPDATE SKIP LOCKED), launch them on a rented GPU, stream logs
and always tear the machine down. For now it only reports what is waiting.

    uv run python -m forge_worker
"""

from sqlalchemy import func, select

from forge_api.db import SessionLocal
from forge_api.models import Run, RunStatus


def main() -> None:
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Run).where(Run.status == RunStatus.queued))
    print(f"{n} queued run(s). The GPU launcher is Phase 2.4; nothing launched.")


if __name__ == "__main__":
    main()
