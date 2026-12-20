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
redis rejected cmds    -> redis_command_errors_total{op}, redis_unsupported_total{feature}, redis_compat_ops_total{op}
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
        self.redis_command_errors = Counter(
            "redis_command_errors", "Redis answered with an error for a command (not a connection "
            "failure); that call was served from memory", ["op"], registry=r)
        self.redis_unsupported = Counter(
            "redis_unsupported", "Redis feature rejected by the server; a weaker alternative is in "
            "use from now on", ["feature"], registry=r)
        self.redis_compat_ops = Counter(
            "redis_compat_ops", "State operations done with the non-atomic alternative",
            ["op"], registry=r)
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
        self.hedges = Counter("gateway_hedges", "Speculative second calls started", registry=r)
        self.hedge_wins = Counter("gateway_hedge_wins", "Hedged calls that answered first", registry=r)
        self.shed = Counter("gateway_shed", "Provider skips due to the concurrency limit",
                            ["provider"], registry=r)
        self.retries_denied = Counter("gateway_retries_denied", "Retries refused by the retry budget",
                                      registry=r)
        self.coalesced = Counter("gateway_coalesced", "Requests that shared another's upstream call",
                                 registry=r)
        self.idem_replays = Counter("gateway_idempotent_replays", "Responses replayed for a repeated "
                                    "Idempotency-Key", registry=r)
        self.budget_denied = Counter("gateway_budget_denied", "Requests refused by a tenant budget",
                                     ["reason"], registry=r)
        self.stream_ttft = Histogram("gateway_stream_ttft_seconds", "Time to first streamed chunk",
                                     buckets=LATENCY_BUCKETS, registry=r)
        self.stream_gap = Histogram("gateway_stream_chunk_gap_seconds", "Gap between streamed chunks",
                                    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5),
                                    registry=r)
        self.streams = Counter("gateway_streams", "Finished streams by outcome", ["outcome"], registry=r)
        self.stream_interrupted = Counter("gateway_stream_interrupted", "Streams that broke or "
                                          "stalled after the first chunk was sent", registry=r)
        self.cache = Counter("gateway_cache", "Cache lookups by result", ["result"], registry=r)
        self.routing = Counter("gateway_routing_decisions", "Routing decisions by mode and first tier",
                               ["mode", "tier"], registry=r)
        self.escalations = Counter("gateway_escalations", "Cascade escalations to the strong tier",
                                   ["reason"], registry=r)
        self.guardrail = Counter("gateway_guardrail", "Guardrail findings by stage, kind and action",
                                 ["stage", "kind", "action"], registry=r)
        self.prompt_outcomes = Counter("gateway_prompt_outcomes", "Prompt variant outcomes",
                                       ["prompt", "version", "outcome"], registry=r)
        self.rollbacks = Counter("gateway_prompt_rollbacks", "Automatic canary rollbacks", ["prompt"],
                                 registry=r)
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

    def observe_protections(self, result):
        """Count hedges / shedding / denied retries from one finished RouteResult."""
        self.hedges.inc(getattr(result, "hedges", 0))
        self.hedge_wins.inc(getattr(result, "hedge_wins", 0))
        self.retries_denied.inc(getattr(result, "retries_denied", 0))
        for a in result.attempts:
            if a.outcome == "skipped_overloaded":
                self.shed.labels(a.provider).inc()

    def set_breakers(self, snapshot: dict):
        for name, info in snapshot.items():
            self.breaker.labels(name).set(BREAKER_VALUE.get(info["breaker"], -1))
