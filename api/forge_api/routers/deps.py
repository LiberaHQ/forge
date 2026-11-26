"""Lookups that enforce org scoping: anything outside the caller's org is a 404."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import Dataset, Project, Run, User


def project_for(db: Session, user: User, project_id: uuid.UUID) -> Project:
    p = db.get(Project, project_id)
    if p is None or p.org_id != user.org_id:
        raise HTTPException(404, "project not found")
    return p


def run_for(db: Session, user: User, run_id: uuid.UUID) -> Run:
    r = db.get(Run, run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    project_for(db, user, r.project_id)
    return r


def dataset_for(db: Session, user: User, dataset_id: uuid.UUID) -> Dataset:
    d = db.get(Dataset, dataset_id)
    if d is None:
        raise HTTPException(404, "dataset not found")
    project_for(db, user, d.project_id)
    return d
