"""Redis caching for frequently read, user-independent data.

Cached values are JSON. Every write that changes an examination, its slots,
bookings or rubric calls ``invalidate_exam()``, and every key also has a TTL.
Seat counts used for booking decisions are always read from the database,
never from the cache.

If Redis is unreachable the app keeps working without a cache: reads fall
through to the database and Redis is retried after a short pause.
"""

import fnmatch
import json
import logging
import time

import redis
from flask import current_app

log = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 30

CATALOG_PREFIX = "emp:catalog:"
STATS_KEY = "emp:stats:admin"
CHARTS_KEY = "emp:stats:charts"


def exam_key(exam_id):
    return f"emp:exam:{exam_id}"


def schedule_key(exam_id):
    return f"emp:schedule:{exam_id}"


def rubric_key(exam_id):
    return f"emp:rubric:{exam_id}"


class MemoryStore:
    """A tiny in-process stand-in for Redis (tests and REDIS_URL=memory://)."""

    def __init__(self):
        self._data = {}

    def _alive(self, key):
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires is not None and expires < time.monotonic():
            del self._data[key]
            return None
        return value

    def get(self, key):
        return self._alive(key)

    def setex(self, key, ttl, value):
        self._data[key] = (value, time.monotonic() + ttl)

    def exists(self, key):
        return 1 if self._alive(key) is not None else 0

    def incr(self, key):
        expires = self._data[key][1] if self._alive(key) is not None else None
        value = int(self._alive(key) or 0) + 1
        self._data[key] = (value, expires)
        return value

    def expire(self, key, ttl):
        if self._alive(key) is None:
            return False
        self._data[key] = (self._data[key][0], time.monotonic() + ttl)
        return True

    def delete(self, *keys):
        return sum(1 for key in keys if self._data.pop(key, None) is not None)

    def scan_iter(self, match="*"):
        return [key for key in list(self._data) if fnmatch.fnmatchcase(key, match)]

    def ping(self):
        return True


class Cache:
    def __init__(self, url):
        self.url = url
        self.store = MemoryStore() if url.startswith("memory://") else redis.Redis.from_url(
            url, decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5
        )
        self._down_until = 0.0
        self.hits = 0
        self.misses = 0

    def _available(self):
        return time.monotonic() >= self._down_until

    def _failed(self, exc):
        if self._available():
            log.warning("Redis unavailable (%s); continuing without cache.", exc)
        self._down_until = time.monotonic() + RETRY_AFTER_SECONDS

    def call(self, method, *args, default=None):
        if not self._available():
            return default
        try:
            return getattr(self.store, method)(*args)
        except redis.RedisError as exc:
            self._failed(exc)
            return default

    def get_or_set(self, key, builder, ttl):
        raw = self.call("get", key)
        if raw is not None:
            self.hits += 1
            return json.loads(raw)
        self.misses += 1
        value = builder()
        self.call("setex", key, ttl, json.dumps(value))
        return value

    def delete(self, *keys):
        if keys:
            self.call("delete", *keys)

    def count(self, key, window):
        """Add one to a counter that resets `window` seconds after its first hit."""
        value = self.call("incr", key)
        if value == 1:
            self.call("expire", key, window)
        return value

    def delete_prefix(self, prefix):
        keys = self.call("scan_iter", prefix + "*", default=[])
        try:
            keys = list(keys)
        except redis.RedisError as exc:
            self._failed(exc)
            return
        self.delete(*keys)

    def is_up(self):
        return bool(self.call("ping", default=False))


def init_cache(app):
    app.extensions["emp_cache"] = Cache(app.config["REDIS_URL"])


def get_cache():
    return current_app.extensions["emp_cache"]


def cached(key, builder, ttl=None):
    ttl = ttl or current_app.config["CACHE_DEFAULT_TTL"]
    return get_cache().get_or_set(key, builder, ttl)


def invalidate_exam(exam_id=None):
    """Drop everything derived from an examination (or from all of them)."""
    cache = get_cache()
    if exam_id is not None:
        cache.delete(exam_key(exam_id), schedule_key(exam_id), rubric_key(exam_id))
    else:
        for prefix in ("emp:exam:", "emp:schedule:", "emp:rubric:"):
            cache.delete_prefix(prefix)
    cache.delete_prefix(CATALOG_PREFIX)
    cache.delete(STATS_KEY, CHARTS_KEY)


def invalidate_stats():
    get_cache().delete(STATS_KEY, CHARTS_KEY)
