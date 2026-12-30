import pytest
import pytest_asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Generator, AsyncGenerator, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock
from uuid import uuid4, UUID

import numpy as np
from hypothesis import given, strategies as st, settings, assume, example
from hypothesis.strategies import composite
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker, scoped_session
from sqlalchemy.pool import StaticPool

from backend.core.config import settings as app_settings
from backend.db.base import Base
from backend.db.models.site import Site
from backend.db.models.forecast import Forecast, ForecastValue
from backend.db.models.dispatch import DispatchPlan, DispatchInterval
from backend.db.models.dsm import DSMEvent, DSMEventStatus, DSMProgram
from backend.db.models.asset import Asset, AssetType
from backend.services.forecast_service import ForecastService
from backend.services.dispatch_service import DispatchService
from backend.services.dsm_service import DSMService
from backend.schemas.forecast import ForecastCreate, ForecastValueCreate
from backend.schemas.dispatch import DispatchOptimizationRequest, DispatchConstraint
from backend.schemas.dsm import DSMEventCreate, DSMIncentiveCalculation
from backend.clients.weather_client import WeatherClient, WeatherDataPoint


# ============================================================================
# Test Database Setup
# ============================================================================

@pytest.fixture(scope="session")
def test_engine():
    """Create a test database engine using SQLite in-memory."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)


@pytest.fixture(scope="function")
def db_session(test_engine) -> Generator[Session, None, None]:
    """Create a new database session with transaction rollback for each test."""
    connection = test_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    
    # Enable foreign keys for SQLite
    connection.execute("PRAGMA foreign_keys=ON")
    
    yield session
    
    session.close()
    transaction.rollback()
    connection.close()


# ============================================================================
# Domain Fixtures
# ============================================================================

@pytest.fixture
def sample_site(db_session: Session) -> Site:
    """Create a sample site for testing."""
    site = Site(
        id=uuid4(),
        name="Test Solar Farm",
        latitude=Decimal("37.7749"),
        longitude=Decimal("-122.4194"),
        timezone="America/Los_Angeles",
        capacity_kw=Decimal("5000"),
        ac_capacity_kw=Decimal("4500"),
        dc_capacity_kw=Decimal("5500"),
        tilt=Decimal("25"),
        azimuth=Decimal("180"),
        tracking=True,
        tracking_type="single_axis",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(site)
    db_session.commit()
    db_session.refresh(site)
    return site


@pytest.fixture
def sample_asset(db_session: Session, sample_site: Site) -> Asset:
    """Create a sample battery asset for testing."""
    asset = Asset(
        id=uuid4(),
        site_id=sample_site.id,
        name="Test Battery",
        asset_type=AssetType.BATTERY,
        capacity_kw=Decimal("2000"),
        energy_capacity_kwh=Decimal("8000"),
        min_soc=Decimal("0.1"),
        max_soc=Decimal("0.9"),
        charge_efficiency=Decimal("0.95"),
        discharge_efficiency=Decimal("0.95"),
        max_charge_rate_kw=Decimal("2000"),
        max_discharge_rate_kw=Decimal("2000"),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(asset)
    db_session.commit()
    db_session.refresh(asset)
    return asset


@pytest.fixture
def sample_forecast(db_session: Session, sample_site: Site) -> Forecast:
    """Create a sample forecast with values."""
    forecast = Forecast(
        id=uuid4(),
        site_id=sample_site.id,
        model_version="v1.2.3",
        horizon_hours=48,
        interval_minutes=15,
        status="completed",
        generated_at=datetime.now(timezone.utc),
        valid_from=datetime.now(timezone.utc),
        valid_to=datetime.now(timezone.utc) + timedelta(hours=48),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(forecast)
    db_session.flush()
    
    # Add forecast values
    base_time = forecast.valid_from
    for i in range(192):  # 48 hours * 4 intervals/hour
        value = ForecastValue(
            id=uuid4(),
            forecast_id=forecast.id,
            timestamp=base_time + timedelta(minutes=15 * i),
            predicted_generation_kw=Decimal(str(max(0, 3000 * np.sin(i * np.pi / 96) + np.random.normal(0, 100)))),
            confidence_lower=Decimal(str(max(0, 2800 * np.sin(i * np.pi / 96) - 200))),
            confidence_upper=Decimal(str(min(5000, 3200 * np.sin(i * np.pi / 96) + 200))),
            created_at=datetime.now(timezone.utc),
        )
        db_session.add(value)
    
    db_session.commit()
    db_session.refresh(forecast)
    return forecast


@pytest.fixture
def mock_weather_client() -> AsyncMock:
    """Create a mock weather client."""
    client = AsyncMock(spec=WeatherClient)
    
    # Mock get_forecast to return realistic weather data
    async def mock_get_forecast(lat: float, lon: float, hours: int) -> List[WeatherDataPoint]:
        base_time = datetime.now(timezone.utc)
        return [
            WeatherDataPoint(
                timestamp=base_time + timedelta(hours=i),
                temperature_c=20 + 5 * np.sin(i * np.pi / 12),
                cloud_cover=max(0, min(1, 0.3 + 0.2 * np.sin(i * np.pi / 6))),
                irradiance_wm2=max(0, 800 * np.sin(i * np.pi / 12)),
                wind_speed_ms=5 + 2 * np.sin(i * np.pi / 24),
                humidity=0.6,
                pressure_hpa=1013,
            )
            for i in range(hours)
        ]
    
    client.get_forecast.side_effect = mock_get_forecast
    client.get_historical.return_value = []
    return client


@pytest.fixture
def sample_dsm_program(db_session: Session) -> DSMProgram:
    """Create a sample DSM program."""
    program = DSMProgram(
        id=uuid4(),
        name="Peak Shaving Program",
        description="Reduce load during peak hours",
        incentive_rate_per_kwh=Decimal("0.15"),
        max_event_duration_hours=4,
        min_event_duration_hours=1,
        max_events_per_month=10,
        advance_notice_hours=2,
        is_active=True,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(program)
    db_session.commit()
    db_session.refresh(program)
    return program


# ============================================================================
# Hypothesis Strategies for Property-Based Testing
# ============================================================================

@composite
def forecast_horizon_strategy(draw) -> int:
    """Generate valid forecast horizons (1-168 hours)."""
    return draw(st.integers(min_value=1, max_value=168))


@composite
def capacity_kw_strategy(draw) -> Decimal:
    """Generate valid capacity values."""
    return Decimal(str(draw(st.floats(min_value=0.1, max_value=100000, allow_nan=False, allow_infinity=False))))


@composite
def generation_kw_strategy(draw, capacity: Decimal) -> Decimal:
    """Generate generation values within capacity bounds."""
    max_val = float(capacity) * 1.2  # Allow slight overgeneration
    return Decimal(str(draw(st.floats(min_value=0, max_value=max_val, allow_nan=False, allow_infinity=False))))


@composite
def soc_strategy(draw) -> Decimal:
    """Generate valid state of charge values (0-1)."""
    return Decimal(str(draw(st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False))))


@composite
def price_strategy(draw) -> Decimal:
    """Generate valid energy prices."""
    return Decimal(str(draw(st.floats(min_value=-500, max_value=2000, allow_nan=False, allow_infinity=False))))


@composite
def datetime_range_strategy(draw) -> tuple[datetime, datetime]:
    """Generate valid datetime ranges."""
    start = draw(st.datetimes(
        min_value=datetime(2020, 1, 1, tzinfo=timezone.utc),
        max_value=datetime(2030, 12, 31, tzinfo=timezone.utc),
    ))
    end = start + timedelta(hours=draw(st.integers(min_value=1, max_value=168)))
    return (start, end)


# ============================================================================
# TestForecastService
# ============================================================================

class TestForecastService:
    """Test suite for ForecastService."""
    
    @pytest.fixture
    def forecast_service(self, db_session: Session, mock_weather_client: AsyncMock) -> ForecastService:
        """Create ForecastService instance with mocked dependencies."""
        with patch("backend.services.forecast_service.WeatherClient", return_value=mock_weather_client):
            service = ForecastService(db_session)
            service.weather_client = mock_weather_client
            return service
    
    @pytest.mark.asyncio
    async def test_generate_forecast(
        self,
        forecast_service: ForecastService,
        sample_site: Site,
        db_session: Session,
    ):
        """Test forecast generation for a site."""
        # Act
        forecast = await forecast_service.generate_forecast(
            site_id=sample_site.id,
            horizon_hours=48,
            model_version="v1.2.3",
        )
        
        # Assert
        assert forecast is not None
        assert forecast.site_id == sample_site.id
        assert forecast.horizon_hours == 48
        assert forecast.model_version == "v1.2.3"
        assert forecast.status == "completed"
        assert forecast.valid_from is not None
        assert forecast.valid_to is not None
        assert (forecast.valid_to - forecast.valid_from).total_seconds() == 48 * 3600
        
        # Verify forecast values exist
        values = db_session.query(ForecastValue).filter(
            ForecastValue.forecast_id == forecast.id
        ).all()
        assert len(values) == 192  # 48 hours * 4 intervals/hour
        
        # Verify values are within reasonable bounds
        for value in values:
            assert value.predicted_generation_kw >= 0
            assert value.predicted_generation_kw <= sample_site.capacity_kw * Decimal("1.2")
            assert value.confidence_lower <= value.predicted_generation_kw
            assert value.confidence_upper >= value.predicted_generation_kw
    
    @pytest.mark.asyncio
    async def test_generate_forecast_zero_capacity_site(
        self,
        forecast_service: ForecastService,
        db_session: Session,
    ):
        """Test forecast generation for site with zero capacity."""
        # Arrange
        site = Site(
            id=uuid4(),
            name="Zero Capacity Site",
            latitude=Decimal("0"),
            longitude=Decimal("0"),
            timezone="UTC",
            capacity_kw=Decimal("0"),
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db_session.add(site)
        db_session.commit()
        
        # Act
        forecast = await forecast_service.generate_forecast(
            site_id=site.id,
            horizon_hours=24,
        )
        
        # Assert
        assert forecast is not None
        values = db_session.query(ForecastValue).filter(
            ForecastValue.forecast_id == forecast.id
        ).all()
        for value in values:
            assert value.predicted_generation_kw == 0
    
    @pytest.mark.asyncio
    async def test_confidence_intervals(
        self,
        forecast_service: ForecastService,
        sample_site: Site,
        db_session: Session,
    ):
        """Test that confidence intervals are properly calculated."""
        # Act
        forecast = await forecast_service.generate_forecast(
            site_id=sample_site.id,
            horizon_hours=24,
        )
        
        # Assert
        values = db_session.query(ForecastValue).filter(
            ForecastValue.forecast_id == forecast.id
        ).all()
        
        for value in values:
            # Confidence intervals should be ordered correctly
            assert value.confidence_lower <= value.predicted_generation_kw
            assert value.confidence_upper >= value.predicted_generation_kw
            
            # Interval width should be reasonable (not too wide, not negative)
            interval_width = value.confidence_upper - value.confidence_lower
            assert interval_width >= 0
            assert interval_width <= sample_site.capacity_kw * Decimal("0.5")
    
    @pytest.mark.asyncio
    async def test_model_versioning(
        self,
        forecast_service: ForecastService,
        sample_site: Site,
        db_session: Session,
    ):
        """Test that model version is tracked correctly."""
        # Act - generate forecasts with different versions
        forecast_v1 = await forecast_service.generate_forecast(
            site_id=sample_site.id,
            horizon_hours=24,
            model_version="v1.0.0",
        )
        
        forecast_v2 = await forecast_service.generate_forecast(
            site_id=sample_site.id,
            horizon_hours=24,
            model_version="v2.0.0",
        )
        
        # Assert
        assert forecast_v1.model_version == "v1.0.0"
        assert forecast_v2.model_version == "v2.0.0"
        assert forecast_v1.id != forecast_v2.id
        
        # Verify both exist in database
        db_forecasts = db_session.query(Forecast).filter(
            Forecast.site_id == sample_site.id
        ).all()
        assert len(db_forecasts) == 2
        versions = {f.model_version for f in db_forecasts}
        assert versions == {"v1.0.0", "v2.0.0"}
    
    @pytest.mark.asyncio
    @pytest.mark.parametrize("horizon_hours", [1, 6, 24, 48, 72, 168])
    async def test_forecast_horizon_boundaries(
        self,
        forecast_service: ForecastService,
        sample_site: Site,
        db_session: Session,
        horizon_hours: int,
    ):
        """Test forecast generation at various horizon boundaries."""
        forecast = await forecast_service.generate_forecast(
            site_id=sample_site.id,
            horizon_hours=horizon_hours,
        )
        
        assert forecast.horizon_hours == horizon_hours
        expected_intervals = horizon_hours * 4  # 15-min intervals
        values = db_session.query(ForecastValue).filter(
            ForecastValue.forecast_id == forecast.id
        ).all()
        assert len(values) == expected_intervals
    
    @pytest.mark.asyncio
    async def test_generate_forecast_negative_generation_clamped(
        self,
        forecast_service: ForecastService,
        sample_site: Site,
        db_session: Session,
        mock_weather_client: AsyncMock,
    ):
        """Test that negative generation predictions are clamped to zero."""
        # Arrange - mock weather to produce negative predictions
        async def mock_negative_forecast(lat, lon, hours):
            base_time = datetime.now(timezone.utc)
            return [
                WeatherDataPoint(
                    timestamp=base_time + timedelta(hours=i),
                    temperature_c=20,
                    cloud_cover=1.0,  # Full cloud