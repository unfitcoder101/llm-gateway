"""YOUR implementation of exercise 5. Read SPEC.md."""
from dataclasses import dataclass, field


@dataclass
class Observation:
    step: int
    kind: str


@dataclass
class Diagnosis:
    run_id: str
    outcome: str
    first_observed_failure: Observation | None = None
    recovered: list = field(default_factory=list)


def analyze_run(run):
    raise NotImplementedError
