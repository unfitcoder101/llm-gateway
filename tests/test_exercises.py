"""The exercises' tests must be right: green against the reference in core/, red against the untouched stub.

If you have filled in a stub, its "red" half is skipped (the reference half still runs), so your own work never
breaks the main suite. The exercise tests run in a subprocess so a failing stub cannot touch this run.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXERCISES = {"headers": "my_headers.py", "limiter": "my_limiter.py", "breaker": "my_breaker.py",
             "failover": "my_failover.py", "first_failure": "my_first_failure.py"}


def run_exercise(name: str, reference: bool) -> subprocess.CompletedProcess:
    env = {**os.environ, "EXERCISES_USE_REFERENCE": "1" if reference else "0"}
    return subprocess.run([sys.executable, "-m", "pytest", f"exercises/{name}", "-q", "-p", "no:cacheprovider",
                           "--no-header"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_every_exercise_has_a_spec_a_stub_and_a_test():
    for name, stub in EXERCISES.items():
        d = ROOT / "exercises" / name
        assert (d / "SPEC.md").stat().st_size > 500 and (d / stub).exists() and (d / f"test_{name}.py").exists()


@pytest.mark.parametrize("name", EXERCISES)
def test_exercise_passes_against_the_reference(name):
    r = run_exercise(name, reference=True)
    assert r.returncode == 0, r.stdout[-2000:]


@pytest.mark.parametrize("name,stub", EXERCISES.items())
def test_exercise_fails_against_the_untouched_stub_with_failures_not_errors(name, stub):
    if "NotImplementedError" not in (ROOT / "exercises" / name / stub).read_text():
        pytest.skip("you have started this exercise; the red-stub check no longer applies")
    r = run_exercise(name, reference=False)
    assert r.returncode == 1, r.stdout[-2000:]
    last = r.stdout.strip().splitlines()[-1]
    assert " failed" in last and " passed" not in last and "error" not in last, last
