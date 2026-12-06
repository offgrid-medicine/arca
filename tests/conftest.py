"""Suite-wide network kill-switch (controller ruling W2-R10a).

No test may touch the outbound network: the suite is MockTransport- and
fixture-based by design, and this conftest makes that mechanical instead
of conventional. Every test runs with ``socket.socket.connect`` /
``connect_ex`` patched to raise unless the target is loopback (127.0.0.0/8,
::1, or the name "localhost"), so a test that accidentally performs a real
fetch fails loudly at the socket instead of silently hitting the network.

A test that legitimately needs a real connection must declare it by
requesting the ``allow_network`` fixture explicitly (none do today).
"""

import socket

import pytest

_LOOPBACK_NAMES = {"localhost", "localhost.localdomain"}


class NetworkDisabledError(RuntimeError):
    """Raised when a test attempts an outbound (non-loopback) connection."""


def _is_loopback(host) -> bool:
    if host is None:
        return False
    host = str(host)
    if host in _LOOPBACK_NAMES or host == "::1":
        return True
    try:
        return socket.inet_pton(socket.AF_INET, host)[0] == 127
    except (OSError, TypeError):
        return False


def _check_address(address) -> None:
    # AF_INET/AF_INET6 addresses are (host, port, ...) tuples; anything
    # else (e.g. AF_UNIX paths) is local by construction and allowed.
    if isinstance(address, tuple) and address:
        if not _is_loopback(address[0]):
            raise NetworkDisabledError(
                f"test attempted an outbound network connection to {address!r}; "
                "tests must use MockTransport/fixtures (ruling W2-R10) — if a "
                "real connection is genuinely required, request the "
                "allow_network fixture explicitly"
            )


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _guarded_connect(self, address):
    _check_address(address)
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    _check_address(address)
    return _real_connect_ex(self, address)


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch, request):
    if "allow_network" in request.fixturenames:
        return
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded_connect_ex)


@pytest.fixture
def allow_network():
    """Opt-out marker for the kill-switch. No test in the suite should
    need this; requesting it is the explicit declaration W2-R10 requires."""
