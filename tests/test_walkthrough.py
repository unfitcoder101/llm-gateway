"""docs/WALKTHROUGH.md must not rot: its files and symbols exist, and its four scenes behave as the text predicts."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "WALKTHROUGH.md").read_text()

SYMBOLS = [("main.py", "def create_app"), ("core/pipeline.py", "async def _handle"), ("core/pipeline.py", "async def _guarded"),
           ("core/pipeline.py", "async def _complete"), ("core/pipeline.py", "async def _stream"), ("core/pipeline.py", "async def _trace"),
           ("core/failover.py", "async def route"), ("core/failover.py", "async def _call_once"),
           ("core/failover.py", "async def _guarded_call"), ("core/failover.py", "def backoff_delay"), ("core/failover.py", "RETRYABLE"),
           ("core/health.py", "async def skip_reason"), ("core/breaker.py", "def allow"), ("core/breaker.py", "def record"),
           ("core/streaming.py", "async def open_stream"), ("core/streaming.py", "async def sse_events"),
           ("core/chaos.py", "class ChaosProvider"), ("core/chaos.py", "BREAK_AFTER"), ("core/headers.py", "def run_headers"),
           ("core/safety.py", "def clamp_body"), ("core/limiter.py", "def window_decide"), ("core/trace.py", "def get_run"),
           ("core/demo.py", "async def run_demo"), ("agent/loop.py", "async def run_agent"), ("bench/run.py", "def make_app"),
           ("forensics/analyze.py", "def analyze_run"), ("forensics/analyze.py", "def _step_observations"),
           ("forensics/analyze.py", "def _infer"), ("core/trace.py", "class TraceStore")]


def run(scene: str) -> str:
    r = subprocess.run([sys.executable, "-m", "scripts.walkthrough", scene], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout


def test_every_file_in_the_walkthrough_exists():
    paths = set(re.findall(r"`((?:core|agent|bench|forensics|providers|scripts|tests|docs|exercises)/[A-Za-z0-9_./-]+?\.(?:py|md|json))", DOC))
    assert len(paths) > 20
    assert not [p for p in paths if not (ROOT / p).exists()]


@pytest.mark.parametrize("file,symbol", SYMBOLS)
def test_named_symbols_exist(file, symbol):
    assert symbol in (ROOT / file).read_text()


def test_every_named_test_exists():
    for path, name in re.findall(r"`(tests/test_[a-z0-9_]+\.py)::([A-Za-z0-9_]+)`", DOC):
        assert f"def {name}" in (ROOT / path).read_text(), (path, name)


def test_scene_normal():
    out = run("normal")
    assert '"x-served-by": "mock-a"' in out and "[mock]" in out and out.count('"outcome": "ok"') == 1


def test_scene_failover():
    out = run("failover")
    assert '"x-served-by": "mock-b"' in out and '"mock-a": "open"' in out and "skipped_breaker_open" in out
    first_trace = out.split("trace: every attempt")[1].split("breaker state")[0]
    assert first_trace.count('"server_error"') == 2 and first_trace.count('"ok"') == 1      # retry, then failover


def test_scene_stream():
    out = run("stream")
    assert "stream_interrupted" in out and "[DONE]" in out and '"mock-b"' not in out.split("what the trace says")[1]
    assert "HTTP status (already committed before the break)\n200" in out


def test_scene_agent():
    out = run("agent")
    assert '"passed": false' in out and "http_error" in out and '"confirmed": false' in out and '"passed": true' in out
    assert 'confirmed": true' not in out


def test_unknown_scene_prints_usage_and_fails():
    r = subprocess.run([sys.executable, "-m", "scripts.walkthrough", "nope"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2 and "python -m scripts.walkthrough normal" in r.stdout
