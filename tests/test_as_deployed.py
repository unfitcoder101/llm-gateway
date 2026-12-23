"""Security checks against the app configured EXACTLY like render.yaml (no admin token, public defaults).

The env is built from render.yaml's own `value:` entries; every `sync: false` variable gets a fake secret.
.env is never read (load_dotenv is disabled) and no real provider is ever called (their chat/stream are
patched to fail the test if reached). If you add a route or an env var, update the inventory/render.yaml.
"""
from pathlib import Path

import dotenv
import pytest
import yaml
from fastapi.testclient import TestClient

from config import Settings
from main import create_app
from providers.openai_compat import OpenAICompatProvider

FAKE = {"REDIS_URL": "", "GATEWAY_API_KEY": "gw-secret-AAAAAAAAAAAA", "CHAOS_TOKEN": "chaos-secret-BBBBBBBB",
        "ALLOWED_ORIGINS": "https://llm-gateway-ui.vercel.app", "GROQ_API_KEY": "groq-secret-CCCCCCCC",
        "GEMINI_API_KEY": "gemini-secret-DDDDDDDD"}
SECRETS = [v for k, v in FAKE.items() if k in ("GATEWAY_API_KEY", "CHAOS_TOKEN", "GROQ_API_KEY", "GEMINI_API_KEY")]
H = {"x-tenant": "pub", "x-feature": "ui", "x-request-id": "d-1"}
ORIGIN = FAKE["ALLOWED_ORIGINS"]


def render_env() -> dict:
    spec = yaml.safe_load(Path("render.yaml").read_text())
    env = {}
    for item in spec["services"][0]["envVars"]:
        env[item["key"]] = str(item["value"]) if "value" in item else FAKE.get(item["key"], "")
    env.setdefault("TRACE_DB", ":memory:")
    env["TRACE_DB"] = ":memory:"                     # the Dockerfile sets a path; tests must not write one
    return env


@pytest.fixture
def real_calls(monkeypatch):
    calls = []

    async def boom(self, *a, **k):
        calls.append(self.name)
        raise AssertionError("a REAL provider was called")

    async def boom_stream(self, *a, **k):
        calls.append(self.name)
        raise AssertionError("a REAL provider was called")
        yield  # pragma: no cover

    monkeypatch.setattr(OpenAICompatProvider, "chat", boom)
    monkeypatch.setattr(OpenAICompatProvider, "stream", boom_stream)
    return calls


def deployed(monkeypatch, **extra):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)          # never read .env
    for k in ("ADMIN_TOKEN", "TENANT_KEYS", "ROUTING_MODE", "CACHE_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {**render_env(), **extra}.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    return TestClient(create_app(s)), s


def test_render_yaml_defaults_are_the_safe_ones(monkeypatch):
    c, s = deployed(monkeypatch)
    assert s.admin_token == "" and s.demo_use_real_providers is False and s.tenant_keys == {}
    assert s.rate_limit_per_min == 30 and s.daily_cap == 500 and s.guardrail_mode in ("flag", "block")
    kinds = {p["name"]: p["kind"] for p in c.get("/status", headers=H).json()["providers"]}
    assert kinds["groq"] == "real" and kinds["mock-a"] == "mock"      # real ones exist (keys set) but are locked


ADMIN_ROUTES = [("GET", "/admin/proxy-diagnostics"), ("GET", "/trace/d-1"), ("GET", "/runs"), ("GET", "/runs/r1"), ("GET", "/runs/r1/diagnosis"),
                ("POST", "/runs/r1/events"), ("GET", "/rollouts"), ("POST", "/rollouts/demo-json")]


@pytest.mark.parametrize("auth", [{}, {"authorization": "Bearer " + FAKE["GATEWAY_API_KEY"]},
                                  {"authorization": "Bearer " + FAKE["CHAOS_TOKEN"]},
                                  {"authorization": "Bearer nope"}, {"x-admin-token": ""}, {"x-admin-token": "x"},
                                  {"x-tenant-key": "x"}])
def test_admin_trace_run_and_rollout_endpoints_refuse_everyone_without_an_admin_token(monkeypatch, auth):
    c, _ = deployed(monkeypatch)
    for method, path in ADMIN_ROUTES:
        r = c.request(method, path, headers={**H, **auth}, json={"kind": "x", "step": 1})
        assert r.status_code == 401, (method, path, auth, r.status_code)


def test_route_inventory_has_no_unexpected_endpoint_and_no_eval_endpoint(monkeypatch):
    c, _ = deployed(monkeypatch)
    got = {(m, r.path) for r in c.app.routes if hasattr(r, "methods") for m in r.methods if m not in ("HEAD", "OPTIONS")}
    public = {("GET", "/health"), ("GET", "/ready"), ("GET", "/status"), ("GET", "/metrics"),
              ("POST", "/chaos/{provider}"), ("POST", "/v1/chat/completions"), ("POST", "/demo/agent-run"),
              ("POST", "/demo/canary"), ("GET", "/public/canary"), ("GET", "/demo/options"),
              ("GET", "/public/runs"), ("GET", "/public/runs/{run_id}")}
    protected = {("GET", "/admin/proxy-diagnostics"), ("GET", "/trace/{request_id}"), ("GET", "/runs"), ("GET", "/runs/{run_id}"),
                 ("GET", "/runs/{run_id}/diagnosis"), ("POST", "/runs/{run_id}/events"), ("GET", "/rollouts"),
                 ("POST", "/rollouts/{name}")}
    docs = {(m, p) for m, p in got if p in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")}
    assert got - docs == public | protected, (got - docs) ^ (public | protected)
    for p in ("/evals", "/eval", "/admin", "/admin/evals"):                  # evals are a CLI, not an HTTP surface
        assert c.get(p, headers=H).status_code == 404


def test_tenant_keys_isolate_traces_and_the_public_gets_nothing(monkeypatch, real_calls):
    c, _ = deployed(monkeypatch, TENANT_KEYS="alice:key-alice-1234,bob:key-bob-5678")
    r = c.post("/v1/chat/completions", headers={**H, "x-tenant": "alice", "x-request-id": "alice-1",
                                                "x-tenant-key": "key-alice-1234"},
               json={"messages": [{"role": "user", "content": "private alice prompt"}]})
    assert r.status_code == 200
    assert c.get("/trace/alice-1", headers={"authorization": "Bearer key-alice-1234"}).status_code == 200
    assert c.get("/trace/alice-1", headers={"authorization": "Bearer key-bob-5678"}).status_code == 404
    assert c.get("/trace/alice-1").status_code == 401
    assert c.get("/runs", headers={"authorization": "Bearer key-bob-5678"}).json() == {"runs": []}
    assert c.get("/rollouts", headers={"authorization": "Bearer key-alice-1234"}).status_code == 401   # tenants are not admins
    assert not real_calls


def test_public_callers_only_reach_mocks_even_with_a_valid_gateway_key(monkeypatch, real_calls):
    c, _ = deployed(monkeypatch)
    body = {"messages": [{"role": "user", "content": "hi"}]}
    for auth in ({}, {"authorization": "Bearer wrong"}, {"authorization": "Bearer " + FAKE["GATEWAY_API_KEY"]}):
        r = c.post("/v1/chat/completions", headers={**H, **auth}, json=body)
        assert r.status_code == 200 and r.headers["x-served-by"].startswith("mock"), auth      # flag is false
    s = c.post("/v1/chat/completions", headers=H, json={**body, "stream": True})
    assert s.status_code == 200 and s.headers["x-served-by"].startswith("mock")
    t = c.post("/v1/chat/completions", headers=H, json={**body, "tools": [{"type": "function"}]})
    assert t.status_code == 400 and t.json()["error"]["type"] == "tools_not_allowed"
    assert not real_calls


def test_clamps_and_rate_limits_apply_as_deployed(monkeypatch, real_calls):
    c, s = deployed(monkeypatch)
    big = {"messages": [{"role": "user", "content": "x" * (s.max_input_chars + 1)}]}
    assert c.post("/v1/chat/completions", headers=H, json=big).status_code == 413
    many = {"messages": [{"role": "user", "content": "y"}] * 51}
    assert c.post("/v1/chat/completions", headers=H, json=many).status_code == 413
    ok = {"messages": [{"role": "user", "content": "hi"}]}
    codes = [c.post("/v1/chat/completions", headers={**H, "x-request-id": f"rl{i}"}, json=ok).status_code
             for i in range(s.rate_limit_per_min + 3)]
    assert codes.count(429) >= 3 and codes[0] == 200
    r = c.post("/v1/chat/completions", headers={**H, "x-request-id": "rlx"}, json=ok)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    assert not real_calls


def test_public_ui_flow_works_without_any_admin_token_and_leaks_no_secret(monkeypatch, real_calls):
    c, _ = deployed(monkeypatch)
    pre = c.options("/v1/chat/completions", headers={"origin": ORIGIN, "access-control-request-method": "POST",
                                                     "access-control-request-headers": "x-tenant,x-feature,x-request-id,content-type"})
    assert pre.headers.get("access-control-allow-origin") == ORIGIN
    bad = c.options("/v1/chat/completions", headers={"origin": "https://evil.example", "access-control-request-method": "POST"})
    assert "access-control-allow-origin" not in bad.headers
    assert "x-chaos-token" not in pre.headers.get("access-control-allow-headers", "").lower()
    bodies = []
    for method, path, kw in [
        ("GET", "/health", {}), ("GET", "/ready", {}), ("GET", "/status", {"headers": H}), ("GET", "/metrics", {}),
        ("POST", "/chaos/mock-a?mode=fail", {"headers": {**H, "origin": ORIGIN}}),
        ("POST", "/chaos/mock-a?mode=ok", {"headers": H}),
        ("GET", "/demo/options", {}), ("POST", "/demo/agent-run?task=copy-1&scenario=provider_down&protections=on", {}),
        ("POST", "/demo/canary", {}), ("GET", "/public/runs", {}), ("GET", "/public/canary", {}),
    ]:
        r = c.request(method, path, **kw)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
        bodies.append(r.text)
    runs = c.get("/public/runs").json()["runs"]
    assert c.get(f"/public/runs/{runs[0]['id']}").status_code == 200
    # chaos on a REAL provider needs the chaos token, which the browser cannot send
    assert c.post("/chaos/groq?mode=fail", headers=H).status_code in (401, 403)
    for text in bodies:
        for secret in SECRETS:
            assert secret not in text
    assert not real_calls


def test_public_demo_data_is_mock_and_sanitized(monkeypatch, real_calls):
    c, _ = deployed(monkeypatch)
    run = c.post("/demo/agent-run?task=copy-1&scenario=none&protections=on").json()
    assert run["label"] == "simulated, mock providers"
    served = {s["served_by"] for s in run["steps"] if s["served_by"]}
    assert served and all("mock" in name for name in served)
    assert "/Users/" not in str(run) and "tmp" not in str(run["task"])
    assert not real_calls


def test_every_render_env_var_is_read_by_the_app_and_documented():
    keys = [i["key"] for i in yaml.safe_load(Path("render.yaml").read_text())["services"][0]["envVars"]]
    config_src = Path("config.py").read_text() + Path("main.py").read_text()
    deploy = Path("docs/DEPLOY.md").read_text()
    for k in keys:
        if k != "PORT":                                  # PORT is read by the Docker CMD, not by Settings
            assert f'"{k}"' in config_src, f"{k} is in render.yaml but not read by the app"
        assert k in deploy, f"{k} is in render.yaml but not documented in docs/DEPLOY.md"
