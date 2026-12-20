"""Streaming (SSE) with failover only BEFORE the response is committed.

The one rule that matters: once the first content chunk has gone to the client we are
"committed". Before that point nothing has been sent, so we may retry or fail over freely and
the client never knows. After it, switching provider would make the client see two partial
answers glued together, so we never do: we either finish, or end the stream with an explicit
error event (no finish_reason chunk, so the client can tell it was cut short).

open_stream()  - find a provider that produces a FIRST chunk (retry / failover allowed here)
sse_events()   - forward the rest; idle-timeout stalled providers; stop cleanly if the client
                 leaves (closing the provider stream, which cancels the upstream call)

Deviations from OpenAI streaming are listed in docs/STREAMING.md.
"""
import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from core.errors import SERVER_ERROR, TIMEOUT, ProviderError
from core.failover import RETRYABLE, STOP, Attempt, _ms, backoff_delay


@dataclass
class StreamOpen:
    provider: str | None = None
    first: str | None = None
    agen: AsyncIterator[str] | None = None
    attempts: list[Attempt] = field(default_factory=list)
    stopped: Attempt | None = None
    shed: int = 0

    @property
    def all_shed(self) -> bool:
        return self.provider is None and self.stopped is None and bool(self.attempts) and all(
            a.outcome == "skipped_overloaded" for a in self.attempts)


async def open_stream(providers, body: dict, gate=None, limiter=None, retries: int = 1,
                      backoff_base_s: float = 0.2, ttft_timeout_s: float = 10.0,
                      sleep=asyncio.sleep) -> StreamOpen:
    """Try providers in order until one yields a first chunk. Pre-commit, so failover is safe."""
    out = StreamOpen()
    for provider in providers:
        if not getattr(provider, "stream", None):
            continue
        if gate and (reason := await gate.skip_reason(provider.name)):
            out.attempts.append(Attempt(provider.name, f"skipped_{reason}"))
            continue
        for attempt_no in range(retries + 1):
            if limiter and not limiter.try_acquire(provider.name):
                out.attempts.append(Attempt(provider.name, "skipped_overloaded"))
                out.shed += 1
                break
            start = time.perf_counter()
            agen = provider.stream(body)
            retry_after = None
            try:
                first = await asyncio.wait_for(anext(agen), ttft_timeout_s)
                out.attempts.append(Attempt(provider.name, "ok", _ms(start)))
                out.provider, out.first, out.agen = provider.name, first, agen
                return out  # committed to this provider; its limiter slot is released by sse_events
            except TimeoutError:
                outcome, status = TIMEOUT, None
            except ProviderError as e:
                outcome, status, retry_after = e.kind, e.status, e.retry_after
            except StopAsyncIteration:
                outcome, status = SERVER_ERROR, None   # a stream with no content at all
            except asyncio.CancelledError:
                await _close(agen)
                if limiter:
                    limiter.release(provider.name)
                raise
            except Exception:
                outcome, status = SERVER_ERROR, None
            await _close(agen)
            if limiter:
                limiter.release(provider.name)
            attempt = Attempt(provider.name, outcome, _ms(start), status)
            out.attempts.append(attempt)
            if gate:
                await gate.record(provider.name, outcome, retry_after)
            if outcome in STOP:
                out.stopped = attempt
                return out
            if outcome not in RETRYABLE or attempt_no == retries:
                break
            await sleep(backoff_delay(attempt_no, backoff_base_s))
    return out


async def _close(agen):
    try:
        await agen.aclose()
    except Exception:  # closing must never raise into the request path
        pass


def chunk_json(model: str, cid: str, delta: dict, finish: str | None = None) -> str:
    """One OpenAI-style chat.completion.chunk line, framed as an SSE event."""
    obj = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()),
           "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return f"data: {json.dumps(obj, separators=(',', ':'))}\n\n"


@dataclass
class StreamSummary:
    provider: str
    text: str = ""
    ttft_ms: float | None = None
    outcome: str = "ok"        # ok | interrupted | stalled | cancelled
    chunks: int = 0
    max_gap_ms: float = 0.0
    detail: str = ""


async def sse_events(opened: StreamOpen, *, model: str, start: float, idle_timeout_s: float,
                     gate=None, limiter=None, on_chunk: Callable[[float], None] | None = None,
                     on_finish: Callable[[StreamSummary], object] | None = None) -> AsyncIterator[str]:
    """Yield SSE strings: role chunk, content chunks, a finish chunk, then [DONE]."""
    name = opened.provider or ""
    agen = opened.agen
    assert agen is not None and opened.first is not None
    cid = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    summary = StreamSummary(provider=name)
    last = time.perf_counter()
    try:
        # Commit point: from the next line on, the client has seen this provider's output.
        yield chunk_json(model, cid, {"role": "assistant", "content": ""})
        summary.ttft_ms = round((time.perf_counter() - start) * 1000, 1)
        summary.text, summary.chunks = opened.first, 1
        yield chunk_json(model, cid, {"content": opened.first})
        while True:
            try:
                piece = await asyncio.wait_for(anext(agen), idle_timeout_s)
            except StopAsyncIteration:
                break
            except TimeoutError:
                summary.outcome, summary.detail = "stalled", f"no chunk for {idle_timeout_s}s"
                break
            except ProviderError as e:
                summary.outcome, summary.detail = "interrupted", e.kind
                break
            except Exception as e:  # a provider bug mid-stream
                summary.outcome, summary.detail = "interrupted", type(e).__name__
                break
            now = time.perf_counter()
            summary.max_gap_ms = max(summary.max_gap_ms, (now - last) * 1000)
            if on_chunk:
                on_chunk(now - last)
            last = now
            summary.text += piece
            summary.chunks += 1
            yield chunk_json(model, cid, {"content": piece})
        if summary.outcome == "ok":
            yield chunk_json(model, cid, {}, finish="stop")
        else:
            # Interrupted AFTER commit: no failover, no restart. Say so explicitly and stop.
            err = {"error": {"type": "stream_interrupted", "message":
                   f"provider '{name}' failed mid-stream ({summary.detail}); response is incomplete"}}
            yield f"data: {json.dumps(err)}\n\n"
        yield "data: [DONE]\n\n"
    except (asyncio.CancelledError, GeneratorExit):
        summary.outcome = "cancelled"   # the client went away
        raise
    finally:
        await _close(agen)  # closes the upstream HTTP call / cancels the mock
        if limiter:
            limiter.release(name)
        if gate and summary.outcome != "cancelled":
            outcome = "ok" if summary.outcome == "ok" else (
                TIMEOUT if summary.outcome == "stalled" else SERVER_ERROR)
            await gate.record(name, outcome)
        if on_finish:
            res = on_finish(summary)
            if asyncio.iscoroutine(res):
                await res
