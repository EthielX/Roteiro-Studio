"""API key authentication (constant-time) and sliding-window rate limiter."""

from __future__ import annotations

import hmac
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Mapping


def verify_api_key(expected_key: str, headers: Mapping[str, str]) -> bool:
    """Validate X-API-Key or Authorization: Bearer token using constant-time comparison."""
    if not expected_key:
        return True
    provided = headers.get("X-API-Key") or headers.get("x-api-key") or ""
    if not provided:
        auth = headers.get("Authorization") or headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected_key.encode("utf-8"))


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_epoch: int
    retry_after_sec: int


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window rate limiter (requests per 60s window)."""

    def __init__(self, limit_per_min: int = 120, window_sec: float = 60.0) -> None:
        self._limit = max(1, limit_per_min)
        self._window = window_sec
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, client_key: str) -> RateLimitResult:
        now = time.time()
        cutoff = now - self._window
        with self._lock:
            bucket = self._buckets.setdefault(client_key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._limit:
                oldest = bucket[0]
                retry_after = max(1, int(round((oldest + self._window) - now)))
                return RateLimitResult(
                    allowed=False,
                    limit=self._limit,
                    remaining=0,
                    reset_epoch=int(oldest + self._window),
                    retry_after_sec=retry_after,
                )

            bucket.append(now)
            remaining = max(0, self._limit - len(bucket))
            return RateLimitResult(
                allowed=True,
                limit=self._limit,
                remaining=remaining,
                reset_epoch=int(now + self._window),
                retry_after_sec=0,
            )
