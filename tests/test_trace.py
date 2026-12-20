"""Run tracing: x-run-id/x-step grouping, redaction, tenant isolation, admin protection."""
import pytest
from fastapi.testclient import TestClient

from core.errors import SERVER_ERROR, ProviderError
from core.redact import redact, snippet
from main import create_app
from tests.conftest import BODY, FakeProvider

ADMIN = {"authorization": "Bearer adm"}


@pytest.fixture
def make(settings):
    settings.admin_token = "adm"
    settings.tenant_keys = {"acme": "k-acme", "beta": "k-beta"}

    def _make(providers=None):
        providers = providers or [FakeProvider("mock-a")]
        return TestClient(create_app(settings, providers=providers))
    return _make


KEYS = {"acme": "k-acme", "beta": "k-beta"}


def hdr(tenant, rid, run=None, step=None):
    h = {"x-tenant": tenant, "x-feature": "agent", "x-request-id": rid, "x-tenant-key": KEYS[tenant]}
    if run:
        h["x-run-id"] = run
    if step is not None:
        h["x-step"] = str(step)
    return h


def test_run_groups_steps_in_order_with_attempts(make):
    c = make([FakeProvider("mock-a", [ProviderError("mock-a", SERVER_ERROR, 503)] * 2),
              FakeProvider("mock-b")])
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "r2", "run1", 2))
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "r1", "run1", 1))
    run = c.get("/runs/run1", headers=ADMIN).json()
    assert [s["step"] for s in run["steps"]] == [1, 2]
    first = c.get("/trace/r2", headers=ADMIN).json()
    assert [a["outcome"] for a in first["attempts"]] == ["server_error", "server_error", "ok"]
    assert first["served_by"] == "mock-b" and first["status"] == 200
    assert first["route"]["failovers"] == 1


def test_failed_request_is_traced_with_error_type(make):
    c = make([FakeProvider("mock-a", [ProviderError("mock-a", SERVER_ERROR, 503)] * 2)])
    r = c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "bad", "run9", 1))
    assert r.status_code == 503
    t = c.get("/trace/bad", headers=ADMIN).json()
    assert t["status"] == 503 and t["error_type"] == "all_providers_down"


def test_prompt_is_redacted_by_default(make):
    c = make()
    body = {"messages": [{"role": "user", "content": "mail bob@example.com key gsk_" + "a" * 30}]}
    c.post("/v1/chat/completions", json=body, headers=hdr("acme", "red1", "run2", 1))
    t = c.get("/trace/red1", headers=ADMIN).json()
    assert t["prompt_full"] is None
    assert "bob@example.com" not in t["prompt_snippet"] and "gsk_" not in t["prompt_snippet"]
    assert len(t["prompt_hash"]) == 16


def test_full_prompt_only_with_flag(settings):
    settings.admin_token, settings.trace_full_prompts = "adm", True
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "f1", "run3", 1))
    assert "hi" in c.get("/trace/f1", headers=ADMIN).json()["prompt_full"]


def test_endpoints_closed_without_a_token(make):
    c = make()
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "p1", "run4", 1))
    for url in ("/trace/p1", "/runs", "/runs/run4"):
        assert c.get(url).status_code == 401
        assert c.get(url, headers={"authorization": "Bearer wrong"}).status_code == 401


def test_endpoints_closed_when_no_token_configured(settings):
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    assert c.get("/runs", headers={"authorization": "Bearer "}).status_code == 401


def test_tenant_can_read_only_its_own_traces(make):
    c = make()
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "a1", "runA", 1))
    c.post("/v1/chat/completions", json=BODY, headers=hdr("beta", "b1", "runB", 1))
    acme = {"authorization": "Bearer k-acme"}
    assert c.get("/trace/a1", headers=acme).status_code == 200
    assert c.get("/trace/b1", headers=acme).status_code == 404   # looks like "missing"
    assert c.get("/runs/runB", headers=acme).status_code == 404
    assert [r["run_id"] for r in c.get("/runs", headers=acme).json()["runs"]] == ["runA"]
    assert len(c.get("/runs", headers=ADMIN).json()["runs"]) == 2


def test_events_are_attached_to_the_run(make):
    c = make()
    c.post("/v1/chat/completions", json=BODY, headers=hdr("acme", "e1", "runE", 1))
    r = c.post("/runs/runE/events", headers={**ADMIN, "x-tenant": "acme"},
               json={"kind": "tool_error", "step": 1, "detail": {"tool": "read_file"}})
    assert r.status_code == 200
    ev = c.get("/runs/runE", headers=ADMIN).json()["events"]
    assert ev[0]["kind"] == "tool_error" and ev[0]["detail"]["tool"] == "read_file"


@pytest.mark.parametrize("h", [{"x-run-id": "a b"}, {"x-run-id": "r", "x-step": "x"},
                               {"x-step": "3"}])
def test_bad_run_headers_are_400(make, h):
    c = make()
    r = c.post("/v1/chat/completions", json=BODY, headers={**hdr("acme", "z"), **h})
    assert r.status_code == 400 and r.json()["error"]["type"] == "bad_header"


def test_redact_helpers():
    assert redact("a@b.co and 4111111111111111") == "[EMAIL] and [NUMBER]"
    assert len(snippet([{"role": "user", "content": "x" * 500}])) <= 80
