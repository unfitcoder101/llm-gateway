"""Two real uvicorn processes sharing one real redis-server (skipped if redis-server is missing)."""
import shutil

import pytest

from experiments.multi_replica import run, verdicts


@pytest.mark.skipif(not shutil.which("redis-server"), reason="redis-server not installed")
def test_breaker_opened_on_a_is_respected_by_b_and_what_changes_when_redis_dies():
    m = run()
    v = verdicts(m)
    assert v == {k: True for k in v}, m
