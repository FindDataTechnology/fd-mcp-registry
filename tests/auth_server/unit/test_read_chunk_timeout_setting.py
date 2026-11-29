"""Reading MCP_PROXY_READ_CHUNK_TIMEOUT.

The whole-request timeout (MCP_PROXY_TIMEOUT, 600 in production) is the wrong
bound for a mid-body stall: it keeps a pooled connection checked out for the
entire window. This setting bounds one chunk instead, so a stall releases the
connection while a legitimately slow but progressing response still completes.
"""

import pytest

from auth_server.server import _read_mcp_proxy_read_chunk_timeout


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("MCP_PROXY_READ_CHUNK_TIMEOUT", raising=False)


def test_defaults_to_sixty_seconds():
    assert _read_mcp_proxy_read_chunk_timeout() == 60.0


def test_reads_the_environment(monkeypatch):
    monkeypatch.setenv("MCP_PROXY_READ_CHUNK_TIMEOUT", "15")
    assert _read_mcp_proxy_read_chunk_timeout() == 15.0


def test_zero_disables_the_bound(monkeypatch):
    # 0 means "opt out": callers then fall back to the whole-request timeout.
    monkeypatch.setenv("MCP_PROXY_READ_CHUNK_TIMEOUT", "0")
    assert _read_mcp_proxy_read_chunk_timeout() is None


def test_negative_disables_the_bound(monkeypatch):
    monkeypatch.setenv("MCP_PROXY_READ_CHUNK_TIMEOUT", "-5")
    assert _read_mcp_proxy_read_chunk_timeout() is None


def test_invalid_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("MCP_PROXY_READ_CHUNK_TIMEOUT", "not-a-number")
    assert _read_mcp_proxy_read_chunk_timeout() == 60.0
