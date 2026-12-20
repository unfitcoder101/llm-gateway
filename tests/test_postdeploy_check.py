"""scripts/postdeploy_check.sh against a real local gateway (mock providers only).

The gateway runs as a uvicorn subprocess in a temp directory, so python-dotenv finds no .env;
provider keys are removed from its environment. Needs redis-server and curl (skipped otherwise).
"""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "postdeploy_check.sh"
UI = "https://ui.example.test"

pytestmark = pytest.mark.skipif(not (shutil.which("redis-server") and shutil.which("curl")),
                                reason="needs redis-server and curl")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_gateway(tmp_path, **env_over):
    port = _free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.endswith("_API_KEY") and k not in ("CHAOS_TOKEN", "ADMIN_TOKEN", "TENANT_KEYS", "REDIS_URL")}
    env.update({"PYTHONPATH": str(ROOT), "PROVIDER_ORDER": "mock-a,mock-b", "RATE_LIMIT_PER_MIN": "6",
                "ALLOWED_ORIGINS": UI, "TRACE_DB": str(tmp_path / "t.db"), "MOCK_LATENCY_S": "0",
                "DEMO_USE_REAL_PROVIDERS": "false", **env_over})
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:create_app", "--factory", "--port",
                          str(port), "--log-level", "error"], cwd=tmp_path, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.1).close()
            return p, f"http://127.0.0.1:{port}"
        except OSError:
            time.sleep(0.1)
    p.terminate()
    raise RuntimeError("gateway did not start")


def _run(gw, *extra, ui=UI):
    # The "frontend URL answers" row needs something to answer there; point it at the gateway itself.
    r = subprocess.run(["bash", str(SCRIPT), gw, ui, *extra], capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout


@pytest.fixture
def frontend():
    """A stand-in frontend: any server that answers 200 on /."""
    port = _free_port()
    d = Path(os.environ.get("TMPDIR", "/tmp"))
    p = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                         cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    p.terminate()
    p.wait(10)


def _row(out, name):
    return next(ln for ln in out.splitlines() if name in ln and "|" in ln)


def test_clean_run_passes_every_check_and_exits_zero(redis_server, tmp_path, frontend):
    p, gw = _start_gateway(tmp_path, REDIS_URL=redis_server.url, ALLOWED_ORIGINS=frontend)
    try:
        code, out = _run(gw, ui=frontend)
    finally:
        p.terminate()
        p.wait(10)
    for name in ("/health", "/ready", "state_backend is redis", "public chat served by a mock",
                 "CORS: frontend origin allowed", "wrong origin is refused",
                 "admin/trace/run/rollout refuse", "streaming works on a mock", "frontend URL answers",
                 "no secret-looking string", "per-IP rate limit returns 429"):
        assert _row(out, name).startswith("PASS"), (name, out)
    assert "0 failed" in out and code == 0


def test_a_failing_frontend_url_makes_the_script_exit_nonzero(redis_server, tmp_path):
    p, gw = _start_gateway(tmp_path, REDIS_URL=redis_server.url)
    try:
        code, out = _run(gw, "--skip-burst")      # UI is a fake host that nothing serves
    finally:
        p.terminate()
        p.wait(10)
    assert _row(out, "frontend URL answers").startswith("FAIL") and code == 1


def test_memory_backend_fails_the_redis_row_and_exit_code_is_nonzero(tmp_path):
    p, url = _start_gateway(tmp_path, REDIS_URL="")
    try:
        code, out = _run(url, "--skip-burst")
    finally:
        p.terminate()
        p.wait(10)
    assert _row(out, "state_backend is redis").startswith("FAIL")
    assert "state_backend=memory" in out
    assert _row(out, "per-IP rate limit").startswith("SKIP")
    assert code == 1


def test_wrong_allowed_origins_fails_cors_row(redis_server, tmp_path):
    p, url = _start_gateway(tmp_path, REDIS_URL=redis_server.url, ALLOWED_ORIGINS="https://other.example.test")
    try:
        code, out = _run(url, "--skip-burst")
    finally:
        p.terminate()
        p.wait(10)
    assert _row(out, "CORS: frontend origin allowed").startswith("FAIL")
    assert _row(out, "wrong origin is refused").startswith("PASS")
    assert code == 1


def test_script_never_sends_credentials_or_reads_secret_env():
    text = SCRIPT.read_text()
    for forbidden in ("Authorization", "x-chaos-token", "GATEWAY_API_KEY", "CHAOS_TOKEN", "ADMIN_TOKEN",
                      "GROQ", "GEMINI", ".env"):
        assert forbidden.lower() not in text.lower().replace("no authorization", ""), forbidden


def test_secret_pattern_catches_typical_key_shapes_and_ignores_normal_text():
    import re
    line = next(ln for ln in SCRIPT.read_text().splitlines() if ln.startswith("PATTERN="))
    pattern = line.split("'", 2)[1]
    leaks = ["gsk_" + "a" * 30, "AIza" + "B" * 35, "sk-" + "c" * 30, "rediss://default:pw123@host.io:6379",
             "Authorization: Bearer " + "d" * 30, "-----BEGIN " + "RSA PRIVATE KEY-----", "x.upstash.io"]
    clean = ["x-served-by: mock-a", '{"state_backend":"redis"}', "redis_up 1.0", "retry-after: 12"]
    for text in leaks:
        assert re.search(pattern, text), text
    for text in clean:
        assert not re.search(pattern, text), text
