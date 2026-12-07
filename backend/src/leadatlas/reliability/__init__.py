"""Reliability: rate limiter, circuit breaker, proxy pool, canary, drift, health and logging.

Spec: docs/spec/06-jobs-reliability.md Part B. Imports only ``leadatlas.domain``.
"""

from leadatlas.reliability.breaker import PersistentCircuitBreaker
from leadatlas.reliability.breaker_policy import BreakerPolicy, cause_from_block, step
from leadatlas.reliability.canary import CanaryDeps, CanaryRunner
from leadatlas.reliability.canary_rules import CanaryThresholds, CanaryVerdict, evaluate
from leadatlas.reliability.canary_schedule import TASK_RUN_CANARY, CanaryScheduler
from leadatlas.reliability.clock import IdFactory, SystemClock, SystemRng, new_uuid
from leadatlas.reliability.drift import DriftCounter, DriftRecorder, TripWire
from leadatlas.reliability.health import HealthService
from leadatlas.reliability.health_models import HealthLevel, HealthSnapshot
from leadatlas.reliability.limits import LimitTable, TargetLimit, limits_from_settings
from leadatlas.reliability.logging import configure_logging, mask_email, mask_phone
from leadatlas.reliability.proxy import mask_url, parse_proxies, to_httpx_proxy, to_playwright_proxy
from leadatlas.reliability.proxy_pool import RoundRobinProxyPool
from leadatlas.reliability.rate_limiter import LocalRateLimiter, TokenBucket

__all__ = [
    "TASK_RUN_CANARY",
    "BreakerPolicy",
    "CanaryDeps",
    "CanaryRunner",
    "CanaryScheduler",
    "CanaryThresholds",
    "CanaryVerdict",
    "DriftCounter",
    "DriftRecorder",
    "HealthLevel",
    "HealthService",
    "HealthSnapshot",
    "IdFactory",
    "LimitTable",
    "LocalRateLimiter",
    "PersistentCircuitBreaker",
    "RoundRobinProxyPool",
    "SystemClock",
    "SystemRng",
    "TargetLimit",
    "TokenBucket",
    "TripWire",
    "cause_from_block",
    "configure_logging",
    "evaluate",
    "limits_from_settings",
    "mask_email",
    "mask_phone",
    "mask_url",
    "new_uuid",
    "parse_proxies",
    "step",
    "to_httpx_proxy",
    "to_playwright_proxy",
]
