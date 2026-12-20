"""The Docker image must contain everything the app imports at runtime (checked WITHOUT Docker).

Copies exactly what the Dockerfile COPYs into a temp dir (as a read-only tree, like /app for a
non-root user), then starts the app from there with only the installed dependencies on the path and
exercises the lazy imports (demo endpoints, router, prompts, guardrails, trace DB).
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

CHECK = r'''
import json, os, sys
sys.dont_write_bytecode = True
from fastapi.testclient import TestClient
import main
from config import Settings
s = Settings.from_env()
s.provider_order = ["mock-a", "mock-b"]; s.redis_url = ""; s.rate_limit_per_min = 10**6
s.routing_mode = "complexity"; s.cache_enabled = True
w = "ml/weights/router.json"
if os.path.exists(w): s.router_weights = w; s.routing_mode = "ml"
app = main.create_app(s)
c = TestClient(app)
H = {"x-tenant": "t", "x-feature": "f", "x-request-id": "img-1"}
out = {"trace_db": s.trace_db}
r = c.post("/v1/chat/completions", headers=H, json={"messages": [{"role": "user", "content": "ping"}], "temperature": 0})
out["chat"] = r.status_code; out["guardrail"] = r.headers.get("x-guardrail"); out["route"] = r.headers.get("x-routing-reason")
out["options"] = c.get("/demo/options").status_code
out["agent_run"] = c.post("/demo/agent-run?task=copy-1&scenario=provider_down&protections=on").json()["passed"]
out["canary"] = c.post("/demo/canary").json()["rolled_back_after_request"] is not None
out["prompt"] = c.post("/v1/chat/completions", headers={**H, "x-request-id": "img-2", "x-prompt": "demo-json"},
                       json={"messages": [{"role": "user", "content": "q"}]}).status_code
out["metrics"] = c.get("/metrics").status_code
print("RESULT " + json.dumps(out))
'''


def dockerfile_copies():
    """[(sources, dest)] from the Dockerfile's COPY lines, excluding requirements.txt."""
    out = []
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        m = re.match(r"COPY\s+(.+)\s+(\S+)$", line.strip())
        if m and "requirements" not in m.group(1):
            out.append((m.group(1).split(), m.group(2)))
    return out


def build_tree(dest: Path):
    for srcs, d in dockerfile_copies():
        target = dest / d
        target.mkdir(parents=True, exist_ok=True)
        for s in srcs:
            p = ROOT / s
            if p.is_dir():
                shutil.copytree(p, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy(p, target)


def make_readonly(root: Path):
    for p in [root, *root.rglob("*")]:
        mode = p.stat().st_mode
        p.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def make_writable(root: Path):
    for p in [root, *root.rglob("*")]:
        p.chmod(p.stat().st_mode | stat.S_IWUSR)


@pytest.fixture
def image(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    build_tree(app)
    make_readonly(app)
    yield app
    make_writable(app)


def run_check(app: Path, data_dir: Path | None, extra_env=None):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "HOME": str(app.parent)})
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "GATEWAY_API_KEY", "ADMIN_TOKEN"):
        env.pop(k, None)
    if data_dir is not None:
        env["TRACE_DB"] = str(data_dir / "traces.db")
    env.update(extra_env or {})
    return subprocess.run([sys.executable, "-c", CHECK], cwd=app, env=env, capture_output=True, text=True, timeout=120)


def test_dockerfile_copies_every_runtime_package():
    """Every top-level package main.py can import (directly or lazily) is copied."""
    copied = {Path(src).parts[0].split(".")[0] for srcs, _ in dockerfile_copies() for src in srcs}
    for needed in ("config", "main", "core", "providers", "forensics", "agent", "bench", "ml", "evals"):
        assert needed in copied, needed
    assert (ROOT / "ml" / "features.py").exists()


def test_app_runs_from_a_readonly_copy_with_a_writable_data_dir(image, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    r = run_check(image, data)
    assert r.returncode == 0, r.stderr[-1500:]
    out = json.loads(r.stdout.split("RESULT ", 1)[1])
    assert out["chat"] == 200 and out["options"] == 200 and out["agent_run"] is True
    assert out["canary"] is True and out["prompt"] == 200 and out["metrics"] == 200
    assert out["guardrail"] == "pass" and out["route"]


def test_unwritable_trace_path_degrades_to_memory_instead_of_crashing(image, tmp_path):
    """Default TRACE_DB is relative ('traces.db') and /app is read-only for the non-root user."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can write to a read-only directory, so the path is never unwritable (found by running CI's job in a root container)")
    r = run_check(image, None)
    assert r.returncode == 0, r.stderr[-1500:]
    assert "RESULT" in r.stdout
    assert "falling back to in-memory" in (r.stderr + r.stdout)
