"""All tunable settings in one place.

Values here are configuration defaults from SPEC.md, not measured facts.
Secrets (API keys, tokens) come only from environment variables; `.env` is
loaded by python-dotenv inside `Settings.from_env()` and never printed.
"""
import os
from dataclasses import dataclass, field


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _list(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _pairs(v: str | None) -> dict[str, str]:
    """"acme:key1,beta:key2" -> {"acme": "key1", "beta": "key2"}"""
    out = {}
    for item in _list(v):
        name, _, key = item.partition(":")
        if name and key:
            out[name] = key
    return out


def _budgets(v: str | None) -> dict[str, tuple[int, float]]:
    """"acme:100000:2.5,beta:5000:0.1" -> {"acme": (100000, 2.5), "beta": (5000, 0.1)}"""
    out = {}
    for item in _list(v):
        parts = item.split(":")
        if len(parts) == 3:
            out[parts[0]] = (int(parts[1]), float(parts[2]))
    return out


@dataclass
class Settings:
    # --- provider secrets (empty = provider not configured) ---
    groq_api_key: str = ""
    gemini_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"
    gemini_model: str = "gemini-2.5-flash"

    # --- gateway access ---
    gateway_api_key: str = ""
    chaos_token: str = ""
    admin_token: str = ""           # protects /trace, /runs, /rollouts, /evals (closed if empty)
    tenant_keys: dict[str, str] = field(default_factory=dict)  # tenant -> key (TENANT_KEYS)

    # --- reliability (all 0 = off, so defaults match slices 1-11) ---
    tenant_daily_tokens: int = 0     # per-tenant daily token budget
    tenant_daily_usd: float = 0.0    # per-tenant daily estimated-cost budget
    tenant_budgets: dict[str, tuple[int, float]] = field(default_factory=dict)  # tenant -> (tokens, usd)
    provider_max_concurrency: int = 0   # in-flight calls per provider; over it we shed
    retry_budget_ratio: float = 0.0     # retries allowed as a fraction of requests (0 = unlimited)
    hedge_after_s: float = 0.0          # start a backup call if the first is still running
    hedge_budget_ratio: float = 0.1     # hedges allowed as a fraction of requests
    coalesce_max_temperature: float = 0.2  # coalesce identical in-flight requests up to this temp
    stream_ttft_timeout_s: float = 10.0  # no first chunk by then -> fail over (pre-commit)
    stream_idle_timeout_s: float = 15.0  # no chunk for this long mid-stream -> interrupt
    mock_chunk_delay_s: float = 0.01
    mock_agent_seed: int = 0            # scripted mock agent policy (providers/mock_agent.py)
    mock_agent_mistake_rate: float = 0.0

    # --- cache + routing (off by default) ---
    cache_enabled: bool = False
    cache_semantic: bool = False          # also match by embedding similarity (riskier)
    cache_max_entries: int = 500
    cache_ttl_s: float = 3600.0
    cache_max_temperature: float = 0.2    # only cache (nearly) deterministic requests
    cache_semantic_threshold: float = 0.95  # recorded in docs/results/semantic-sweep.md
    routing_mode: str = "off"             # off|cheap|strong|complexity|ml|cascade
    routing_complexity_threshold: float = 0.35
    router_weights: str = ""              # JSON from ml/train_router.py (for routing_mode=ml)
    router_ml_threshold: float = 0.6
    replay_cassette_cheap: str = ""       # for mock-replay-cheap / mock-replay-strong (routing evals)
    replay_cassette_strong: str = ""

    # --- guardrails + prompt rollouts ---
    guardrail_mode: str = "flag"          # off | flag | block
    prompt_min_samples: int = 30          # per variant, before a rollback decision
    prompt_alpha: float = 0.001           # one-sided level for rollback (strict on purpose: the test runs after every request, see docs/EXPERIMENTS.md)
    demo_prompts: bool = True             # register the mock-only "demo-json" prompt (good v1, bad v2)

    enforce_contracts: bool = True                   # validate replies when a request declares a contract
    bad_output_counts_toward_breaker: bool = False  # docs/adr/0008-bad-output.md

    # --- tracing ---
    trace_db: str = ":memory:"      # SQLite path; from_env defaults to a file
    trace_full_prompts: bool = False  # store full prompt text (off: hash + redacted snippet)

    # --- routing ---
    # Names starting with "mock" are mock providers (no key, canned replies).
    provider_order: list[str] = field(
        default_factory=lambda: ["groq", "gemini", "mock-a", "mock-b"])
    connect_timeout_s: float = 2.0
    read_timeout_s: float = 10.0
    retries_per_provider: int = 1  # one retry on timeout / 5xx
    backoff_base_s: float = 0.2  # first retry waits ~base * 2**0 + jitter

    @property
    def call_timeout_s(self) -> float:
        """Hard deadline the gateway puts on any single provider call."""
        return self.connect_timeout_s + self.read_timeout_s

    replay_cassette: str = ""       # JSONL cassette for the "mock-replay" provider (CI evals)

    # --- mock + chaos (simulated, not measured) ---
    mock_latency_s: float = 0.05
    chaos_slow_s: float = 3.0

    # --- circuit breaker ---
    breaker_window: int = 10
    breaker_min_samples: int = 5
    breaker_failure_ratio: float = 0.5
    breaker_open_s: float = 30.0
    breaker_half_open_probes: int = 3

    # --- shared state ---
    redis_url: str = "redis://localhost:6379"
    redis_timeout_s: float = 1.0    # per Redis command; then fall back to memory (remote TLS Redis: 1 s)
    redis_connect_timeout_s: float = 5.0  # opening a connection (TCP + TLS handshake); also the allowance for the first call
    redis_retry_s: float = 2.0      # how often to ping Redis while degraded

    # --- public demo safety ---
    demo_use_real_providers: bool = False
    allowed_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])
    rate_limit_per_min: int = 30
    daily_cap: int = 500
    max_input_chars: int = 4000
    max_output_tokens: int = 256
    proxy_hops: int = 0               # trusted proxies that APPEND to X-Forwarded-For (0 = take the first entry)
    trust_proxy_headers: bool = False  # true only behind a proxy that sets X-Forwarded-For

    @classmethod
    def from_env(cls) -> "Settings":
        # Load .env into os.environ (does not override real env vars).
        from dotenv import load_dotenv

        load_dotenv()
        e = os.environ.get
        s = cls()
        s.groq_api_key = e("GROQ_API_KEY", "")
        s.gemini_api_key = e("GEMINI_API_KEY", "")
        s.groq_model = e("GROQ_MODEL", s.groq_model)
        s.gemini_model = e("GEMINI_MODEL", s.gemini_model)
        s.gateway_api_key = e("GATEWAY_API_KEY", "")
        s.chaos_token = e("CHAOS_TOKEN", "")
        s.admin_token = e("ADMIN_TOKEN", "")
        s.tenant_keys = _pairs(e("TENANT_KEYS"))
        s.tenant_daily_tokens = int(e("TENANT_DAILY_TOKENS", s.tenant_daily_tokens))
        s.tenant_daily_usd = float(e("TENANT_DAILY_USD", s.tenant_daily_usd))
        s.tenant_budgets = _budgets(e("TENANT_BUDGETS"))
        s.provider_max_concurrency = int(e("PROVIDER_MAX_CONCURRENCY", s.provider_max_concurrency))
        s.retry_budget_ratio = float(e("RETRY_BUDGET_RATIO", s.retry_budget_ratio))
        s.hedge_after_s = float(e("HEDGE_AFTER_S", s.hedge_after_s))
        s.hedge_budget_ratio = float(e("HEDGE_BUDGET_RATIO", s.hedge_budget_ratio))
        s.stream_ttft_timeout_s = float(e("STREAM_TTFT_TIMEOUT_S", s.stream_ttft_timeout_s))
        s.stream_idle_timeout_s = float(e("STREAM_IDLE_TIMEOUT_S", s.stream_idle_timeout_s))
        s.mock_chunk_delay_s = float(e("MOCK_CHUNK_DELAY_S", s.mock_chunk_delay_s))
        s.mock_agent_seed = int(e("MOCK_AGENT_SEED", s.mock_agent_seed))
        s.mock_agent_mistake_rate = float(e("MOCK_AGENT_MISTAKE_RATE", s.mock_agent_mistake_rate))
        s.cache_enabled = _bool(e("CACHE_ENABLED"))
        s.cache_semantic = _bool(e("CACHE_SEMANTIC"))
        s.cache_max_entries = int(e("CACHE_MAX_ENTRIES", s.cache_max_entries))
        s.cache_ttl_s = float(e("CACHE_TTL_S", s.cache_ttl_s))
        s.cache_semantic_threshold = float(e("CACHE_SEMANTIC_THRESHOLD", s.cache_semantic_threshold))
        s.routing_mode = e("ROUTING_MODE", s.routing_mode)
        s.routing_complexity_threshold = float(e("ROUTING_COMPLEXITY_THRESHOLD", s.routing_complexity_threshold))
        s.router_weights = e("ROUTER_WEIGHTS", "")
        s.router_ml_threshold = float(e("ROUTER_ML_THRESHOLD", s.router_ml_threshold))
        s.replay_cassette_cheap = e("REPLAY_CASSETTE_CHEAP", "")
        s.replay_cassette_strong = e("REPLAY_CASSETTE_STRONG", "")
        s.guardrail_mode = e("GUARDRAIL_MODE", s.guardrail_mode)
        s.prompt_min_samples = int(e("PROMPT_MIN_SAMPLES", s.prompt_min_samples))
        s.prompt_alpha = float(e("PROMPT_ALPHA", s.prompt_alpha))
        s.enforce_contracts = e("ENFORCE_CONTRACTS", "true").lower() != "false"
        s.bad_output_counts_toward_breaker = e("BAD_OUTPUT_COUNTS_TOWARD_BREAKER", "false").lower() == "true"
        s.trace_db = e("TRACE_DB", "traces.db")
        s.trace_full_prompts = _bool(e("TRACE_STORE_FULL_PROMPTS"))
        s.replay_cassette = e("REPLAY_CASSETTE", "")
        s.provider_order = _list(e("PROVIDER_ORDER")) or s.provider_order
        s.redis_url = e("REDIS_URL", s.redis_url)  # empty = memory only
        s.redis_retry_s = float(e("REDIS_RETRY_S", s.redis_retry_s))
        s.redis_timeout_s = float(e("REDIS_TIMEOUT_S", s.redis_timeout_s))
        s.redis_connect_timeout_s = float(e("REDIS_CONNECT_TIMEOUT_S", s.redis_connect_timeout_s))
        s.demo_use_real_providers = _bool(e("DEMO_USE_REAL_PROVIDERS"))
        s.allowed_origins = _list(e("ALLOWED_ORIGINS")) or s.allowed_origins
        s.rate_limit_per_min = int(e("RATE_LIMIT_PER_MIN", s.rate_limit_per_min))
        s.daily_cap = int(e("DAILY_CAP", s.daily_cap))
        s.max_input_chars = int(e("MAX_INPUT_CHARS", s.max_input_chars))
        s.max_output_tokens = int(e("MAX_OUTPUT_TOKENS", s.max_output_tokens))
        s.trust_proxy_headers = _bool(e("TRUST_PROXY_HEADERS"))
        s.proxy_hops = int(e("PROXY_HOPS", s.proxy_hops))
        s.breaker_open_s = float(e("BREAKER_OPEN_S", s.breaker_open_s))
        s.mock_latency_s = float(e("MOCK_LATENCY_S", s.mock_latency_s))
        s.chaos_slow_s = float(e("CHAOS_SLOW_S", s.chaos_slow_s))
        return s
