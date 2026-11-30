"""SQLAlchemy 2 database engine, session dependency, and health probe."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from kubespot_common.config import settings


class Base(DeclarativeBase):
    pass


def build_engine(url: str | None = None) -> Engine:
    db_url = url or settings.database_url
    connect_args: dict[str, Any] = {}
    if db_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(db_url, pool_pre_ping=True, future=True, connect_args=connect_args)


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def configure_database(url: str) -> None:
    """Rebind engine/sessionmaker (used in tests and custom entrypoints)."""
    global engine, SessionLocal
    engine = build_engine(url)
    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )


def init_db() -> None:
    """Ensure pgvector extension (when PostgreSQL) and tables exist."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_ready() -> tuple[bool, dict[str, Any]]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, {"dialect": engine.dialect.name}
    except Exception as exc:  # noqa: BLE001
        return False, {"error": str(exc)}
