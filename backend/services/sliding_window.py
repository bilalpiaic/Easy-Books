"""Sliding-window limiter (#427).

Redis when REDIS_URL is set (shared across API replicas). In-memory fallback
for desktop. Redis errors fail **open** — login still has the DB throttle.

``allow`` counts one hit. ``consume`` subtracts ``amount`` from a budget
(used by AI token/request budgets). ``allow_info`` returns retry-after seconds.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque

_mem: dict[tuple, deque] = defaultdict(deque)
_redis = None
_redis_failed = False
_redis_url_seen = None


def reset_memory() -> None:
    _mem.clear()


def _redis_client():
    global _redis, _redis_failed, _redis_url_seen
    url = (os.environ.get("REDIS_URL") or "").strip()
    if url != _redis_url_seen:
        _redis = None
        _redis_failed = False
        _redis_url_seen = url
    if not url:
        return None
    if _redis_failed:
        return None
    if _redis is not None:
        return _redis
    try:
        import redis as redis_lib
        _redis = redis_lib.from_url(
            url,
            socket_timeout=0.2,
            socket_connect_timeout=0.2,
            decode_responses=True,
        )
        return _redis
    except Exception:
        _redis_failed = True
        return None


def _mem_key(scope: str, identity) -> tuple:
    """Include scope so distinct limiters sharing one memory map do not collide."""
    return (scope, identity)


def _retry_after(bucket: deque, window: float, now: float) -> int:
    if not bucket:
        return int(window)
    oldest = bucket[0]
    # memory buckets store floats (monotonic) or (ts, amount) tuples
    if isinstance(oldest, tuple):
        oldest_ts = float(oldest[0])
    else:
        oldest_ts = float(oldest)
    return max(1, int(oldest_ts + window - now) or 1)


def allow(
    scope: str,
    identity,
    *,
    limit: int,
    window: float,
    memory: dict | None = None,
) -> bool:
    """Record one hit. Return True if under ``limit`` in ``window`` seconds."""
    ok, _retry = allow_info(scope, identity, limit=limit, window=window, memory=memory)
    return ok


def allow_info(
    scope: str,
    identity,
    *,
    limit: int,
    window: float,
    memory: dict | None = None,
) -> tuple[bool, int]:
    """Like ``allow``, but also returns Retry-After seconds when blocked."""
    if limit <= 0:
        return True, 0
    client = _redis_client()
    if client is not None:
        try:
            key = f"eb:rl:{scope}:{identity}"
            now = time.time()
            member = f"{now}:{os.getpid()}:{time.monotonic_ns()}"
            pipe = client.pipeline()
            pipe.zremrangebyscore(key, 0, now - window)
            pipe.zadd(key, {member: now})
            pipe.zcard(key)
            pipe.zrange(key, 0, 0, withscores=True)
            pipe.expire(key, int(window) + 5)
            _nrem, _nadd, n, oldest, _exp = pipe.execute()
            if int(n) <= limit:
                return True, 0
            # Over limit — remove the just-added member so we don't leak budget
            try:
                client.zrem(key, member)
            except Exception:
                pass
            retry = int(window)
            if oldest:
                try:
                    oldest_score = float(oldest[0][1])
                    retry = max(1, int(oldest_score + window - now) or 1)
                except Exception:
                    pass
            return False, retry
        except Exception:
            return True, 0  # fail-open
    buckets = memory if memory is not None else _mem
    bucket = buckets.setdefault(_mem_key(scope, identity), deque())
    now = time.monotonic()
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= limit:
        return False, _retry_after(bucket, window, now)
    bucket.append(now)
    return True, 0


def consume(
    scope: str,
    identity,
    *,
    amount: int,
    limit: int,
    window: float,
    memory: dict | None = None,
) -> bool:
    """Consume ``amount`` units from a budget. Return True if still under limit.

    Memory backend stores ``(timestamp, amount)`` entries and sums them.
    Redis uses an INCRBY counter with TTL = window (fixed window — good enough
    for daily/monthly AI budgets). Fail-open on Redis errors.
    """
    if limit <= 0 or amount <= 0:
        return True
    client = _redis_client()
    if client is not None:
        try:
            key = f"eb:bud:{scope}:{identity}"
            pipe = client.pipeline()
            pipe.incrby(key, int(amount))
            pipe.ttl(key)
            n, ttl = pipe.execute()
            if ttl is None or int(ttl) < 0:
                client.expire(key, int(window))
            if int(n) <= limit:
                return True
            try:
                client.decrby(key, int(amount))
            except Exception:
                pass
            return False
        except Exception:
            return True  # fail-open

    buckets = memory if memory is not None else _mem
    bucket = buckets.setdefault(_mem_key(scope, identity), deque())
    now = time.monotonic()
    while bucket and now - bucket[0][0] > window:
        bucket.popleft()
    used = sum(a for _t, a in bucket)
    if used + amount > limit:
        return False
    bucket.append((now, int(amount)))
    return True
