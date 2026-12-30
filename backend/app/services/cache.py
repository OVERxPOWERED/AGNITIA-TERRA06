import asyncio
import functools
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, TypeVar, Union
from contextlib import asynccontextmanager

import redis.asyncio as redis
from redis.exceptions import RedisError

from app.config import get_settings
from app.models.forecast import ForecastData
from app.models.dispatch import DispatchPlan
from app.services.telemetry import get_telemetry_client, MetricType

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass
class CacheConfig:
    redis_url: str = "redis://localhost:6379/0"
    default_ttl: int = 300
    max_lru_size: int = 1000
    connection_pool_size: int = 10
    socket_timeout: float = 5.0
    socket_connect_timeout: float = 5.0
    retry_on_timeout: bool = True
    health_check_interval: int = 30
    namespace: str = "terra"


@dataclass
class CacheMetrics:
    hits: int = 0
    misses: int = 0
    errors: int = 0
    sets: int = 0
    invalidations: int = 0
    warmups: int = 0
    fallback_activations: int = 0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def record_hit(self) -> None:
        async with self._lock:
            self.hits += 1

    async def record_miss(self) -> None:
        async with self._lock:
            self.misses += 1

    async def record_error(self) -> None:
        async with self._lock:
            self.errors += 1

    async def record_set(self) -> None:
        async with self._lock:
            self.sets += 1

    async def record_invalidation(self) -> None:
        async with self._lock:
            self.invalidations += 1

    async def record_warmup(self) -> None:
        async with self._lock:
            self.warmups += 1

    async def record_fallback(self) -> None:
        async with self._lock:
            self.fallback_activations += 1

    async def get_stats(self) -> Dict[str, int]:
        async with self._lock:
            total = self.hits + self.misses
            hit_rate = (self.hits / total * 100) if total > 0 else 0.0
            return {
                "hits": self.hits,
                "misses": self.misses,
                "errors": self.errors,
                "sets": self.sets,
                "invalidations": self.invalidations,
                "warmups": self.warmups,
                "fallback_activations": self.fallback_activations,
                "hit_rate_percent": round(hit_rate, 2),
            }


class LRUCache:
    def __init__(self, maxsize: int = 1000):
        self._cache: Dict[str, tuple[Any, float]] = {}
        self._maxsize = maxsize
        self._access_order: List[str] = []
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Optional[Any]:
        async with self._lock:
            if key in self._cache:
                value, expiry = self._cache[key]
                if time.time() < expiry:
                    self._access_order.remove(key)
                    self._access_order.append(key)
                    return value
                else:
                    del self._cache[key]
                    self._access_order.remove(key)
            return None

    async def set(self, key: str, value: Any, ttl: int) -> None:
        async with self._lock:
            if key in self._cache:
                self._access_order.remove(key)
            elif len(self._cache) >= self._maxsize:
                oldest = self._access_order.pop(0)
                del self._cache[oldest]

            expiry = time.time() + ttl
            self._cache[key] = (value, expiry)
            self._access_order.append(key)

    async def delete(self, key: str) -> bool:
        async with self._lock:
            if key in self._cache:
                del self._cache[key]
                self._access_order.remove(key)
                return True
            return False

    async def clear_pattern(self, pattern: str) -> int:
        import fnmatch
        async with self._lock:
            keys_to_delete = [k for k in self._cache.keys() if fnmatch.fnmatch(k, pattern)]
            for key in keys_to_delete:
                del self._cache[key]
                self._access_order.remove(key)
            return len(keys_to_delete)

    async def get_all_keys(self) -> List[str]:
        async with self._lock:
            return list(self._cache.keys())


class CacheService:
    def __init__(self, config: Optional[CacheConfig] = None):
        self._config = config or CacheConfig()
        self._redis: Optional[redis.Redis] = None
        self._lru_cache = LRUCache(maxsize=self._config.max_lru_size)
        self._metrics = CacheMetrics()
        self._telemetry = get_telemetry_client()
        self._use_fallback = False
        self._warmup_task: Optional[asyncio.Task] = None
        self._active_sites: List[str] = []
        self._forecast_loader: Optional[Callable[[str, int], ForecastData]] = None
        self._dispatch_loader: Optional[Callable[[str, datetime], DispatchPlan]] = None

    async def initialize(
        self,
        forecast_loader: Optional[Callable[[str, int], ForecastData]] = None,
        dispatch_loader: Optional[Callable[[str, datetime], DispatchPlan]] = None,
        active_sites: Optional[List[str]] = None,
    ) -> None:
        self._forecast_loader = forecast_loader
        self._dispatch_loader = dispatch_loader
        self._active_sites = active_sites or []

        try:
            pool = redis.ConnectionPool.from_url(
                self._config.redis_url,
                max_connections=self._config.connection_pool_size,
                socket_timeout=self._config.socket_timeout,
                socket_connect_timeout=self._config.socket_connect_timeout,
                retry_on_timeout=self._config.retry_on_timeout,
                decode_responses=True,
            )
            self._redis = redis.Redis(connection_pool=pool)
            await self._redis.ping()
            logger.info("Redis connection established successfully")
            self._use_fallback = False
        except RedisError as e:
            logger.warning(f"Redis connection failed, falling back to LRU cache: {e}")
            self._use_fallback = True
            await self._metrics.record_fallback()

        if self._active_sites and (self._forecast_loader or self._dispatch_loader):
            self._warmup_task = asyncio.create_task(self._warmup_cache())

    async def close(self) -> None:
        if self._warmup_task:
            self._warmup_task.cancel()
            try:
                await self._warmup_task
            except asyncio.CancelledError:
                pass

        if self._redis:
            await self._redis.close()
            logger.info("Redis connection closed")

    def _get_forecast_key(self, site_id: str, horizon: int) -> str:
        return f"{self._config.namespace}:forecast:{site_id}:{horizon}"

    def _get_dispatch_key(self, site_id: str, timestamp: datetime) -> str:
        ts_str = timestamp.isoformat().replace(":", "-")
        return f"{self._config.namespace}:dispatch:{site_id}:{ts_str}"

    def _get_site_pattern(self, site_id: str) -> str:
        return f"{self._config.namespace}:*:{site_id}:*"

    async def _serialize(self, data: Any) -> str:
        if hasattr(data, "model_dump"):
            return json.dumps(data.model_dump(), default=str)
        elif hasattr(data, "dict"):
            return json.dumps(data.dict(), default=str)
        return json.dumps(data, default=str)

    async def _deserialize(self, data: str, model_class: type) -> Any:
        parsed = json.loads(data)
        if hasattr(model_class, "model_validate"):
            return model_class.model_validate(parsed)
        elif hasattr(model_class, "parse_obj"):
            return model_class.parse_obj(parsed)
        return parsed

    async def get_forecast(self, site_id: str, horizon: int) -> Optional[ForecastData]:
        key = self._get_forecast_key(site_id, horizon)
        start_time = time.perf_counter()

        try:
            if not self._use_fallback and self._redis:
                cached = await self._redis.get(key)
                if cached:
                    forecast = await self._deserialize(cached, ForecastData)
                    await self._metrics.record_hit()
                    await self._record_telemetry("cache_hit", "forecast", time.perf_counter() - start_time)
                    return forecast
        except RedisError as e:
            logger.error(f"Redis error on forecast get: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        try:
            cached = await self._lru_cache.get(key)
            if cached:
                forecast = await self._deserialize(cached, ForecastData)
                await self._metrics.record_hit()
                await self._record_telemetry("cache_hit", "forecast", time.perf_counter() - start_time, fallback=True)
                return forecast
        except Exception as e:
            logger.error(f"LRU cache error on forecast get: {e}")
            await self._metrics.record_error()

        await self._metrics.record_miss()
        await self._record_telemetry("cache_miss", "forecast", time.perf_counter() - start_time)
        return None

    async def set_forecast(
        self,
        site_id: str,
        horizon: int,
        data: ForecastData,
        ttl: Optional[int] = None,
    ) -> bool:
        key = self._get_forecast_key(site_id, horizon)
        ttl = ttl or self._config.default_ttl
        start_time = time.perf_counter()

        serialized = await self._serialize(data)
        success = False

        try:
            if not self._use_fallback and self._redis:
                await self._redis.setex(key, ttl, serialized)
                success = True
        except RedisError as e:
            logger.error(f"Redis error on forecast set: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        if not success:
            try:
                await self._lru_cache.set(key, serialized, ttl)
                success = True
            except Exception as e:
                logger.error(f"LRU cache error on forecast set: {e}")
                await self._metrics.record_error()

        if success:
            await self._metrics.record_set()
            await self._record_telemetry("cache_set", "forecast", time.perf_counter() - start_time)

        return success

    async def get_dispatch_plan(
        self,
        site_id: str,
        timestamp: datetime,
    ) -> Optional[DispatchPlan]:
        key = self._get_dispatch_key(site_id, timestamp)
        start_time = time.perf_counter()

        try:
            if not self._use_fallback and self._redis:
                cached = await self._redis.get(key)
                if cached:
                    plan = await self._deserialize(cached, DispatchPlan)
                    await self._metrics.record_hit()
                    await self._record_telemetry("cache_hit", "dispatch", time.perf_counter() - start_time)
                    return plan
        except RedisError as e:
            logger.error(f"Redis error on dispatch get: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        try:
            cached = await self._lru_cache.get(key)
            if cached:
                plan = await self._deserialize(cached, DispatchPlan)
                await self._metrics.record_hit()
                await self._record_telemetry("cache_hit", "dispatch", time.perf_counter() - start_time, fallback=True)
                return plan
        except Exception as e:
            logger.error(f"LRU cache error on dispatch get: {e}")
            await self._metrics.record_error()

        await self._metrics.record_miss()
        await self._record_telemetry("cache_miss", "dispatch", time.perf_counter() - start_time)
        return None

    async def set_dispatch_plan(
        self,
        site_id: str,
        timestamp: datetime,
        plan: DispatchPlan,
        ttl: Optional[int] = None,
    ) -> bool:
        key = self._get_dispatch_key(site_id, timestamp)
        ttl = ttl or self._config.default_ttl
        start_time = time.perf_counter()

        serialized = await self._serialize(plan)
        success = False

        try:
            if not self._use_fallback and self._redis:
                await self._redis.setex(key, ttl, serialized)
                success = True
        except RedisError as e:
            logger.error(f"Redis error on dispatch set: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        if not success:
            try:
                await self._lru_cache.set(key, serialized, ttl)
                success = True
            except Exception as e:
                logger.error(f"LRU cache error on dispatch set: {e}")
                await self._metrics.record_error()

        if success:
            await self._metrics.record_set()
            await self._record_telemetry("cache_set", "dispatch", time.perf_counter() - start_time)

        return success

    async def invalidate_site(self, site_id: str) -> int:
        pattern = self._get_site_pattern(site_id)
        total_invalidated = 0
        start_time = time.perf_counter()

        try:
            if not self._use_fallback and self._redis:
                cursor = 0
                while True:
                    cursor, keys = await self._redis.scan(cursor, match=pattern, count=100)
                    if keys:
                        await self._redis.delete(*keys)
                        total_invalidated += len(keys)
                    if cursor == 0:
                        break
        except RedisError as e:
            logger.error(f"Redis error on site invalidation: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        try:
            lru_invalidated = await self._lru_cache.clear_pattern(pattern)
            total_invalidated += lru_invalidated
        except Exception as e:
            logger.error(f"LRU cache error on site invalidation: {e}")
            await self._metrics.record_error()

        await self._metrics.record_invalidation()
        await self._record_telemetry("cache_invalidate", "site", time.perf_counter() - start_time, count=total_invalidated)
        logger.info(f"Invalidated {total_invalidated} cache entries for site {site_id}")
        return total_invalidated

    async def invalidate_namespace(self, namespace: Optional[str] = None) -> int:
        ns = namespace or self._config.namespace
        pattern = f"{ns}:*"
        total_invalidated = 0
        start_time = time.perf_counter()

        try:
            if not self._use_fallback and self._redis:
                cursor = 0
                while True:
                    cursor, keys = await self._redis.scan(cursor, match=pattern, count=100)
                    if keys:
                        await self._redis.delete(*keys)
                        total_invalidated += len(keys)
                    if cursor == 0:
                        break
        except RedisError as e:
            logger.error(f"Redis error on namespace invalidation: {e}")
            await self._metrics.record_error()
            await self._handle_redis_failure()

        try:
            lru_invalidated = await self._lru_cache.clear_pattern(pattern)
            total_invalidated += lru_invalidated
        except Exception as e:
            logger.error(f"LRU cache error on namespace invalidation: {e}")
            await self._metrics.record_error()

        await self._metrics.record_invalidation()
        await self._record_telemetry("cache_invalidate", "namespace", time.perf_counter() - start_time, count=total_invalidated)
        return total_invalidated

    async def _warmup_cache(self) -> None:
        logger.info(f"Starting cache warmup for {len(self._active_sites)} active sites")
        warmup_count = 0

        for site_id in self._active_sites:
            try:
                if self._forecast_loader:
                    for horizon in [1, 6, 12, 24, 48]:
                        try:
                            forecast = await self._forecast_loader(site_id, horizon)
                            await self.set_forecast(site_id, horizon, forecast)
                            warmup_count += 1
                        except Exception as e:
                            logger.warning(f"Failed to warmup forecast for {site_id} horizon