"""SSE streaming: contract shape, failover only before commit, no duplicates, interruption,
stalls and client cancellation."""
import asyncio
import json
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from core.errors import AUTH, SERVER_ERROR, ProviderError
from core.protect import ConcurrencyLimiter
from core.streaming import open_stream, sse_events
from main import create_app
from providers.mock import MockProvider
from tests.conftest import HEADERS, PUBLIC_HEADERS

BODY = {"messages": [{"role": "user", "content": "hi"}], "stream": True}


class SP:
    """Scripted streaming provider. `plan` is a list of chunk strings or exceptions/'STALL'."""
    is_real = False

    def __init__(self, name, plan=("a ", "b ", "c")):
        self.name, self.plan = name, list(plan)
        self.calls = self.closed = 0

    async def chat(self, body):
        raise AssertionError("non-streaming not used")

    async def stream(self, body):
        self.calls += 1
        try:
            for item in self.plan:
                if isinstance(item, Exception):
                    raise item
                if item == "STALL":
                    await asyncio.sleep(3600)
                if isinstance(item, (int, float)):
                    await asyncio.sleep(item)
                    continue
                yield item
        finally:
            self.closed += 1


def app_for(settings, providers, **over):
    for k, v in over.items():
        setattr(settings, k, v)
    return create_app(settings, providers=providers)


def read_sse(c, headers=PUBLIC_HEADERS, body=BODY):
    with c.stream("POST", "/v1/chat/completions", json=body, headers=headers) as r:
        lines = [ln for ln in r.iter_lines() if ln]
        return r, lines


def events(lines):
    return [ln[6:] for ln in lines if ln.startswith("data: ")]


def text_of(lines):
    out = ""
    for e in events(lines):
        if e != "[DONE]":
            d = json.loads(e)
            if "choices" in d:
                out += d["choices"][0]["delta"].get("content") or ""
    return out


# ---------------- contract ----------------

def test_stream_matches_openai_chunk_shape(settings):
    c = TestClient(app_for(settings, [SP("mock-a")]))
    r, lines = read_sse(c)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["x-served-by"] == "mock-a" and r.headers["cache-control"] == "no-cache"
    ev = events(lines)
    assert ev[-1] == "[DONE]"
    chunks = [json.loads(e) for e in ev[:-1]]
    assert all(ch["object"] == "chat.completion.chunk" and ch["id"] == chunks[0]["id"] for ch in chunks)
    assert chunks[0]["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    assert [ch["choices"][0]["finish_reason"] for ch in chunks[:-1]] == [None] * (len(chunks) - 1)
    assert chunks[-1]["choices"][0] == {"index": 0, "delta": {}, "finish_reason": "stop"}
    assert text_of(lines) == "a b c"


def test_non_stream_response_matches_openai_chat_shape(settings):
    c = TestClient(create_app(settings, providers=[MockProvider("mock-a", latency_s=0)]))
    r = c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]},
               headers=PUBLIC_HEADERS)
    d = r.json()
    assert d["object"] == "chat.completion" and d["id"] and d["model"] == "mock"
    msg = d["choices"][0]
    assert msg["index"] == 0 and msg["finish_reason"] == "stop"
    assert msg["message"]["role"] == "assistant" and msg["message"]["content"].startswith("[mock]")


def test_real_mock_provider_streams_the_same_text_as_chat(settings):
    mp = MockProvider("mock-a", latency_s=0, chunk_delay_s=0)
    c = TestClient(create_app(settings, providers=[mp]))
    _, lines = read_sse(c)
    full = c.post("/v1/chat/completions", json={"messages": BODY["messages"]}, headers=PUBLIC_HEADERS)
    assert text_of(lines) == full.json()["choices"][0]["message"]["content"]


# ---------------- failover only before commit ----------------

def test_failover_before_first_chunk_is_invisible_to_the_client(settings):
    a = SP("mock-a", [ProviderError("mock-a", SERVER_ERROR, 503)])
    b = SP("mock-b", ["x ", "y"])
    c = TestClient(app_for(settings, [a, b], retries_per_provider=0))
    r, lines = read_sse(c)
    assert r.headers["x-served-by"] == "mock-b" and text_of(lines) == "x y"
    assert a.calls == 1 and b.calls == 1


def test_slow_first_chunk_fails_over_after_ttft_timeout(settings):
    a, b = SP("mock-a", ["STALL"]), SP("mock-b", ["ok"])
    c = TestClient(app_for(settings, [a, b], retries_per_provider=0, stream_ttft_timeout_s=0.1))
    r, lines = read_sse(c)
    assert r.headers["x-served-by"] == "mock-b" and text_of(lines) == "ok"
    assert a.closed == 1                       # the stalled provider stream was closed


def test_mid_stream_break_never_fails_over_and_never_duplicates(settings):
    a = SP("mock-a", ["one ", "two ", ProviderError("mock-a", SERVER_ERROR, 503)])
    b = SP("mock-b", ["ONE ", "TWO ", "THREE"])
    app = app_for(settings, [a, b])
    c = TestClient(app)
    r, lines = read_sse(c)
    assert text_of(lines) == "one two "                       # exactly A's partial output, once
    assert b.calls == 0                                       # B was never asked
    ev = events(lines)
    assert json.loads(ev[-2])["error"]["type"] == "stream_interrupted" and ev[-1] == "[DONE]"
    assert "stop" not in "".join(ev)                           # no finish_reason: client can see it is cut short
    m = app.state.metrics.registry
    assert m.get_sample_value("gateway_stream_interrupted_total") == 1
    assert m.get_sample_value("gateway_streams_total", {"outcome": "interrupted"}) == 1
    trace = app.state.traces.get_request("req-1")
    assert trace["error_type"] == "stream_interrupted" and trace["status"] == 200
    assert trace["ttft_ms"] is not None


def test_stalled_provider_mid_stream_is_cut_off_by_idle_timeout(settings):
    a = SP("mock-a", ["one ", "STALL"])
    app = app_for(settings, [a], stream_idle_timeout_s=0.1)
    c = TestClient(app)
    t0 = time.perf_counter()
    r, lines = read_sse(c)
    assert time.perf_counter() - t0 < 2
    assert text_of(lines) == "one " and "stream_interrupted" in lines[-2]
    assert a.closed == 1


def test_interruption_counts_against_the_breaker(settings):
    a = SP("mock-a", ["x", ProviderError("mock-a", SERVER_ERROR, 503)])
    app = app_for(settings, [a, SP("mock-b", ["ok"])])
    c = TestClient(app)
    for i in range(6):
        read_sse(c, headers={**PUBLIC_HEADERS, "x-request-id": f"r{i}"})
    status = {p["name"]: p for p in c.get("/status").json()["providers"]}
    assert status["mock-a"]["breaker"] == "open"
    r, lines = read_sse(c, headers={**PUBLIC_HEADERS, "x-request-id": "after"})
    assert r.headers["x-served-by"] == "mock-b"     # now routed around the broken provider


def test_all_providers_failing_before_commit_gives_a_normal_json_503(settings):
    boom = ProviderError("mock-a", SERVER_ERROR, 503)
    c = TestClient(app_for(settings, [SP("mock-a", [boom]), SP("mock-b", [boom])], retries_per_provider=0))
    r = c.post("/v1/chat/completions", json=BODY, headers=PUBLIC_HEADERS)
    assert r.status_code == 503 and r.json()["error"]["type"] == "all_providers_down"


def test_auth_error_before_commit_does_not_fail_over(settings):
    a = SP("mock-a", [ProviderError("mock-a", AUTH, 401)])
    b = SP("mock-b", ["x"])
    c = TestClient(app_for(settings, [a, b]))
    r = c.post("/v1/chat/completions", json=BODY, headers=PUBLIC_HEADERS)
    assert r.status_code == 502 and b.calls == 0


# ---------------- policy ----------------

def test_public_streams_reach_mocks_only(settings):
    class RealSP(SP):
        is_real = True
    groq, mock = RealSP("groq", ["REAL"]), SP("mock-a", ["m"])
    c = TestClient(app_for(settings, [groq, mock]))
    r, lines = read_sse(c)
    assert r.headers["x-served-by"] == "mock-a" and groq.calls == 0
    r, lines = read_sse(c, headers={**HEADERS, "x-request-id": "t"})
    assert r.headers["x-served-by"] == "groq"                  # trusted caller may stream a real one


def test_idempotency_key_with_stream_is_rejected(settings):
    c = TestClient(app_for(settings, [SP("mock-a")]))
    r = c.post("/v1/chat/completions", json=BODY, headers={**PUBLIC_HEADERS, "idempotency-key": "k"})
    assert r.status_code == 400 and r.json()["error"]["type"] == "idempotency_unsupported"


def test_chaos_break_and_stall_modes_on_the_mock(settings):
    mp = MockProvider("mock-a", latency_s=0, chunk_delay_s=0)
    app = app_for(settings, [mp], stream_idle_timeout_s=0.1)
    c = TestClient(app)
    c.post("/chaos/mock-a?mode=break")
    _, lines = read_sse(c)
    assert "stream_interrupted" in lines[-2] and len(text_of(lines).split()) == 2
    c.post("/chaos/mock-a?mode=stall")
    _, lines = read_sse(c, headers={**PUBLIC_HEADERS, "x-request-id": "r2"})
    assert "stream_interrupted" in lines[-2]
    c.post("/chaos/mock-a?mode=ok")
    _, lines = read_sse(c, headers={**PUBLIC_HEADERS, "x-request-id": "r3"})
    assert "stream_interrupted" not in "".join(lines) and text_of(lines).startswith("[mock]")


# ---------------- cancellation ----------------

async def test_client_leaving_closes_the_provider_stream_and_frees_the_slot():
    p = SP("mock-a", ["a ", 0.01, "b ", 0.01, "c ", 0.01, "d ", "STALL"])
    lim = ConcurrencyLimiter(1)
    opened = await open_stream([p], {}, limiter=lim)       # takes the provider's only slot
    assert lim.inflight["mock-a"] == 1
    done = []
    gen = sse_events(opened, model="m", start=time.perf_counter(), idle_timeout_s=5, limiter=lim,
                     on_finish=lambda s: done.append(s))
    await anext(gen)          # role chunk
    await anext(gen)          # first content chunk
    await anext(gen)          # second
    await gen.aclose()        # <- the client disconnects
    assert p.closed == 1                       # provider stream was closed => upstream call cancelled
    assert lim.inflight["mock-a"] == 0         # concurrency slot released
    assert done[0].outcome == "cancelled"      # and it is not blamed on the provider


async def test_cancelled_task_also_cleans_up():
    p = SP("mock-a", ["a ", "STALL"])
    opened = await open_stream([p], {})
    done = []

    async def consume():
        async for _ in sse_events(opened, model="m", start=time.perf_counter(), idle_timeout_s=60,
                                  on_finish=lambda s: done.append(s)):
            pass
    t = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert p.closed == 1 and done[0].outcome == "cancelled"


class _Server(uvicorn.Server):
    def install_signal_handlers(self):
        pass


def test_real_socket_disconnect_cancels_the_upstream_stream(settings):
    """End to end over a real TCP socket: curl-style early disconnect must stop the provider."""
    p = SP("mock-a", ["a "] + [0.02, "b "] * 500)
    app = app_for(settings, [p])
    cfg = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = _Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5) as c:
            with c.stream("POST", "/v1/chat/completions", json=BODY, headers=PUBLIC_HEADERS) as r:
                it = r.iter_lines()
                for _ in range(4):
                    next(it)
            # leaving the `with` closed the socket mid-stream
        for _ in range(100):
            if p.closed:
                break
            time.sleep(0.05)
        assert p.closed == 1
        time.sleep(0.2)
        assert app.state.metrics.registry.get_sample_value(
            "gateway_streams_total", {"outcome": "cancelled"}) == 1
    finally:
        server.should_exit = True
        th.join(5)
