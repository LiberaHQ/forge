"""Distillation, step 1: a teacher model answers every prompt; the answers become the student's
training set. With `teacher.system_prompt` or a per-task `hint`, the teacher gets guidance the
student never sees (the idea behind on-policy self-distillation), so the student learns to do
unaided what the teacher did with help. Step 2 is the normal fine-tuning run."""

from __future__ import annotations

import json
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import Dataset, DatasetKind, DatasetStatus, Run
from ancore_api.services import log
from ancore_api.storage import get_storage
from ancore_common.jsonl import validate_lines

from .evaljob import secret_env


def _user_messages(row: dict) -> list[dict]:
    """What the student will see: the conversation without any answer."""
    if row.get("input"):
        return list(row["input"])
    if row.get("messages"):
        msgs = list(row["messages"])
        return msgs[:-1] if msgs and msgs[-1].get("role") == "assistant" else msgs
    return [{"role": "user", "content": str(row["prompt"])}]


def ask_teacher(teacher: dict, key: str | None, row: dict) -> str | None:
    student_view = _user_messages(row)
    guide = teacher.get("system_prompt")
    hint = row.get("hint") or (row.get("grader_params") or {}).get("hint")
    msgs = ([{"role": "system", "content": guide}] if guide else []) + student_view
    if hint:
        msgs = msgs[:-1] + [
            {"role": msgs[-1]["role"], "content": f"{msgs[-1]['content']}\n\n(Hint for you only: {hint})"}
        ]
    body: dict[str, Any] = {
        "model": teacher["model"],
        "messages": msgs,
        "temperature": teacher.get("temperature", 0.7),
        "max_tokens": teacher.get("max_tokens", 512),
    }
    r = httpx.post(
        f"{teacher['base_url'].rstrip('/')}/chat/completions",
        json=body,
        timeout=300,
        headers={"Authorization": f"Bearer {key}"} if key else {},
    )
    if r.status_code >= 400:
        return None
    return (r.json()["choices"][0]["message"]["content"] or "").strip() or None


def teach(rid: uuid.UUID) -> None:
    st = get_storage()
    with SessionLocal() as db:
        run = db.get(Run, rid)
        spec = dict(run.spec)
        teacher = dict(spec["teacher"])
        src = db.scalar(select(Dataset).where(Dataset.project_id == run.project_id, Dataset.name == spec["dataset"]))
        if src is None or not src.r2_key or not st.exists(src.r2_key):
            raise RuntimeError(f"dataset '{spec['dataset']}' has no uploaded file")
        project_id, src_key, src_name = run.project_id, src.r2_key, src.name
        log(db, run, f"teacher {teacher['model']} is answering the prompts of {src_name}")
    keyname = teacher.get("api_key_secret")
    key = secret_env(project_id, [keyname]).get(keyname) if keyname else None
    rows = [json.loads(ln) for ln in st.iter_lines(src_key) if ln.strip()]
    limit = int(spec.get("max_train_examples") or 0)
    rows = rows[:limit] if limit > 0 else rows

    with ThreadPoolExecutor(max_workers=int(teacher.get("concurrency", 4))) as pool:
        answers = list(pool.map(lambda r: ask_teacher(teacher, key, r), rows))
    pairs = [(r, a) for r, a in zip(rows, answers, strict=True) if a]
    if not pairs:
        raise RuntimeError("the teacher answered none of the prompts (check its URL, model and key)")

    name = f"{src_name}-distilled-{str(rid)[:8]}"
    with SessionLocal() as db:
        d = Dataset(project_id=project_id, name=name, kind=DatasetKind.train)
        db.add(d)
        db.flush()
        d.r2_key = f"datasets/{project_id}/{d.id}.jsonl"
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "distilled.jsonl"
            f.write_text(
                "".join(
                    json.dumps(
                        {"messages": [*_user_messages(r), {"role": "assistant", "content": a}]}, ensure_ascii=False
                    )
                    + "\n"
                    for r, a in pairs
                ),
                encoding="utf-8",
            )
            d.row_count = validate_lines(f.open("rb"))
            d.status = DatasetStatus.ready
            st.put_file(d.r2_key, f)
        run = db.get(Run, rid)
        run.spec = {**spec, "dataset": name, "distilled_from": src_name}
        db.commit()
        log(db, run, f"teacher answered {len(pairs)}/{len(rows)} prompts; training the student on {name}")
