import re
from typing import Any, Dict, Tuple, Optional, Callable
from functools import wraps

from pydantic import BaseModel, field_validator, model_validator, ValidationError as PydanticValidationError
from fastapi import HTTPException, Depends, Request
from fastapi.responses import JSONResponse

from app.core.config import get_settings


class ValidationError(Exception):
    """Custom validation exception with structured error details."""
    
    def __init__(self, message: str, field: str = "", code: str = "VALIDATION_ERROR", details: Optional[Dict] = None):
        self.message = message
        self.field = field
        self.code = code
        self.details = details or {}
        super().__init__(message)


class ValidationConfig:
    """Configuration for validation limits loaded from settings."""
    
    def __init__(
        self,
        min_horizon_hours: int = 1,
        max_horizon_hours: int = 168,
        min_latitude: float = -90.0,
        max_latitude: float = 90.0,
        min_longitude: float = -180.0,
        max_longitude: float = 180.0,
        max_site_id_length: int = 64,
        max_dispatch_param_keys: int = 50,
        max_dispatch_param_value_length: int = 1024,
    ):
        self.min_horizon_hours = min_horizon_hours
        self.max_horizon_hours = max_horizon_hours
        self.min_latitude = min_latitude
        self.max_latitude = max_latitude
        self.min_longitude = min_longitude
        self.max_longitude = max_longitude
        self.max_site_id_length = max_site_id_length
        self.max_dispatch_param_keys = max_dispatch_param_keys
        self.max_dispatch_param_value_length = max_dispatch_param_value_length
    
    @classmethod
    def from_settings(cls) -> "ValidationConfig":
        """Create config from application settings with graceful fallbacks."""
        settings = get_settings()
        return cls(
            min_horizon_hours=getattr(settings, "MIN_HORIZON_HOURS", 1),
            max_horizon_hours=getattr(settings, "MAX_HORIZON_HOURS", 168),
            min_latitude=getattr(settings, "MIN_LATITUDE", -90.0),
            max_latitude=getattr(settings, "MAX_LATITUDE", 90.0),
            min_longitude=getattr(settings, "MIN_LONGITUDE", -180.0),
            max_longitude=getattr(settings, "MAX_LONGITUDE", 180.0),
            max_site_id_length=getattr(settings, "MAX_SITE_ID_LENGTH", 64),
            max_dispatch_param_keys=getattr(settings, "MAX_DISPATCH_PARAM_KEYS", 50),
            max_dispatch_param_value_length=getattr(settings, "MAX_DISPATCH_PARAM_VALUE_LENGTH", 1024),
        )


# Pre-compiled regex patterns for performance
SQL_INJECTION_PATTERNS = [
    re.compile(r"(\b(SELECT|INSERT|UPDATE|DELETE|DROP|UNION|ALTER|CREATE|EXEC|EXECUTE)\b)", re.IGNORECASE),
    re.compile(r"(--|;|/\*|\*/|@@|@|CHAR\(|NCHAR\(|VARCHAR\(|NVARCHAR\(|ALTER TABLE|DROP TABLE)", re.IGNORECASE),
    re.compile(r"(\b(OR|AND)\s+\d+\s*=\s*\d+)", re.IGNORECASE),
    re.compile(r"(\b(WAITFOR|DELAY|BENCHMARK|SLEEP)\s*\()", re.IGNORECASE),
]

XSS_PATTERNS = [
    re.compile(r"<script[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"on\w+\s*=", re.IGNORECASE),
    re.compile(r"<iframe[^>]*>", re.IGNORECASE),
    re.compile(r"<object[^>]*>", re.IGNORECASE),
    re.compile(r"<embed[^>]*>", re.IGNORECASE),
]

SITE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_\-\.]{1,64}$")
DISPATCH_KEY_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")


class ValidationService:
    """Centralized validation and sanitization service."""
    
    def __init__(self, config: Optional[ValidationConfig] = None):
        self.config = config or ValidationConfig.from_settings()
    
    def _check_sql_injection(self, value: str, field_name: str) -> None:
        """Check for SQL injection patterns in string value."""
        for pattern in SQL_INJECTION_PATTERNS:
            if pattern.search(value):
                raise ValidationError(
                    f"Potential SQL injection detected in {field_name}",
                    field=field_name,
                    code="SQL_INJECTION_DETECTED",
                    details={"pattern": pattern.pattern}
                )
    
    def _check_xss(self, value: str, field_name: str) -> None:
        """Check for XSS patterns in string value."""
        for pattern in XSS_PATTERNS:
            if pattern.search(value):
                raise ValidationError(
                    f"Potential XSS detected in {field_name}",
                    field=field_name,
                    code="XSS_DETECTED",
                    details={"pattern": pattern.pattern}
                )
    
    def sanitize_site_id(self, site_id: str) -> str:
        """
        Sanitize and validate site ID.
        
        Args:
            site_id: Raw site identifier string
            
        Returns:
            Sanitized site ID
            
        Raises:
            ValidationError: If site_id is invalid or contains malicious patterns
        """
        if not isinstance(site_id, str):
            raise ValidationError(
                "Site ID must be a string",
                field="site_id",
                code="INVALID_TYPE"
            )
        
        # Strip whitespace
        sanitized = site_id.strip()
        
        if not sanitized:
            raise ValidationError(
                "Site ID cannot be empty",
                field="site_id",
                code="EMPTY_VALUE"
            )
        
        # Length check
        if len(sanitized) > self.config.max_site_id_length:
            raise ValidationError(
                f"Site ID exceeds maximum length of {self.config.max_site_id_length}",
                field="site_id",
                code="LENGTH_EXCEEDED",
                details={"max_length": self.config.max_site_id_length, "actual_length": len(sanitized)}
            )
        
        # Pattern validation
        if not SITE_ID_PATTERN.match(sanitized):
            raise ValidationError(
                "Site ID contains invalid characters. Only alphanumeric, underscore, hyphen, and dot allowed.",
                field="site_id",
                code="INVALID_FORMAT"
            )
        
        # Security checks
        self._check_sql_injection(sanitized, "site_id")
        self._check_xss(sanitized, "site_id")
        
        return sanitized
    
    def validate_horizon_hours(self, hours: int) -> int:
        """
        Validate forecast horizon hours.
        
        Args:
            hours: Horizon in hours
            
        Returns:
            Validated hours value
            
        Raises:
            ValidationError: If hours is out of bounds
        """
        if not isinstance(hours, int):
            try:
                hours = int(hours)
            except (ValueError, TypeError):
                raise ValidationError(
                    "Horizon hours must be an integer",
                    field="horizon_hours",
                    code="INVALID_TYPE"
                )
        
        if hours < self.config.min_horizon_hours:
            raise ValidationError(
                f"Horizon hours must be at least {self.config.min_horizon_hours}",
                field="horizon_hours",
                code="BELOW_MINIMUM",
                details={"min": self.config.min_horizon_hours, "value": hours}
            )
        
        if hours > self.config.max_horizon_hours:
            raise ValidationError(
                f"Horizon hours cannot exceed {self.config.max_horizon_hours}",
                field="horizon_hours",
                code="ABOVE_MAXIMUM",
                details={"max": self.config.max_horizon_hours, "value": hours}
            )
        
        return hours
    
    def validate_coordinates(self, lat: float, lon: float) -> Tuple[float, float]:
        """
        Validate latitude and longitude coordinates.
        
        Args:
            lat: Latitude in decimal degrees
            lon: Longitude in decimal degrees
            
        Returns:
            Tuple of (latitude, longitude)
            
        Raises:
            ValidationError: If coordinates are out of valid bounds
        """
        # Type conversion
        try:
            lat = float(lat)
            lon = float(lon)
        except (ValueError, TypeError):
            raise ValidationError(
                "Coordinates must be valid numbers",
                field="coordinates",
                code="INVALID_TYPE"
            )
        
        # Latitude bounds
        if lat < self.config.min_latitude or lat > self.config.max_latitude:
            raise ValidationError(
                f"Latitude must be between {self.config.min_latitude} and {self.config.max_latitude}",
                field="latitude",
                code="OUT_OF_BOUNDS",
                details={"min": self.config.min_latitude, "max": self.config.max_latitude, "value": lat}
            )
        
        # Longitude bounds
        if lon < self.config.min_longitude or lon > self.config.max_longitude:
            raise ValidationError(
                f"Longitude must be between {self.config.min_longitude} and {self.config.max_longitude}",
                field="longitude",
                code="OUT_OF_BOUNDS",
                details={"min": self.config.min_longitude, "max": self.config.max_longitude, "value": lon}
            )
        
        # Check for NaN or infinity
        if not (lat == lat and lon == lon):  # NaN check
            raise ValidationError(
                "Coordinates cannot be NaN",
                field="coordinates",
                code="INVALID_VALUE"
            )
        
        if abs(lat) == float('inf') or abs(lon) == float('inf'):
            raise ValidationError(
                "Coordinates cannot be infinite",
                field="coordinates",
                code="INVALID_VALUE"
            )
        
        return (lat, lon)
    
    def sanitize_dispatch_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Sanitize dispatch parameters dictionary.
        
        Args:
            params: Raw dispatch parameters
            
        Returns:
            Sanitized parameters dictionary
            
        Raises:
            ValidationError: If parameters are invalid or contain malicious content
        """
        if not isinstance(params, dict):
            raise ValidationError(
                "Dispatch parameters must be a dictionary",
                field="dispatch_params",
                code="INVALID_TYPE"
            )
        
        # Key count limit
        if len(params) > self.config.max_dispatch_param_keys:
            raise ValidationError(
                f"Too many dispatch parameters. Maximum allowed: {self.config.max_dispatch_param_keys}",
                field="dispatch_params",
                code="TOO_MANY_KEYS",
                details={"max_keys": self.config.max_dispatch_param_keys, "actual_keys": len(params)}
            )
        
        sanitized = {}
        
        for key, value in params.items():
            # Validate key format
            if not isinstance(key, str):
                raise ValidationError(
                    "All parameter keys must be strings",
                    field="dispatch_params",
                    code="INVALID_KEY_TYPE"
                )
            
            if not DISPATCH_KEY_PATTERN.match(key):
                raise ValidationError(
                    f"Invalid parameter key format: '{key}'. Keys must start with letter and contain only alphanumeric/underscore.",
                    field="dispatch_params",
                    code="INVALID_KEY_FORMAT"
                )
            
            # Security checks on key
            self._check_sql_injection(key, f"dispatch_params.{key}")
            self._check_xss(key, f"dispatch_params.{key}")
            
            # Sanitize value based on type
            sanitized_value = self._sanitize_value(value, f"dispatch_params.{key}")
            sanitized[key] = sanitized_value
        
        return sanitized
    
    def _sanitize_value(self, value: Any, field_path: str) -> Any:
        """Recursively sanitize a value based on its type."""
        if value is None:
            return None
        
        if isinstance(value, str):
            sanitized = value.strip()
            
            # Length check
            if len(sanitized) > self.config.max_dispatch_param_value_length:
                raise ValidationError(
                    f"Parameter value exceeds maximum length of {self.config.max_dispatch_param_value_length}",
                    field=field_path,
                    code="VALUE_TOO_LONG",
                    details={"max_length": self.config.max_dispatch_param_value_length, "actual_length": len(sanitized)}
                )
            
            # Security checks
            self._check_sql_injection(sanitized, field_path)
            self._check_xss(sanitized, field_path)
            
            return sanitized
        
        elif isinstance(value, (int, float, bool)):
            # Numeric and boolean values are safe
            return value
        
        elif isinstance(value, list):
            # Recursively sanitize list items
            return [self._sanitize_value(item, f"{field_path}[]") for item in value]
        
        elif isinstance(value, dict):
            # Recursively sanitize nested dict (with depth limit)
            if len(value) > 20:  # Reasonable nested object limit
                raise ValidationError(
                    "Nested parameter object has too many keys",
                    field=field_path,
                    code="NESTED_TOO_DEEP"
                )
            return {k: self._sanitize_value(v, f"{field_path}.{k}") for k, v in value.items()}
        
        else:
            # Convert other types to string and sanitize
            return self._sanitize_value(str(value), field_path)


# Pydantic models for request validation
class SiteIdModel(BaseModel):
    """Pydantic model for site ID validation."""
    site_id: str
    
    @field_validator("site_id")
    @classmethod
    def validate_site_id(cls, v: str) -> str:
        service = ValidationService()
        return service.sanitize_site_id(v)


class HorizonHoursModel(BaseModel):
    """Pydantic model for horizon hours validation."""
    horizon_hours: int
    
    @field_validator("horizon_hours")
    @classmethod
    def validate_horizon(cls, v: int) -> int:
        service = ValidationService()
        return service.validate_horizon_hours(v)


class CoordinatesModel(BaseModel):
    """Pydantic model for coordinate validation."""
    latitude: float
    longitude: float
    
    @model_validator(mode="after")
    def validate_coords(self) -> "CoordinatesModel":
        service = ValidationService()
        lat, lon = service.validate_coordinates(self.latitude, self.longitude)
        self.latitude = lat
        self.longitude = lon
        return self


class DispatchParamsModel(BaseModel):
    """Pydantic model for dispatch parameters validation."""
    params: Dict[str, Any]
    
    @field_validator("params")
    @classmethod
    def validate_params(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        service = ValidationService()
        return service.sanitize_dispatch_params(v)


# FastAPI dependency injection helpers
def get_validation_service() -> ValidationService:
    """FastAPI dependency to get ValidationService instance."""
    return ValidationService()


def validate_site_id(site_id: str, service: ValidationService = Depends(get_validation_service)) -> str:
    """FastAPI dependency for site ID validation."""
    return service.sanitize_site_id(site_id)


def validate_horizon(horizon_hours: int, service: ValidationService = Depends(get_validation_service)) -> int:
    """FastAPI dependency for horizon hours validation."""
    return service.validate_horizon_hours(horizon_hours)


def validate_coords(
    latitude: float, 
    longitude: float, 
    service: ValidationService = Depends(get_validation_service)
) -> Tuple[float, float]:
    """FastAPI dependency for coordinate validation."""
    return service.validate_coordinates(latitude, longitude)


def validate_dispatch_params(
    params: Dict[str, Any], 
    service: ValidationService = Depends(get_validation_service)
) -> Dict[str, Any]:
    """FastAPI dependency for dispatch parameters validation."""
    return service.sanitize_dispatch_params(params)


# Decorator for automatic request validation
def validate_request(
    site_id_param: str = "site_id",
    horizon_param: str = "horizon_hours",
    lat_param: str = "latitude",
    lon_param: str = "longitude",
    params_param: str = "dispatch_params"
):
    """
    Decorator