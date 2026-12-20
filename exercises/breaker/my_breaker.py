"""YOUR implementation of exercise 3. Read SPEC.md."""
from dataclasses import dataclass

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


@dataclass
class BreakerState:
    pass  # TODO: fields from the spec


@dataclass
class Breaker:
    window: int = 10
    min_samples: int = 5
    failure_ratio: float = 0.5
    open_s: float = 30.0
    half_open_probes: int = 3

    def allow(self, st, now):
        raise NotImplementedError

    def record(self, st, success, now):
        raise NotImplementedError

    def cooldown_left(self, st, now):
        raise NotImplementedError
