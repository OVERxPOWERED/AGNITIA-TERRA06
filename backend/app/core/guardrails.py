from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import ConfigurationError


class GuardrailsConfig(BaseSettings):
    """Environment guardrails and feature flag configuration with runtime validation."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    scheduler_enabled: bool = Field(
        default=True,
        description="Enable background scheduler for periodic tasks",
    )
    monitor_enabled: bool = Field(
        default=True,
        description="Enable system monitoring and health checks",
    )
    whatsapp_enabled: bool = Field(
        default=False,
        description="Enable WhatsApp notification integration",
    )
    forecast_horizon_hours: int = Field(
        default=24,
        ge=1,
        le=168,
        description="Maximum forecast horizon in hours (1-168)",
    )
    max_sites_per_request: int = Field(
        default=50,
        ge=1,
        le=100,
        description="Maximum number of sites allowed per API request",
    )
    cache_ttl_seconds: int = Field(
        default=300,
        ge=60,
        description="Cache TTL in seconds (minimum 60)",
    )
    db_pool_size: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Database connection pool size",
    )
    db_max_overflow: int = Field(
        default=20,
        ge=0,
        le=100,
        description="Database connection pool max overflow",
    )
    rate_limit_requests: int = Field(
        default=100,
        ge=1,
        le=10000,
        description="Rate limit requests per window",
    )
    rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        description="Rate limit window in seconds",
    )
    log_level: str = Field(
        default="INFO",
        description="Application log level",
    )
    environment: str = Field(
        default="development",
        description="Runtime environment",
    )

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper_v = v.upper()
        if upper_v not in valid_levels:
            raise ValueError(f"log_level must be one of {valid_levels}")
        return upper_v

    @field_validator("environment")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        valid_envs = {"development", "staging", "production", "test"}
        lower_v = v.lower()
        if lower_v not in valid_envs:
            raise ValueError(f"environment must be one of {valid_envs}")
        return lower_v

    @model_validator(mode="after")
    def validate_cross_field_constraints(self) -> "GuardrailsConfig":
        forecast_seconds = self.forecast_horizon_hours * 3600
        if self.cache_ttl_seconds > forecast_seconds:
            raise ValueError(
                f"cache_ttl_seconds ({self.cache_ttl_seconds}) cannot exceed "
                f"forecast_horizon_hours in seconds ({forecast_seconds})"
            )

        if self.environment == "production":
            if self.log_level == "DEBUG":
                raise ValueError("DEBUG log level not allowed in production")
            if self.db_pool_size < 5:
                raise ValueError("db_pool_size must be at least 5 in production")

        return self

    def is_feature_enabled(self, feature: str) -> bool:
        """Check if a feature flag is enabled."""
        feature_map = {
            "scheduler": self.scheduler_enabled,
            "monitor": self.monitor_enabled,
            "whatsapp": self.whatsapp_enabled,
        }
        return feature_map.get(feature, False)


@lru_cache(maxsize=1)
def get_guardrails() -> GuardrailsConfig:
    """Singleton accessor for guardrails configuration."""
    return GuardrailsConfig()


def validate_environment() -> None:
    """
    Validate critical environment variables at startup.
    Raises ConfigurationError if required variables are missing or invalid.
    """
    guardrails = get_guardrails()

    required_vars = {
        "DATABASE_URL": "Database connection string",
        "SECRET_KEY": "Application secret key for JWT signing",
    }

    missing = []
    for var, description in required_vars.items():
        import os
        if not os.getenv(var):
            missing.append(f"{var} ({description})")

    if missing:
        raise ConfigurationError(
            f"Missing required environment variables: {', '.join(missing)}"
        )

    if guardrails.environment == "production":
        if len(os.getenv("SECRET_KEY", "")) < 32:
            raise ConfigurationError(
                "SECRET_KEY must be at least 32 characters in production"
            )

        if "sqlite" in os.getenv("DATABASE_URL", "").lower():
            raise ConfigurationError("SQLite not supported in production")


def get_settings() -> GuardrailsConfig:
    """Wire guardrails into app.settings.get_settings() compatibility layer."""
    return get_guardrails()