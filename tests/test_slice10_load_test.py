"""Slice 10: scripts/load_test.py logic, run in-process against the app (no server)."""
import httpx
import pytest

from main import create_app
from providers.mock import MockProvider
from scripts.load_test import percentile, run, summarize


def test_percentile_nearest_rank():
    data = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert percentile(data, 50) == 50
    assert percentile(data, 95) == 100
    assert percentile([7], 95) == 7
    assert percentile([], 50) is None


def test_summarize_counts_errors_and_servers():
    results = [(200, "mock-a", 10.0), (200, "mock-b", 30.0), (503, None, 50.0), (0, None, 5.0)]
    s = summarize(results)
    assert s["n"] == 4 and s["errors"] == 2 and s["error_rate"] == 0.5
    assert s["served_by"] == {"mock-a": 1, "mock-b": 1, "none": 2}
    assert s["p50_ms"] == 10.0  # nearest rank over all 4 latencies: 5,10,30,50
    assert s["p95_ms"] == 50.0


@pytest.fixture
def client(settings):
    settings.mock_latency_s = 0
    app = create_app(settings, providers=[MockProvider("mock-a", latency_s=0),
                                          MockProvider("mock-b", latency_s=0)])
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://gw")


async def test_full_run_in_process(client):
    report = await run(client, n=20, concurrency=4)
    healthy, broken = report["healthy"], report["broken"]
    assert healthy["n"] == 20 and healthy["errors"] == 0
    assert healthy["served_by"] == {"mock-a": 20}
    # one mock broken: everything still answered, by mock-b
    assert broken["errors"] == 0 and broken["served_by"] == {"mock-b": 20}
    fo = report["failover"]
    assert fo["served_by"] == "mock-b" and fo["failovers"] == 1 and fo["latency_ms"] > 0
    # the script leaves mock-a healthy again
    st = (await client.get("/status")).json()
    assert {p["name"]: p["chaos"] for p in st["providers"]} == {"mock-a": "ok", "mock-b": "ok"}
    text = report["text"]
    assert "simulated, mock providers, local machine" in text
    assert "p95" in text


async def test_refuses_when_rate_limit_too_low(client, settings):
    settings.rate_limit_per_min = 10
    with pytest.raises(SystemExit) as e:
        await run(client, n=20, concurrency=4)
    assert "RATE_LIMIT_PER_MIN" in str(e.value)


async def test_refuses_without_two_mocks(settings):
    app = create_app(settings, providers=[MockProvider("mock-a", latency_s=0)])
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")
    with pytest.raises(SystemExit) as e:
        await run(c, n=5, concurrency=1)
    assert "mock-a and mock-b" in str(e.value)


def test_save_works_when_run_as_a_script_from_another_directory(tmp_path):
    """--save once crashed with ModuleNotFoundError because scripts/ (not the repo root) is on sys.path."""
    import argparse
    import importlib.util
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("lt_script", root / "scripts" / "load_test.py")
    lt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lt)
    out = lt.write_report("phase 1 - x", argparse.Namespace(n=5, concurrency=2, url="http://x"), tmp_path / "r.txt")
    text = out.read_text()
    assert "simulated, mock providers, local machine" in text and "# git " in text and "-n 5 -c 2" in text and text.rstrip().endswith("phase 1 - x")
    # and the script itself starts from a foreign cwd without import errors
    r = subprocess.run([sys.executable, str(root / "scripts" / "load_test.py"), "--help"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0
