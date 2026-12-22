"""SQLAlchemy database engine, session factory, and safe SQLite schema compatibility."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base class for all CRM and operational models."""


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection: Any, connection_record: Any) -> None:
    """Enable SQLite foreign key enforcement on every connection."""
    module_name = type(dbapi_connection).__module__
    if "sqlite3" in module_name:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite or standard RDBMS."""
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
    )


settings = get_settings()
engine = create_db_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

# Non-destructive additive column migrations for existing SQLite databases.
_SQLITE_COLUMN_MIGRATIONS: dict[str, dict[str, str]] = {
    "leads": {
        "qualification_data": "JSON",
        "clarification_requested_at": "DATETIME",
        "clarification_attempts": "INTEGER NOT NULL DEFAULT 0",
    },
    "audit_logs": {
        "event_id": "VARCHAR(128)",
        "scoring_evidence": "JSON",
        "duration_ms": "FLOAT",
        "token_usage": "JSON",
        "error_info": "JSON",
    },
    "human_reviews": {
        "context_snapshot": "JSON",
    },
    "error_queue": {
        "max_retries": "INTEGER NOT NULL DEFAULT 3",
        "next_retry_at": "DATETIME",
        "is_retryable": "BOOLEAN NOT NULL DEFAULT 1",
    },
    "outbox": {
        "retry_count": "INTEGER NOT NULL DEFAULT 0",
        "max_retries": "INTEGER NOT NULL DEFAULT 3",
        "next_retry_at": "DATETIME",
        "last_error": "TEXT",
    },
}


def apply_sqlite_schema_migrations(bind_engine: Engine) -> list[str]:
    """Safely add missing nullable/defaulted columns to existing SQLite tables without deleting data."""
    if bind_engine.dialect.name != "sqlite":
        return []

    added_columns: list[str] = []
    with bind_engine.begin() as conn:
        existing_tables = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
        for table_name, columns in _SQLITE_COLUMN_MIGRATIONS.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            }
            for col_name, col_def in columns.items():
                if col_name not in existing_cols:
                    conn.execute(
                        text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
                    )
                    added_columns.append(f"{table_name}.{col_name}")
    return added_columns


def init_db(bind_engine: Engine | None = None) -> None:
    """Create missing tables and apply non-destructive SQLite column migrations."""
    import app.models  # noqa: F401  # Ensure all ORM models are registered on Base.metadata

    target_engine = bind_engine or engine
    Base.metadata.create_all(bind=target_engine)
    apply_sqlite_schema_migrations(target_engine)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session per request and close it safely."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
