from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .settings import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_sessionmaker: sessionmaker | None = None


def configure(url: str | None = None) -> None:
    """(Re)create the engine. Tests call this with the test database URL."""
    global _engine, _sessionmaker
    _engine = create_engine(url or get_settings().database_url, pool_pre_ping=True)
    _sessionmaker = sessionmaker(_engine, expire_on_commit=False)


def engine():
    if _engine is None:
        configure()
    return _engine


def SessionLocal() -> Session:  # noqa: N802 (reads like a class at call sites)
    if _sessionmaker is None:
        configure()
    return _sessionmaker()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
