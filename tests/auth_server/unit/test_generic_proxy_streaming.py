"""Runtime tests for the generic-proxy STREAMING hop (_generic_proxy_streaming).

The streaming handler is the highest-risk new code on the generic proxy: it holds
a concurrency slot for the whole (long-lived) stream lifetime, disables the httpx
read timeout, and must release the slot + close the transport on every exit path
(normal completion, byte-cap, duration/idle timeout, upstream error, capacity
rejection). These tests drive the handler directly with a fake guarded client and
assert both the byte-level behavior AND that no slot is leaked, plus that the new
observability counters fire with the right outcome labels.
"""

import asyncio
import os
from unittest.mock import patch

import httpx
import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-definitely-long-enough-32b")

from fastapi import HTTPException  # noqa: E402

import auth_server.server as server_module  # noqa: E402

pytestmark = pytest.mark.unit


class _FakeRawResponse:
    def __init__(self, status_code, headers, chunks):
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks

    async def aiter_raw(self):
        for chunk in self._chunks:
            yield chunk


class _FakeStreamCtx:
    def __init__(self, response, raise_on_enter=None):
        self._response = response
        self._raise = raise_on_enter

    async def __aenter__(self):
        if self._raise is not None:
            raise self._raise
        return self._response

    async def __aexit__(self, *a):
        return False


class _FakeStreamClient:
    """Stand-in for guarded_async_client(): opened manually on the streaming path,
    aclose()'d by the cleanup task."""

    def __init__(self, response=None, raise_on_enter=None):
        self._response = response
        self._raise = raise_on_enter
        self.closed = False

    def stream(self, method, url, **kw):
        return _FakeStreamCtx(self._response, self._raise)

    async def aclose(self):
        self.closed = True


async def _drain(resp):
    return b"".join([chunk async for chunk in resp.body_iterator])


async def _call(sem, client):
    with patch.object(server_module, "guarded_async_client", lambda *a, **kw: client):
        return await server_module._generic_proxy_streaming(
            semaphore=sem,
            method="GET",
            outbound_url="https://backend.example/stream",
            request_body=b"",
            forward_headers={},
            verify=True,
            # Required since issue #1735 item 4: the streaming path owns its hop
            # outcome, so it needs the entity label the wrapper resolved.
            metrics_entity="custom",
        )


class TestStreamingHappyPath:
    async def test_streams_chunks_incrementally_and_releases_slot(self):
        sem = asyncio.Semaphore(2)
        client = _FakeStreamClient(
            _FakeRawResponse(200, {"content-type": "text/event-stream"}, [b"da", b"ta"])
        )
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            resp = await _call(sem, client)
            assert resp.status_code == 200
            # Gateway security headers are stamped on the streamed response.
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
            body = await _drain(resp)
        assert body == b"data"
        # Slot released and transport closed after the stream completes.
        assert sem._value == 2
        assert client.closed is True
        outcomes = [c.args[0] for c in rec.call_args_list]
        assert "started" in outcomes and "completed" in outcomes


class TestStreamingByteCap:
    async def test_byte_cap_aborts_stream_records_and_releases_slot(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(
            _FakeRawResponse(200, {"content-type": "application/octet-stream"}, [b"AAAA"])
        )
        with (
            patch.object(server_module, "_read_generic_stream_max_bytes", return_value=3),
            patch.object(server_module, "record_generic_proxy_stream_outcome") as rec,
        ):
            resp = await _call(sem, client)
            with pytest.raises(HTTPException) as ei:
                await _drain(resp)
        assert ei.value.status_code == 413
        assert sem._value == 1  # no leaked slot even on mid-stream abort
        assert client.closed is True
        assert "byte_cap" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupError:
    async def test_upstream_error_releases_slot_and_records(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(raise_on_enter=httpx.ConnectError("refused"))
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 502
        assert sem._value == 1  # slot released on setup failure
        assert client.closed is True
        assert "upstream_error" in [c.args[0] for c in rec.call_args_list]


class TestStreamingCapacity:
    async def test_capacity_rejection_503_records_pool_stream(self):
        sem = asyncio.Semaphore(1)
        await sem.acquire()  # pool is now full
        client = _FakeStreamClient(_FakeRawResponse(200, {}, [b"x"]))
        with (
            patch.object(server_module, "_read_generic_acquire_timeout_seconds", return_value=0.05),
            patch.object(server_module, "record_generic_proxy_slot_rejected") as rec,
        ):
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 503
        rec.assert_called_once_with("stream")
        # The rejected request must not have consumed the (already-held) slot.
        assert sem._value == 0


class _StallRawResponse:
    """Never yields within the read timeout — models a connect-then-stall upstream."""

    def __init__(self, status_code, headers):
        self.status_code = status_code
        self.headers = headers

    async def aiter_raw(self):
        await asyncio.sleep(30)
        yield b"too-late"


class _ErrorMidRawResponse:
    """Yields one chunk, then the upstream connection drops mid-body."""

    def __init__(self, status_code, headers):
        self.status_code = status_code
        self.headers = headers

    async def aiter_raw(self):
        yield b"first"
        raise httpx.ReadError("connection dropped mid-stream")


class TestStreamingDurationTimeout:
    async def test_idle_read_timeout_records_duration_timeout_and_releases_slot(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(_StallRawResponse(200, {"content-type": "text/event-stream"}))
        with (
            patch.object(
                server_module, "_read_generic_stream_read_timeout_seconds", return_value=0.01
            ),
            patch.object(server_module, "record_generic_proxy_stream_outcome") as rec,
        ):
            resp = await _call(sem, client)
            with pytest.raises(TimeoutError):
                await _drain(resp)
        assert sem._value == 1  # slot released on idle timeout
        assert client.closed is True
        assert "duration_timeout" in [c.args[0] for c in rec.call_args_list]


class TestStreamingClientDisconnect:
    async def test_mid_stream_close_records_client_closed_and_releases_slot(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(_FakeRawResponse(200, {}, [b"a", b"b", b"c"]))
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            resp = await _call(sem, client)
            gen = resp.body_iterator
            first = await gen.__anext__()  # consume one chunk, then "disconnect"
            await gen.aclose()  # throws GeneratorExit at the suspended yield
        assert first == b"a"
        assert sem._value == 1  # slot released on disconnect
        assert client.closed is True
        assert "client_closed" in [c.args[0] for c in rec.call_args_list]


class TestStreamingMidStreamUpstreamError:
    async def test_mid_stream_upstream_error_records_upstream_error(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(_ErrorMidRawResponse(200, {}))
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            resp = await _call(sem, client)
            with pytest.raises(httpx.HTTPError):
                await _drain(resp)
        assert sem._value == 1  # slot released even on mid-body upstream failure
        assert client.closed is True
        assert "upstream_error" in [c.args[0] for c in rec.call_args_list]


class _AexitRaisesStreamCtx:
    """Yields a good response but raises from __aexit__ (best-effort close path)."""

    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *a):
        raise RuntimeError("stream close boom")


class _AexitRaisesClient:
    def __init__(self, response):
        self._response = response
        self.closed = False

    def stream(self, method, url, **kw):
        return _AexitRaisesStreamCtx(self._response)

    async def aclose(self):
        self.closed = True


class TestStreamingSetupUrlValidation:
    async def test_url_validation_error_returns_502_and_records_upstream_error(self):
        sem = asyncio.Semaphore(1)
        exc = server_module.UrlValidationError("https://blocked", "denied ip")
        client = _FakeStreamClient(raise_on_enter=exc)
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 502
        assert sem._value == 1  # slot released on fail-closed setup
        assert client.closed is True
        assert "upstream_error" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupDurationExceeded:
    async def test_duration_exceeded_during_setup_returns_504_duration_timeout(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(_FakeRawResponse(200, {}, [b"x"]))
        with (
            patch.object(
                server_module, "_read_generic_stream_max_duration_seconds", return_value=0
            ),
            patch.object(server_module, "record_generic_proxy_stream_outcome") as rec,
        ):
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 504
        assert sem._value == 1  # slot released on setup duration timeout
        assert client.closed is True
        assert "duration_timeout" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupHttpxTimeout:
    async def test_httpx_timeout_at_headers_returns_504_upstream_error(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(raise_on_enter=httpx.ConnectTimeout("headers timed out"))
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 504
        assert sem._value == 1
        assert client.closed is True
        assert "upstream_error" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupHttpError:
    async def test_http_error_at_headers_returns_502_upstream_error(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(raise_on_enter=httpx.ReadError("boom at connect"))
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            with pytest.raises(HTTPException) as ei:
                await _call(sem, client)
        assert ei.value.status_code == 502
        assert sem._value == 1
        assert client.closed is True
        assert "upstream_error" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupCancelled:
    async def test_cancelled_at_headers_records_client_closed_and_reraises(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(raise_on_enter=asyncio.CancelledError())
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            with pytest.raises(asyncio.CancelledError):
                await _call(sem, client)
        assert sem._value == 1  # slot released before reraising cancellation
        assert client.closed is True
        assert "client_closed" in [c.args[0] for c in rec.call_args_list]


class TestStreamingSetupBaseException:
    async def test_base_exception_at_headers_cleans_up_and_reraises(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(raise_on_enter=KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            await _call(sem, client)
        assert sem._value == 1  # slot released even on BaseException
        assert client.closed is True


class TestStreamingMidStreamDurationTimeout:
    async def test_deadline_passed_before_first_chunk_records_duration_timeout(self):
        sem = asyncio.Semaphore(1)
        client = _FakeStreamClient(
            _FakeRawResponse(200, {"content-type": "text/event-stream"}, [b"late"])
        )
        with (
            patch.object(
                server_module, "_read_generic_stream_max_duration_seconds", return_value=0.03
            ),
            patch.object(server_module, "record_generic_proxy_stream_outcome") as rec,
        ):
            resp = await _call(sem, client)
            # Let the absolute deadline lapse AFTER headers but BEFORE the body loop.
            await asyncio.sleep(0.06)
            with pytest.raises(TimeoutError):
                await _drain(resp)
        assert sem._value == 1  # slot released on mid-stream duration timeout
        assert client.closed is True
        assert "duration_timeout" in [c.args[0] for c in rec.call_args_list]


class TestStreamingBestEffortAexit:
    async def test_stream_ctx_aexit_error_is_swallowed_and_slot_released(self):
        sem = asyncio.Semaphore(1)
        client = _AexitRaisesClient(
            _FakeRawResponse(200, {"content-type": "text/event-stream"}, [b"ok"])
        )
        with patch.object(server_module, "record_generic_proxy_stream_outcome") as rec:
            resp = await _call(sem, client)
            body = await _drain(resp)  # __aexit__ raises in finally, must not propagate
        assert body == b"ok"
        assert sem._value == 1  # cleanup still ran despite __aexit__ error
        assert client.closed is True
        assert "completed" in [c.args[0] for c in rec.call_args_list]


class TestStreamingIdempotentCleanup:
    async def test_second_cleanup_is_noop(self):
        sem = asyncio.Semaphore(2)
        client = _FakeStreamClient(
            _FakeRawResponse(200, {"content-type": "text/event-stream"}, [b"da", b"ta"])
        )
        resp = await _call(sem, client)
        await _drain(resp)  # first _cleanup (via generator finally) releases the slot
        assert sem._value == 2
        # BackgroundTask fires _cleanup a second time; the early-return guard must
        # keep the release idempotent (no double-release inflating the semaphore).
        await resp.background()
        assert sem._value == 2
        assert client.closed is True

# ---------------------------------------------------------------------------
# _read_bounded must not wait for an SSE upstream to close.
#
# 2026-11-28 outage: every auth_scheme=bearer MCP server timed out through the
# gateway while auth_scheme=none ones stayed healthy. Cause: MCP streamable-http
# servers answer over text/event-stream and may hold the connection open after
# the events a client needs; "read until EOF" parked the coroutine forever, and
# the checked-out pooled connection accumulated until the shared egress pool
# (default 100) was exhausted -- after which every bearer request queued to its
# timeout. These tests pin the fix: one complete SSE event ends the read.
# ---------------------------------------------------------------------------


class _NeverEndingSSEResponse:
    """Emits events then blocks, the way a real streamable-http server can.

    ``aiter_bytes`` never raises and never finishes on its own; a reader that
    waits for exhaustion hangs exactly like the production bug did.
    """

    def __init__(self, first_event: bytes, hold_seconds: float = 30.0):
        self.headers = {"content-type": "text/event-stream"}
        self._first = first_event
        self._hold = hold_seconds

    async def aiter_bytes(self, chunk_size: int = 65536):
        yield self._first
        await asyncio.sleep(self._hold)  # connection stays open, no more data


class _JSONResponse:
    headers = {"content-type": "application/json"}

    def __init__(self, body: bytes):
        self._body = body

    async def aiter_bytes(self, chunk_size: int = 65536):
        yield self._body


@pytest.mark.asyncio
async def test_read_bounded_returns_on_first_sse_event_without_waiting():
    """An SSE upstream that never closes must not hang the read."""
    body = b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n'
    response = _NeverEndingSSEResponse(body)

    start = asyncio.get_running_loop().time()
    out = await asyncio.wait_for(
        server_module._read_bounded(response, 1024 * 1024), timeout=5.0
    )
    elapsed = asyncio.get_running_loop().time() - start

    assert out.startswith(b"event: message")
    # The fixture holds for 30s; returning promptly proves we stopped at the
    # event boundary rather than waiting for the stream to close.
    assert elapsed < 5.0


@pytest.mark.asyncio
async def test_read_bounded_sse_accepts_crlf_event_boundary():
    body = b'event: message\r\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\r\n\r\n'
    out = await asyncio.wait_for(
        server_module._read_bounded(_NeverEndingSSEResponse(body), 1024 * 1024),
        timeout=5.0,
    )
    assert b"data:" in out


@pytest.mark.asyncio
async def test_read_bounded_json_reads_to_eof():
    """Non-SSE bodies keep the original read-to-end behaviour."""
    body = b'{"jsonrpc":"2.0","id":1,"result":{}}'
    out = await server_module._read_bounded(_JSONResponse(body), 1024 * 1024)
    assert out == body


@pytest.mark.asyncio
async def test_read_bounded_sse_still_enforces_byte_cap():
    """A single event larger than the cap must 413, not silently truncate."""
    huge = b"data: " + b"x" * 4096 + b"\n\n"
    with pytest.raises(HTTPException) as exc:
        await server_module._read_bounded(_NeverEndingSSEResponse(huge), 1024)
    assert exc.value.status_code == 413


def test_sse_event_complete_detects_both_line_endings():
    assert server_module._sse_event_complete(b"data: {}\n\n")
    assert server_module._sse_event_complete(b"data: {}\r\n\r\n")
    assert not server_module._sse_event_complete(b"data: {}")
    assert not server_module._sse_event_complete(b"")


# ---------------------------------------------------------------------------
# A NON-SSE upstream that stalls mid-body must not hold the connection.
#
# The SSE half of the 2026-11-28 fix was not enough. A chunked
# application/json response whose producer stops writing parks the read until
# the whole-request timeout fires, and MCP_PROXY_TIMEOUT is 600 in production:
# ten minutes of a checked-out pooled connection per stalled call, which is how
# the egress pool filled at roughly ten connections a minute.
# ---------------------------------------------------------------------------


class _StallingJSONResponse:
    """Sends a partial JSON body, then goes quiet while holding the socket."""

    headers = {"content-type": "application/json"}

    def __init__(self, first_chunk: bytes, hold_seconds: float = 30.0):
        self._first = first_chunk
        self._hold = hold_seconds

    async def aiter_bytes(self, chunk_size: int = 65536):
        yield self._first
        await asyncio.sleep(self._hold)  # never completes, never errors


@pytest.mark.asyncio
async def test_read_bounded_releases_a_stalled_non_sse_upstream():
    """A mid-body stall raises 504 promptly instead of waiting for the request timeout."""
    response = _StallingJSONResponse(b'{"jsonrpc":"2.0","id":1,"resu')

    start = asyncio.get_running_loop().time()
    with pytest.raises(HTTPException) as excinfo:
        await server_module._read_bounded(response, 1024 * 1024, per_read_timeout=0.2)
    elapsed = asyncio.get_running_loop().time() - start

    assert excinfo.value.status_code == 504
    # The fixture holds for 30s; returning in well under that proves the
    # per-read bound fired rather than the whole-request timeout.
    assert elapsed < 5.0


@pytest.mark.asyncio
async def test_read_bounded_without_per_read_timeout_still_reads_to_eof():
    """Omitting the bound keeps the old behaviour (used by callers that opted out)."""
    out = await asyncio.wait_for(
        server_module._read_bounded(_JSONResponse(b'{"ok":true}'), 1024 * 1024), timeout=5.0
    )

    assert out == b'{"ok":true}'


@pytest.mark.asyncio
async def test_read_bounded_per_read_timeout_does_not_truncate_a_progressing_stream():
    """A slow but steadily progressing body must still complete in full."""

    class _SlowButProgressing:
        headers = {"content-type": "application/json"}

        async def aiter_bytes(self, chunk_size: int = 65536):
            for part in (b"a" * 100, b"b" * 100, b"c" * 100):
                await asyncio.sleep(0.05)
                yield part

    out = await server_module._read_bounded(
        _SlowButProgressing(), 1024 * 1024, per_read_timeout=0.5
    )

    assert len(out) == 300


@pytest.mark.asyncio
async def test_read_bounded_byte_cap_wins_over_the_stall_bound():
    """The 413 size guard is unaffected by the new per-read timeout."""

    class _TooBig:
        headers = {"content-type": "application/json"}

        async def aiter_bytes(self, chunk_size: int = 65536):
            yield b"x" * 4096

    with pytest.raises(HTTPException) as excinfo:
        await server_module._read_bounded(_TooBig(), 1024, per_read_timeout=5.0)

    assert excinfo.value.status_code == 413
