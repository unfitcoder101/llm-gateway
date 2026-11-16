"""Prometheus metrics.

Each app gets its own CollectorRegistry so tests (and several apps in one
process) don't clash. Slice 6 adds the Redis metrics; slice 8 adds the rest.
"""
from prometheus_client import CollectorRegistry, Counter, Gauge


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.redis_fallback = Counter(
            "redis_fallback", "State operations served from in-memory fallback "
            "because Redis was unreachable", registry=self.registry)
        self.redis_up = Gauge(
            "redis_up", "1 if shared state is in Redis, 0 if in local memory",
            registry=self.registry)
