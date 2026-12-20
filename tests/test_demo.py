"""Public demo endpoint: mock-only, simulated, isolated from real state."""
from fastapi.testclient import TestClient

from main import create_app
from tests.conftest import FakeProvider


def client(settings):
    return TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))


def test_demo_run_recovers_with_protections_and_fails_without(settings):
    c = client(settings)
    on = c.post("/demo/agent-run?task=copy-1&scenario=provider_down&protections=on").json()
    off = c.post("/demo/agent-run?task=copy-1&scenario=provider_down&protections=off").json()
    assert on["passed"] and on["label"] == "simulated, mock providers"
    assert any(a["outcome"] != "ok" for s in on["steps"] for a in s["attempts"])   # a failure happened and was healed
    assert on["diagnosis"]["outcome"] == "recovered"
    assert not off["passed"] and off["diagnosis"]["outcome"] == "failed"
    f = off["diagnosis"]["first_observed_failure"]
    assert f["step"] == 1 and f["kind"] == "http_error"
    assert all(i["status"] == "inferred" and i["confirmed"] is False for i in off["diagnosis"]["inferred_causes"])


def test_demo_uses_a_private_gateway_and_does_not_touch_the_real_state(settings):
    app = create_app(settings, providers=[FakeProvider("mock-a")])
    c = TestClient(app)
    c.post("/demo/agent-run?task=copy-1&scenario=provider_down&protections=off")
    assert app.state.traces.run_ids() == []                                   # nothing in the main trace DB
    assert c.get("/status").json()["providers"][0]["chaos"] == "ok"            # shared chaos switch unchanged
    assert all(p["breaker"] == "closed" for p in c.get("/status").json()["providers"])


def test_public_run_listing_and_lookup(settings):
    c = client(settings)
    r = c.post("/demo/agent-run?task=sum-1&scenario=none&protections=on").json()
    assert c.get("/public/runs").json()["runs"][0]["id"] == r["id"]
    assert c.get(f"/public/runs/{r['id']}").json()["task"]["id"] == "sum-1"
    assert c.get("/public/runs/nope").status_code == 404
    assert "gsk_" not in str(r) and "authorization" not in str(r).lower()


def test_demo_rejects_unknown_inputs_and_is_rate_limited(settings):
    settings.rate_limit_per_min = 3
    c = client(settings)
    assert c.post("/demo/agent-run?task=nope").status_code == 400
    assert c.post("/demo/agent-run?scenario=nope").status_code == 400
    assert c.post("/demo/agent-run?task=copy-1&scenario=none").status_code == 200
    assert c.post("/demo/agent-run?task=copy-1&scenario=none").status_code == 429
    assert c.get("/demo/options").json()["scenarios"][0] == "none"


def test_demo_canary_rolls_back_the_bad_prompt(settings):
    c = client(settings)
    assert c.get("/public/canary").json()["rolled_back_after_request"] is None
    r = c.post("/demo/canary").json()
    assert r["label"] == "simulated, mock providers" and r["rollout"]["status"] == "rolled_back"
    assert r["rolled_back_after_request"] and r["rolled_back_after_request"] < r["requests"]
    assert r["rollout"]["variants"]["v1"]["ok_rate"] == 1.0 and r["rollout"]["variants"]["v2"]["ok_rate"] == 0.0
    assert r["timeline"][-1]["variant"] == "v1"
    assert c.get("/public/canary").json()["rolled_back_after_request"] == r["rolled_back_after_request"]
