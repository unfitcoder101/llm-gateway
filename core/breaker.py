"""Circuit breaker — pure logic, no I/O.

States:
  CLOSED     normal. Every call result goes into a sliding window of the last
             `window` results. If there are at least `min_samples` results and
             failures / results >= `failure_ratio`  ->  OPEN.
  OPEN       provider is skipped for `open_s` seconds.
  HALF_OPEN  after open_s, let up to `half_open_probes` calls through as probes.
             first probe success -> CLOSED (window cleared)
             any probe failure   -> OPEN again (timer restarts)

The state is a plain dataclass that converts to/from a dict, so it can live in
memory or in Redis without this file knowing which.
Functions take `now` (seconds) instead of reading a clock, which makes them easy
to test and lets several gateway instances share one state.
"""
from dataclasses import asdict, dataclass, field

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


@dataclass
class BreakerState:
    state: str = CLOSED
    window: list[int] = field(default_factory=list)  # 1 = failure, 0 = success
    opened_at: float = 0.0       # when we last went OPEN
    half_open_at: float = 0.0    # when we went HALF_OPEN
    probes: int = 0              # probes let through in HALF_OPEN

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "BreakerState":
        return cls(**d) if d else cls()


@dataclass
class Breaker:
    window: int = 10
    min_samples: int = 5
    failure_ratio: float = 0.5
    open_s: float = 30.0
    half_open_probes: int = 3

    def allow(self, st: BreakerState, now: float) -> tuple[bool, BreakerState]:
        """May we call this provider now? Returns (allowed, new state)."""
        if st.state == OPEN:
            if now - st.opened_at < self.open_s:
                return False, st
            st = BreakerState(HALF_OPEN, st.window, st.opened_at, half_open_at=now)

        if st.state == HALF_OPEN:
            # Safety net: if probes were let through but never reported back
            # (e.g. the request was cancelled), re-arm them after open_s.
            if st.probes >= self.half_open_probes and now - st.half_open_at >= self.open_s:
                st.probes, st.half_open_at = 0, now
            if st.probes >= self.half_open_probes:
                return False, st
            st.probes += 1
            return True, st

        return True, st  # CLOSED

    def record(self, st: BreakerState, success: bool, now: float) -> BreakerState:
        """Feed one call result in. Returns the new state."""
        if st.state == HALF_OPEN:
            return BreakerState() if success else self._open(now)
        if st.state == OPEN:
            return st  # late result from before we opened; ignore

        window = (st.window + [0 if success else 1])[-self.window:]
        st = BreakerState(CLOSED, window)
        if len(window) >= self.min_samples and sum(window) / len(window) >= self.failure_ratio:
            return self._open(now)
        return st

    def cooldown_left(self, st: BreakerState, now: float) -> float:
        """Seconds until an OPEN breaker lets probes through (0 if not open)."""
        if st.state != OPEN:
            return 0.0
        return max(0.0, round(self.open_s - (now - st.opened_at), 1))

    def _open(self, now: float) -> BreakerState:
        return BreakerState(OPEN, [], opened_at=now)
