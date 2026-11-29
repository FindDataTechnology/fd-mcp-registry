"""Per-origin pool detail for the /metrics scrape.

A saturation alert that only says "100 connections are busy" cannot name the
upstream holding them, which is why the 2026-11-28 leaks could only be stopped by
restarting the process. These tests pin the split and the observed age that make
the culprit visible while the pool is still filling.
"""

from types import SimpleNamespace

import pytest

from auth_server.server import _BUSY_SINCE, _egress_pool_details, _label_escape


class _Conn:
    def __init__(self, origin: str, idle: bool) -> None:
        self._origin = SimpleNamespace(origin=origin)
        self._idle = idle

    def is_idle(self) -> bool:
        return self._idle


def _pool(connections: list) -> SimpleNamespace:
    return SimpleNamespace(connections=connections)


@pytest.fixture(autouse=True)
def _clean_clocks():
    _BUSY_SINCE.clear()
    yield
    _BUSY_SINCE.clear()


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


def test_age_starts_at_zero_and_grows_while_the_origin_stays_busy(monkeypatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr("auth_server.server.time.monotonic", lambda: clock["now"])
    pool = _pool([_Conn("http://a.example", False)])

    _, first = _egress_pool_details(pool)
    clock["now"] = 1240.0
    _, later = _egress_pool_details(pool)

    assert first == 0.0
    assert later == 240.0


def test_age_resets_when_the_origin_drains(monkeypatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr("auth_server.server.time.monotonic", lambda: clock["now"])

    _egress_pool_details(_pool([_Conn("http://a.example", False)]))
    clock["now"] = 1500.0

    # Nothing busy this scrape: real work drained rather than leaked.
    _, drained = _egress_pool_details(_pool([_Conn("http://a.example", True)]))
    clock["now"] = 1510.0
    _, fresh = _egress_pool_details(_pool([_Conn("http://a.example", False)]))

    assert drained == 0.0
    assert fresh == 0.0


def test_idle_only_origin_never_starts_the_clock(monkeypatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr("auth_server.server.time.monotonic", lambda: clock["now"])

    _, age = _egress_pool_details(_pool([_Conn("http://a.example", True)]))
    clock["now"] = 2000.0
    _, later = _egress_pool_details(_pool([_Conn("http://a.example", True)]))

    assert age == 0.0
    assert later == 0.0
    assert _BUSY_SINCE == {}


def test_missing_origin_degrades_to_unknown() -> None:
    class _Bare:
        def is_idle(self) -> bool:
            return False

    detail, _ = _egress_pool_details(_pool([_Bare()]))

    assert detail['{origin="unknown",state="busy"}'] == 1


def test_empty_pool_is_all_zero() -> None:
    detail, age = _egress_pool_details(_pool([]))

    assert detail == {}
    assert age == 0.0


def test_label_escape_handles_quotes_and_newlines() -> None:
    assert _label_escape('a"b') == 'a\\"b'
    assert _label_escape("a\nb") == "a b"
