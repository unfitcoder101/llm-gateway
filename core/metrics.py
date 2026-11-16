"""Prometheus metrics.

Each app gets its own CollectorRegistry so tests (and several apps in one
process) don't clash. Labels are kept low-cardinality on purpose: provider
names and HTTP status only — never tenant, feature or request id.

SPEC metric            -> name here
request latency        -> gateway_request_duration_seconds{served_by}  (histogram)
error rate             -> gateway_requests_total{status,served_by}     (5xx / all, in PromQL)
failover count         -> gateway_failovers_total
breaker state gauge    -> gateway_breaker_state{provider}  0 closed, 1 half-open, 2 open
redis fallback         -> redis_fallback_total, redis_up
"""
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

BREAKER_VALUE = {"closed": 0, "half_open": 1, "open": 2}
# Bucket edges are a config choice (seconds), not measured latencies.
LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30)


class Metrics:
    def __init__(self):
        r = self.registry = CollectorRegistry()
        self.redis_fallback = Counter(
            "redis_fallback", "State operations served from in-memory fallback "
            "because Redis was unreachable", registry=r)
        self.redis_up = Gauge(
            "redis_up", "1 if shared state is in Redis, 0 if in local memory", registry=r)
        self.latency = Histogram(
            "gateway_request_duration_seconds", "Chat request latency seen by the caller",
            ["served_by"], buckets=LATENCY_BUCKETS, registry=r)
        self.requests = Counter(
            "gateway_requests", "Chat responses by HTTP status and provider",
            ["status", "served_by"], registry=r)
        self.failovers = Counter(
            "gateway_failovers", "Times a request moved on to another provider", registry=r)
        self.attempts = Counter(
            "gateway_provider_attempts", "Provider calls and skips by outcome",
            ["provider", "outcome"], registry=r)
        self.breaker = Gauge(
            "gateway_breaker_state", "0 closed, 1 half-open, 2 open", ["provider"], registry=r)

    def observe_chat(self, status: int, result, seconds: float):
        """Record one finished chat request (result is None if rejected before routing)."""
        served = (result.provider if result else None) or "none"
        self.requests.labels(str(status), served).inc()
        self.latency.labels(served).observe(seconds)
        if result:
            self.failovers.inc(result.failovers)
            for a in result.attempts:
                self.attempts.labels(a.provider, a.outcome).inc()

    def set_breakers(self, snapshot: dict):
        for name, info in snapshot.items():
            self.breaker.labels(name).set(BREAKER_VALUE.get(info["breaker"], -1))
