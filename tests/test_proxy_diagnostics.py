"""The diagnostic is closed by default and never returns raw addresses."""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.proxy_diagnostics import register_proxy_diagnostics


def make_client(admin_token=""):
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        admin_token=admin_token, tenant_keys={"alice": "tenant-key"},
        trust_proxy_headers=True, proxy_hops=2,
    )
    register_proxy_diagnostics(app)
    return TestClient(app)


def test_proxy_route_is_visible_to_inventory():
    c = make_client()
    routes = {(m, r.path) for r in c.app.routes if hasattr(r, "methods") for m in r.methods}
    assert ("GET", "/admin/proxy-diagnostics") in routes


def test_proxy_diagnostics_requires_admin():
    for token in ("", "tenant-key", "wrong-key"):
        c = make_client("admin-test-key")
        assert c.get("/admin/proxy-diagnostics", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert make_client().get("/admin/proxy-diagnostics").status_code == 401


def test_proxy_diagnostics_masks_addresses_and_identifies_test_markers():
    c = make_client("admin-test-key")
    headers = {
        "Authorization": "Bearer admin-test-key",
        "X-Forwarded-For": "192.0.2.11, 8.8.8.8, 1.1.1.1",
        "CF-Connecting-IP": "8.8.8.8",
        "True-Client-IP": "8.8.8.8",
        "X-Real-IP": "not an address",
    }
    r = c.get("/admin/proxy-diagnostics", headers=headers)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    d = r.json()
    chain = d["forwarded_for"][0]
    assert chain[0] == "test-a" and d["selected"] == chain[1]
    assert d["cf_connecting_ip"] == d["true_client_ip"] == chain[1]
    assert d["x_real_ip"] == "invalid-ip"
    assert all(raw not in r.text for raw in ("8.8.8.8", "1.1.1.1", "admin-test-key", "192.0.2.11"))
