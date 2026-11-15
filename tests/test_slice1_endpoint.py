"""Slice 1: endpoint, required headers, x-served-by."""
import pytest
from fastapi.testclient import TestClient

from core.headers import missing_header
from main import create_app
from tests.conftest import BODY, HEADERS, FakeProvider


def client(settings, providers):
    return TestClient(create_app(settings, providers=providers))


def test_missing_header_helper():
    assert missing_header(HEADERS) is None
    assert missing_header({"x-tenant": "a", "x-feature": "b"}) == "x-request-id"
    # blank values count as missing
    assert missing_header({**HEADERS, "x-tenant": "  "}) == "x-tenant"


@pytest.mark.parametrize("name", ["x-tenant", "x-feature", "x-request-id"])
def test_400_names_the_missing_header(settings, name):
    c = client(settings, [FakeProvider("p1")])
    headers = {k: v for k, v in HEADERS.items() if k != name}
    r = c.post("/v1/chat/completions", json=BODY, headers=headers)
    assert r.status_code == 400
    assert name in r.json()["error"]["message"]


def test_success_sets_x_served_by(settings):
    c = client(settings, [FakeProvider("p1", ["hello"])])
    r = c.post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 200
    assert r.headers["x-served-by"] == "p1"
    assert r.headers["x-request-id"] == "req-1"
    assert r.json()["choices"][0]["message"]["content"] == "hello"


def test_body_must_have_messages(settings):
    c = client(settings, [FakeProvider("p1")])
    r = c.post("/v1/chat/completions", json={"model": "x"}, headers=HEADERS)
    assert r.status_code == 400


def test_health_and_ready(settings):
    c = client(settings, [FakeProvider("p1")])
    assert c.get("/health").json() == {"status": "ok"}
    r = c.get("/ready")
    assert r.status_code == 200
