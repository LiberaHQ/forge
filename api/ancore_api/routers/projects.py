from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, Project, Secret, User
from ..schemas import DatasetIn, DatasetOut, ProjectIn, ProjectOut, SecretIn, SecretOut
from ..security import current_user, encrypt
from ..storage import get_storage
from .deps import dataset_for, project_for, visible_projects

router = APIRouter(prefix="/v1", tags=["projects"])


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    key = getattr(user, "api_key", None)
    p = Project(org_id=user.org_id, name=body.name, created_by_key_id=key.family if key else None)
    db.add(p)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"a project called '{body.name}' already exists in your org; pick another name") from e
    return p


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Project).where(visible_projects(user)).order_by(Project.created_at)).all()


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return project_for(db, user, project_id)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_for(db, user, project_id)
    storage = get_storage()
    for key in db.scalars(select(Dataset.r2_key).where(Dataset.project_id == p.id, Dataset.r2_key.is_not(None))):
        storage.delete(key)  # stored files don't cascade with the rows
    db.delete(p)
    db.commit()
    return Response(status_code=204)


# --- secrets -----------------------------------------------------------------


@router.put("/projects/{project_id}/secrets/{key}", response_model=SecretOut)
def put_secret(
    project_id: uuid.UUID,
    key: str,
    body: SecretIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    project_for(db, user, project_id)
    s = db.scalar(select(Secret).where(Secret.project_id == project_id, Secret.key == key))
    if s is None:
        s = Secret(project_id=project_id, key=key, value_encrypted=encrypt(body.value))
        db.add(s)
    else:
        s.value_encrypted = encrypt(body.value)
    db.commit()
    db.refresh(s)
    return s


@router.get("/projects/{project_id}/secrets", response_model=list[SecretOut])
def list_secrets(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    return db.scalars(select(Secret).where(Secret.project_id == project_id).order_by(Secret.key)).all()


@router.delete("/projects/{project_id}/secrets/{key}", status_code=204)
def delete_secret(project_id: uuid.UUID, key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    s = db.scalar(select(Secret).where(Secret.project_id == project_id, Secret.key == key))
    if s is None:
        raise HTTPException(404, "secret not found")
    db.delete(s)
    db.commit()
    return Response(status_code=204)


# --- datasets (upload arrives in Phase 2.3) ------------------------------------


@router.post("/projects/{project_id}/datasets", response_model=DatasetOut, status_code=201)
def create_dataset(
    project_id: uuid.UUID, body: DatasetIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    project_for(db, user, project_id)
    d = Dataset(project_id=project_id, name=body.name, kind=body.kind)
    db.add(d)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"dataset '{body.name}' already exists") from e
    db.refresh(d)
    return d


@router.get("/projects/{project_id}/datasets", response_model=list[DatasetOut])
def list_datasets(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    return db.scalars(select(Dataset).where(Dataset.project_id == project_id).order_by(Dataset.created_at)).all()


@router.get("/datasets/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return dataset_for(db, user, dataset_id)


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = dataset_for(db, user, dataset_id)
    if d.r2_key:
        get_storage().delete(d.r2_key)
    db.delete(d)
    db.commit()
    return Response(status_code=204)
