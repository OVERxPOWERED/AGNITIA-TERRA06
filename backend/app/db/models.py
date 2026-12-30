"""Database models and connections (SQLModel).

Supports SQLite (default) and Postgres (via psycopg3).
Gracefully degrades to local SQLite if configured Postgres is unreachable.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Generator, Optional

from sqlalchemy import Engine, Index, text
from sqlmodel import Field, Relationship, Session, SQLModel, create_engine, select
from terra.paths import ARTIFACTS

from app.settings import get_settings

log = logging.getLogger(__name__)

_engine: Engine | None = None


class Site(SQLModel, table=True):
    __tablename__ = "sites"
    __table_args__ = (
        Index("ix_sites_name", "name", unique=True),
        Index("ix_sites_location", "lat", "lon"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(index=True, unique=True)
    lat: float
    lon: float
    capacity_kw: float
    timezone: str = "UTC"
    metadata_: Optional[dict] = Field(default=None, sa_column_kwargs={"name": "metadata"})

    forecasts: list["Forecast"] = Relationship(back_populates="site")
    dispatches: list["Dispatch"] = Relationship(back_populates="site")
    dsm_events: list["DSMEvent"] = Relationship(back_populates="site")


class Forecast(SQLModel, table=True):
    __tablename__ = "forecasts"
    __table_args__ = (
        Index("ix_forecasts_site_timestamp", "site_id", "timestamp"),
        Index("ix_forecasts_model_version", "model_version"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    site_id: uuid.UUID = Field(foreign_key="sites.id", index=True)
    timestamp: datetime = Field(index=True)
    horizon_hours: int
    p10_kw: float
    p50_kw: float
    p90_kw: float
    model_version: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    site: Optional[Site] = Relationship(back_populates="forecasts")


class Dispatch(SQLModel, table=True):
    __tablename__ = "dispatches"
    __table_args__ = (
        Index("ix_dispatches_site_timestamp", "site_id", "timestamp"),
        Index("ix_dispatches_status", "status"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    site_id: uuid.UUID = Field(foreign_key="sites.id", index=True)
    timestamp: datetime = Field(index=True)
    target_kw: float
    actual_kw: float = 0.0
    status: str = Field(default="pending", index=True)

    site: Optional[Site] = Relationship(back_populates="dispatches")


class DSMEvent(SQLModel, table=True):
    __tablename__ = "dsm_events"
    __table_args__ = (
        Index("ix_dsm_events_site_time", "site_id", "start_time"),
        Index("ix_dsm_events_active", "start_time", "end_time"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    site_id: uuid.UUID = Field(foreign_key="sites.id", index=True)
    start_time: datetime = Field(index=True)
    end_time: datetime = Field(index=True)
    reduction_kwh: float
    incentive_rate: float

    site: Optional[Site] = Relationship(back_populates="dsm_events")


class RunRow(SQLModel, table=True):
    name: str = Field(primary_key=True)
    issue_time_utc: str
    mode: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    n_alerts: int = 0


class AlertRow(SQLModel, table=True):
    id: str = Field(primary_key=True)
    type: str
    source: str
    start_utc: str
    end_utc: str
    severity: str
    probability: float
    magnitude_mw: float
    message: str
    issue_time_utc: str
    acknowledged: bool = False


def normalize_db_url(raw_url: str) -> str:
    """Normalize postgres:// and postgresql:// to postgresql+psycopg:// preserving query params."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _create_engine_for_url(norm_url: str, default_connect_timeout: int = 5) -> Engine:
    if norm_url.startswith("sqlite"):
        return create_engine(norm_url, connect_args={"check_same_thread": False})

    connect_args: dict[str, Any] = {}
    if "connect_timeout" not in norm_url:
        connect_args["connect_timeout"] = default_connect_timeout

    return create_engine(
        norm_url,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args=connect_args,
    )


def reset_engine() -> None:
    """Reset global engine (used in tests)."""
    global _engine
    _engine = None


def get_engine() -> Engine:
    """Get or initialize the database engine with graceful fallback."""
    global _engine
    if _engine is not None:
        return _engine

    raw_url = get_settings().db_url
    norm_url = normalize_db_url(raw_url)

    if norm_url.startswith("sqlite"):
        _engine = _create_engine_for_url(norm_url)
        SQLModel.metadata.create_all(_engine)
        return _engine

    try:
        eng = _create_engine_for_url(norm_url)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        SQLModel.metadata.create_all(eng)
        _engine = eng
        log.info("Database connected successfully.")
        return _engine
    except Exception as exc:  # noqa: BLE001
        masked = norm_url.split("@")[-1] if "@" in norm_url else norm_url
        log.warning(
            "Configured database (%s) is unreachable (%s); gracefully falling back to local SQLite",
            masked,
            exc,
        )
        fallback_path = ARTIFACTS / "terra_fallback.db"
        try:
            fallback_path.parent.mkdir(parents=True, exist_ok=True)
            fallback_url = f"sqlite:///{fallback_path}"
            _engine = create_engine(fallback_url, connect_args={"check_same_thread": False})
            SQLModel.metadata.create_all(_engine)
        except Exception:  # noqa: BLE001
            _engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
            SQLModel.metadata.create_all(_engine)
        return _engine


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency for database sessions."""
    with Session(get_engine()) as session:
        yield session


def create_db_and_tables() -> None:
    """Initialize database tables. Called at application startup."""
    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    log.info("Database tables created/verified.")


def ping() -> dict[str, Any]:
    """Cheap DB round-trip for keep-warm pingers (never raises)."""
    import time
    t0 = time.perf_counter()
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": str(exc)}


__all__ = [
    "Site",
    "Forecast",
    "Dispatch",
    "DSMEvent",
    "RunRow",
    "AlertRow",
    "get_engine",
    "get_session",
    "create_db_and_tables",
    "ping",
    "reset_engine",
]