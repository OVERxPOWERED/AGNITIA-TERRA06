from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from terra.config import load_config
from terra.data.openmeteo import ATTRIBUTION, OpenMeteoClient

from app.db import models as db
from app.db.session import get_db
from app.schemas.api import Health, SiteInfo
from app.services import runs, scheduler
from app.settings import get_settings

router = APIRouter(tags=["meta"])


class ComponentHealth(BaseModel):
    status: str = Field(..., pattern="^(healthy|degraded|unhealthy|not_configured)$")
    latency_ms: float | None = None
    details: dict[str, Any] | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    status: str = Field(..., pattern="^(healthy|degraded|unhealthy)$")
    components: dict[str, ComponentHealth]
    timestamp: datetime
    version: str


class HealthCheckService:
    DB_SLA_MS = 100.0
    CACHE_SLA_MS = 50.0
    SCHEDULER_MAX_AGE_SECONDS = 3600  # 1 hour

    def __init__(
        self,
        db_session: Session,
        redis_client: Any | None = None,
        scheduler_instance: Any | None = None,
        weather_client: OpenMeteoClient | None = None,
    ):
        self.db = db_session
        self.redis = redis_client
        self.scheduler = scheduler_instance
        self.weather = weather_client

    def check_database(self) -> ComponentHealth:
        start = time.perf_counter()
        try:
            result = self.db.execute(text("SELECT 1")).scalar()
            latency = (time.perf_counter() - start) * 1000
            if result == 1:
                status = "healthy" if latency < self.DB_SLA_MS else "degraded"
                return ComponentHealth(
                    status=status,
                    latency_ms=round(latency, 2),
                    details={"query": "SELECT 1", "sla_ms": self.DB_SLA_MS},
                )
            return ComponentHealth(
                status="unhealthy",
                latency_ms=round(latency, 2),
                error="Unexpected result from SELECT 1",
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return ComponentHealth(
                status="unhealthy",
                latency_ms=round(latency, 2),
                error=str(e),
            )

    def check_cache(self) -> ComponentHealth:
        if self.redis is None:
            return ComponentHealth(status="not_configured", details={"reason": "Redis client not configured"})
        start = time.perf_counter()
        try:
            pong = self.redis.ping()
            latency = (time.perf_counter() - start) * 1000
            if pong:
                status = "healthy" if latency < self.CACHE_SLA_MS else "degraded"
                return ComponentHealth(
                    status=status,
                    latency_ms=round(latency, 2),
                    details={"command": "PING", "sla_ms": self.CACHE_SLA_MS},
                )
            return ComponentHealth(
                status="unhealthy",
                latency_ms=round(latency, 2),
                error="Redis PING returned False",
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return ComponentHealth(
                status="unhealthy",
                latency_ms=round(latency, 2),
                error=str(e),
            )

    def check_scheduler(self) -> ComponentHealth:
        if self.scheduler is None:
            return ComponentHealth(status="not_configured", details={"reason": "Scheduler not configured"})
        try:
            jobs = self.scheduler.get_jobs()
            forecast_job = next((j for j in jobs if j.id == "forecast_job"), None)
            if forecast_job is None:
                return ComponentHealth(
                    status="unhealthy",
                    error="ForecastJob not found in scheduler",
                )
            last_run = forecast_job.last_run_time
            if last_run is None:
                return ComponentHealth(
                    status="degraded",
                    details={"reason": "ForecastJob has never run"},
                )
            age = (datetime.now(timezone.utc) - last_run).total_seconds()
            if age > self.SCHEDULER_MAX_AGE_SECONDS:
                return ComponentHealth(
                    status="degraded",
                    details={
                        "last_run_utc": last_run.isoformat(),
                        "age_seconds": age,
                        "max_age_seconds": self.SCHEDULER_MAX_AGE_SECONDS,
                    },
                )
            return ComponentHealth(
                status="healthy",
                details={
                    "last_run_utc": last_run.isoformat(),
                    "age_seconds": age,
                },
            )
        except Exception as e:
            return ComponentHealth(status="unhealthy", error=str(e))

    def check_external_services(self) -> ComponentHealth:
        if self.weather is None:
            return ComponentHealth(status="not_configured", details={"reason": "Weather client not configured"})
        start = time.perf_counter()
        try:
            # Lightweight HEAD request to Open-Meteo API base URL
            response = httpx.head("https://api.open-meteo.com/v1/forecast", timeout=5.0)
            latency = (time.perf_counter() - start) * 1000
            if response.is_success:
                return ComponentHealth(
                    status="healthy",
                    latency_ms=round(latency, 2),
                    details={"endpoint": "api.open-meteo.com", "status_code": response.status_code},
                )
            return ComponentHealth(
                status="degraded" if response.status_code < 500 else "unhealthy",
                latency_ms=round(latency, 2),
                details={"endpoint": "api.open-meteo.com", "status_code": response.status_code},
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return ComponentHealth(
                status="unhealthy",
                latency_ms=round(latency, 2),
                error=str(e),
            )

    def run_all_checks(self) -> dict[str, ComponentHealth]:
        return {
            "database": self.check_database(),
            "cache": self.check_cache(),
            "scheduler": self.check_scheduler(),
            "external_apis": self.check_external_services(),
        }

    def compute_overall_status(self, components: dict[str, ComponentHealth]) -> str:
        statuses = [c.status for c in components.values() if c.status != "not_configured"]
        if not statuses:
            return "healthy"
        if "unhealthy" in statuses:
            return "unhealthy"
        if "degraded" in statuses:
            return "degraded"
        return "healthy"


def get_health_service(db: Session = Depends(get_db)) -> HealthCheck