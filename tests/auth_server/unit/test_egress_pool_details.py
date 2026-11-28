"""Per-origin pool detail for the /metrics scrape.

A saturation alert that only says "100 connections are busy" cannot name the
upstream holding them, which is why the 2026-11-28 leak could only be stopped by
restarting the process. These tests pin the split and the age that make the
culprit visible while the pool is still filling.
"""

import time
from types import SimpleNamespace

from auth_server.server import _egress_pool_details, _label_escape


class _Conn:
    def __init__(self, origin: str, idle: bool, started_at: float | None = None) -> None:
        self._origin = SimpleNamespace(origin=origin)
        self._idle = idle
        if started_at is not None:
            self._idle_started = started_at

    def is_idle(self) -> bool:
        return self._idle


def _pool(connections: list) -> SimpleNamespace:
    return SimpleNamespace(connections=connections)


def test_splits_busy_and_idle_per_origin() -> None:
    pool = _pool(
        [
            _Conn("http://a.example", False),
            _Conn("http://a.example", True),
            _Conn("http://b.example", False),
        ]
    )

    detail, _ = _egress_pool_details(pool)

    assert detail['{origin="http://a.example",state="busy"}'] == 1
    assert detail['{origin="http://a.example",state="idle"}'] == 1
    assert detail['{origin="http://b.example",state="busy"}'] == 1


def test_oldest_busy_ignores_idle_connections() -> None:
    now = time.monotonic()
    pool = _pool(
        [
            # Idle for an hour: old, but not leaked, so it must not drive the age.
            _Conn("http://a.example", True, started_at=now - 3600),
            _Conn("http://a.example", False, started_at=now - 60),
        ]
    )

    _, oldest_busy = _egress_pool_details(pool)

    assert 55 <= oldest_busy <= 70


def test_missing_origin_degrades_to_unknown() -> None:
    class _Bare:
        def is_idle(self) -> bool:
            return False

    detail, _ = _egress_pool_details(_pool([_Bare()]))

    assert detail['{origin="unknown",state="busy"}'] == 1


def test_unparseable_age_does_not_raise() -> None:
    conn = _Conn("http://a.example", False)
    conn._idle_started = "not-a-number"

    detail, oldest_busy = _egress_pool_details(_pool([conn]))

    assert oldest_busy == 0.0
    assert detail['{origin="http://a.example",state="busy"}'] == 1


def test_label_escape_handles_quotes_and_newlines() -> None:
    assert _label_escape('a"b') == 'a\\"b'
    assert _label_escape("a\nb") == "a b"
