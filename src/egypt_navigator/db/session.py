"""PostgreSQL connection and SQLAlchemy session lifecycle."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from egypt_navigator.config import get_settings
from egypt_navigator.db.models import Base


class DatabaseManager:
    """Manages PostgreSQL engine, schema creation, and transactional sessions."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or get_settings().database_url
        self.engine: Engine = create_engine(
            self.database_url,
            pool_pre_ping=True,
            future=True,
        )
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    def create_tables(self) -> None:
        Base.metadata.create_all(bind=self.engine)

    def drop_tables(self) -> None:
        Base.metadata.drop_all(bind=self.engine)

    def health_check(self) -> dict[str, str]:
        with self.engine.connect() as conn:
            dialect = self.engine.dialect.name
            version = conn.execute(text("SELECT version()")).scalar() if dialect == "postgresql" else "sqlite"
        return {"status": "ok", "dialect": dialect, "version": str(version)}

    @contextmanager
    def session(self) -> Iterator[Session]:
        db = self.SessionLocal()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


_default_manager: DatabaseManager | None = None


def get_db_manager(database_url: str | None = None) -> DatabaseManager:
    global _default_manager
    if database_url is not None:
        return DatabaseManager(database_url)
    if _default_manager is None:
        _default_manager = DatabaseManager()
    return _default_manager
