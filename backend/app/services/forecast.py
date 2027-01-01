"""
Core forecast generation service with domain logic for energy forecasting.

Provides model inference, horizon handling, and result persistence for
energy production forecasts using Chronos models with statistical fallback.
"""

import asyncio
import logging
import pickle
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Forecast, Site
from app.settings import get_settings

logger = logging.getLogger(__name__)


class ForecastGenerationError(Exception):
    """Exception raised when forecast generation fails."""

    def __init__(self, message: str, site_id: Optional[str] = None, cause: Optional[Exception] = None):
        self.site_id = site_id
        self.cause = cause
        super().__init__(message)


class QualityMetrics:
    """Container for forecast quality validation metrics."""

    def __init__(
        self,
        mape: float,
        rmse: float,
        mae: float,
        coverage_95: float,
        bias: float,
        is_valid: bool,
        warnings: list[str],
    ):
        self.mape = mape
        self.rmse = rmse
        self.mae = mae
        self.coverage_95 = coverage_95
        self.bias = bias
        self.is_valid = is_valid
        self.warnings = warnings

    def to_dict(self) -> dict[str, Any]:
        return {
            "mape": self.mape,
            "rmse": self.rmse,
            "mae": self.mae,
            "coverage_95": self.coverage_95,
            "bias": self.bias,
            "is_valid": self.is_valid,
            "warnings": self.warnings,
        }


class ForecastService:
    """
    Service for generating and managing energy production forecasts.

    Handles Chronos model loading with statistical baseline fallback,
    forecast generation for specified horizons, quality validation,
    and persistence to database.
    """

    def __init__(self, session: AsyncSession):
        self._session = session
        self._settings = get_settings()
        self._model = None
        self._model_metadata: dict[str, Any] = {}
        self._model_loaded = False
        self._model_version: Optional[str] = None
        self._artifacts_path = Path(self._settings.MODEL_ARTIFACTS_PATH or "artifacts/chronos")

    async def _load_chronos_model(self, model_version: Optional[str] = None) -> bool:
        """
        Load Chronos model from artifacts directory.

        Args:
            model_version: Specific model version to load, or latest if None.

        Returns:
            True if model loaded successfully, False if falling back to baseline.
        """
        if self._model_loaded and (model_version is None or model_version == self._model_version):
            return True

        try:
            # Determine model path
            if model_version:
                model_dir = self._artifacts_path / model_version
            else:
                # Find latest version directory
                version_dirs = sorted([d for d in self._artifacts_path.iterdir() if d.is_dir()])
                if not version_dirs:
                    raise FileNotFoundError("No model version directories found")
                model_dir = version_dirs[-1]
                model_version = model_dir.name

            model_path = model_dir / "model.pkl"
            metadata_path = model_dir / "metadata.json"

            if not model_path.exists():
                raise FileNotFoundError(f"Model file not found: {model_path}")

            # Load metadata
            import json
            with open(metadata_path, "r") as f:
                self._model_metadata = json.load(f)

            # Load model (Chronos or compatible pickle)
            with open(model_path, "rb") as f:
                self._model = pickle.load(f)

            self._model_version = model_version
            self._model_loaded = True
            logger.info(f"Loaded Chronos model version: {model_version}")
            return True

        except Exception as e:
            logger.warning(f"Failed to load Chronos model: {e}. Falling back to statistical baseline.")
            self._model = None
            self._model_loaded = False
            self._model_version = "statistical_baseline"
            return False

    async def _generate_statistical_baseline(
        self,
        site: Site,
        horizon_hours: int,
        historical_data: pd.DataFrame,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Generate forecast using statistical baseline (seasonal naive + trend).

        Returns:
            Tuple of (predictions, lower_bounds, upper_bounds) for the horizon.
        """
        # Use last 7 days of data for seasonal pattern
        lookback_hours = min(168, len(historical_data))  # 7 days
        recent_data = historical_data.tail(lookback_hours)["generation_kwh"].values

        # Seasonal naive: repeat last week's pattern
        seasonal_period = 24  # daily seasonality
        n_seasons = max(1, horizon_hours // seasonal_period + 1)
        seasonal_pattern = np.tile(recent_data[-seasonal_period:], n_seasons)[:horizon_hours]

        # Add linear trend from recent data
        if len(recent_data) >= 24:
            x = np.arange(len(recent_data))
            y = recent_data
            trend_coef = np.polyfit(x, y, 1)[0]
            trend = trend_coef * np.arange(len(recent_data), len(recent_data) + horizon_hours)
        else:
            trend = np.zeros(horizon_hours)

        predictions = seasonal_pattern + trend
        predictions = np.maximum(predictions, 0)  # No negative generation

        # Uncertainty bounds (empirical)
        residuals = recent_data - np.roll(recent_data, seasonal_period)
        residuals = residuals[seasonal_period:]  # Remove NaN from roll
        std_residual = np.std(residuals) if len(residuals) > 0 else np.std(recent_data) * 0.15

        # Prediction intervals widen with horizon
        horizon_factor = np.sqrt(np.arange(1, horizon_hours + 1) / seasonal_period)
        margin = 1.96 * std_residual * np.maximum(horizon_factor, 1.0)

        lower_bounds = np.maximum(predictions - margin, 0)
        upper_bounds = predictions + margin

        return predictions, lower_bounds, upper_bounds

    async def _generate_chronos_forecast(
        self,
        site: Site,
        horizon_hours: int,
        historical_data: pd.DataFrame,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Generate forecast using loaded Chronos model.

        Returns:
            Tuple of (predictions, lower_bounds, upper_bounds) for the horizon.
        """
        if self._model is None:
            raise ForecastGenerationError("Chronos model not loaded")

        # Prepare context window (last 168 hours / 7 days)
        context_length = self._model_metadata.get("context_length", 168)
        context_data = historical_data.tail(context_length)["generation_kwh"].values

        if len(context_data) < context_length // 2:
            raise ForecastGenerationError(
                f"Insufficient historical data: {len(context_data)} hours, need at least {context_length // 2}"
            )

        # Pad if necessary
        if len(context_data) < context_length:
            padding = np.full(context_length - len(context_data), context_data[0])
            context_data = np.concatenate([padding, context_data])

        # Run inference (Chronos expects specific format)
        try:
            # Chronos typically uses predict() with context and prediction_length
            forecast_samples = self._model.predict(
                context=context_data,
                prediction_length=horizon_hours,
                num_samples=100,  # For uncertainty quantification
            )

            # forecast_samples shape: (num_samples, prediction_length)
            predictions = np.median(forecast_samples, axis=0)
            lower_bounds = np.percentile(forecast_samples, 2.5, axis=0)
            upper_bounds = np.percentile(forecast_samples, 97.5, axis=0)

            # Ensure non-negative
            predictions = np.maximum(predictions, 0)
            lower_bounds = np.maximum(lower_bounds, 0)
            upper_bounds = np.maximum(upper_bounds, 0)

            return predictions, lower_bounds, upper_bounds

        except Exception as e:
            logger.error(f"Chronos inference failed: {e}")
            raise ForecastGenerationError(f"Model inference failed: {e}") from e

    async def _fetch_historical_data(self, site_id: str, hours: int = 168) -> pd.DataFrame:
        """Fetch historical generation data for a site."""
        from app.db.models import Telemetry

        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        stmt = (
            select(Telemetry)
            .where(Telemetry.site_id == site_id)
            .where(Telemetry.timestamp >= cutoff)
            .order_by(Telemetry.timestamp.asc())
        )
        result = await self._session.execute(stmt)
        telemetry_rows = result.scalars().all()

        if not telemetry_rows:
            return pd.DataFrame(columns=["timestamp", "generation_kwh"])

        data = [
            {"timestamp": row.timestamp, "generation_kwh": row.generation_kwh}
            for row in telemetry_rows
        ]
        df = pd.DataFrame(data)
        df.set_index("timestamp", inplace=True)
        # Resample to hourly frequency, forward fill missing
        df = df.resample("1H").ffill()
        return df.reset_index()

    async def generate_forecast(
        self,
        site_id: str,
        horizon_hours: int = 24,
        model_version: Optional[str] = None,
    ) -> Forecast:
        """
        Generate a new forecast for the specified site and horizon.

        Args:
            site_id: UUID of the site to forecast for.
            horizon_hours: Forecast horizon in hours (1-168).
            model_version: Specific model version to use, or latest if None.

        Returns:
            Persisted Forecast object with predictions and metadata.

        Raises:
            ForecastGenerationError: If forecast generation fails.
        """
        # Validate horizon
        if not 1 <= horizon_hours <= 168:
            raise ForecastGenerationError(
                f"Invalid horizon: {horizon_hours} hours. Must be between 1 and 168."
            )

        # Fetch site
        stmt = select(Site).where(Site.id == site_id)
        result = await self._session.execute(stmt)
        site = result.scalar_one_or_none()

        if site is None:
            raise ForecastGenerationError(f"Site not found: {site_id}", site_id=site_id)

        # Load model (with fallback)
        model_loaded = await self._load_chronos_model(model_version)

        # Fetch historical data
        historical_data = await self._fetch_historical_data(site_id, hours=168)

        if len(historical_data) < 24:
            raise ForecastGenerationError(
                f"Insufficient historical data for site {site_id}: {len(historical_data)} hours",
                site_id=site_id,
            )

        # Generate forecast
        try:
            if model_loaded and self._model is not None:
                predictions, lower_bounds, upper_bounds = await self._generate_chronos_forecast(
                    site, horizon_hours, historical_data
                )
                model_used = f"chronos_{self._model_version}"
            else:
                predictions, lower_bounds, upper_bounds = await self._generate_statistical_baseline(
                    site, horizon_hours, historical_data
                )
                model_used = "statistical_baseline"

        except Exception as e:
            if isinstance(e, ForecastGenerationError):
                raise
            raise ForecastGenerationError(f"Forecast generation failed: {e}", site_id=site_id) from e

        # Create forecast timestamps
        forecast_start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        timestamps = [
            forecast_start + timedelta(hours=i) for i in range(horizon_hours)
        ]

        # Persist forecast
        forecast = Forecast(
            site_id=site_id,
            model_version=model_used,
            horizon_hours=horizon_hours,
            forecast_start=forecast_start,
            timestamps=timestamps,
            predictions=predictions.tolist(),
            lower_bounds=lower_bounds.tolist(),
            upper_bounds=upper_bounds.tolist(),
            metadata={
                "model_version": self._model_version,
                "historical_data_points": len(historical_data),
                "generation_time": datetime.now(timezone.utc).isoformat(),
            },
        )

        self._session.add(forecast)
        await self._session.commit()
        await self._session.refresh(forecast)

        logger.info(
            f"Generated forecast for site {site_id}: "
            f"horizon={horizon_hours}h, model={model_used}, forecast_id={forecast.id}"
        )

        return forecast

    async def get_latest_forecast(self, site_id: str) -> Optional[Forecast]:
        """
        Retrieve the most recent forecast for a site.

        Args:
            site_id: UUID of the site.

        Returns:
            Latest Forecast object, or None if no forecasts exist.
        """
        stmt = (
            select(Forecast)
            .where(Forecast.site_id == site_id)
            .order_by(Forecast.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def validate_forecast_quality(
        self,
        forecast: Forecast,
        actual_data: Optional[pd.DataFrame] = None,
    ) -> QualityMetrics:
        """
        Validate forecast quality against actuals (if available) or internal consistency.

        Args:
            forecast: Forecast object to validate.
            actual_data: Optional DataFrame with actual generation data for comparison.

        Returns:
            QualityMetrics with validation results.
        """
        warnings = []
        predictions = np.array(forecast.predictions)
        lower_bounds = np.array(forecast.lower_bounds)
        upper_bounds = np.array(forecast.upper_bounds)

        # Internal consistency checks
        if np.any(predictions < 0):
            warnings.append("Negative predictions detected")

        if np.any(lower_bounds > predictions) or np.any(upper_bounds < predictions):
            warnings.append("Prediction bounds inconsistent with point forecasts")

        if np.any(upper_bounds - lower_bounds < 0):
            warnings.append("Invalid prediction intervals (upper < lower)")

        # Check for flat forecasts (potential model failure)
        if np.std(predictions) < 0.01 * np.mean(predictions):
            warnings.append("Forecast appears flat (near-zero variance)")

        # If actuals provided, compute accuracy metrics
        if actual_data is not None and len(actual_data) > 0:
            # Align actuals with forecast timestamps
            forecast_times = pd.to_datetime(forecast.timestamps)
            actual_data = actual_data.copy()
            actual_data["timestamp"] = pd.to_datetime(actual_data["timestamp"])

            merged = pd.DataFrame({"timestamp": forecast_times, "predicted": predictions})
            merged = merged.merge(actual_data, on="timestamp", how="inner")

            if len(merged) > 0:
                actuals = merged["generation_kwh"].values
                preds = merged["predicted"].values

                # MAPE
                mask = actuals > 0
                if np.any(mask):
                    mape = np.mean(np.abs((actuals[mask] - preds[mask]) / actuals[mask])) * 100
                else:
                    mape = float("inf")

                # RMSE
                rmse = np.sqrt(np.mean((actuals - preds) ** 2))

                # MAE
                mae = np.mean(np.abs(actuals - preds))

                # Bias
                bias = np.mean(preds - actuals)

                # Coverage (if bounds available)
                if len(lower_bounds) == len(predictions):
                    aligned_lower = lower_bounds[:len(actuals)]
                    aligned_upper = upper_bounds[:len(actuals)]
                    coverage = np.mean((actuals >= aligned_lower) & (actuals <= aligned_upper)) * 100
                else:
                    coverage = 0.0

                is_valid = mape < 50 and rmse < np.mean(actuals)