"""Shared test guards.

No test may reach the network (P6-04): every socket connect and every name lookup is checked, and
anything other than loopback / a Unix socket is refused AND recorded, so a test fails even when the
code under test swallows the error (many sync paths catch every exception and just log). Tests that
start a local HTTP server on 127.0.0.1 are unaffected.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import sys

import pytest

_attempts: list[str] = []
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo
_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", ""}


def _is_local_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).strip("[]").lower()
    if host in _LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


_TEST_NET = ipaddress.ip_network("192.0.2.0/24")     # RFC 5737: documentation only, never routed


def _check_address(sock, address) -> None:
    if sock.family == getattr(socket, "AF_UNIX", object()):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if sock.type == socket.SOCK_DGRAM:
        # api/remote.py finds the LAN address with a UDP connect to TEST-NET-1: no packet is sent
        try:
            if ipaddress.ip_address(str(host)) in _TEST_NET:
                return
        except ValueError:
            pass
    if not _is_local_host(host):
        msg = f"test tried to reach the network: {address!r}"
        _attempts.append(msg)
        raise OSError(msg)


def _guard_connect(self, address):
    _check_address(self, address)
    return _real_connect(self, address)


def _guard_connect_ex(self, address):
    _check_address(self, address)
    return _real_connect_ex(self, address)


def _guard_getaddrinfo(host, *a, **k):
    if not _is_local_host(host):
        msg = f"test tried to resolve {host!r}"
        _attempts.append(msg)
        raise socket.gaierror(socket.EAI_NONAME, msg)
    return _real_getaddrinfo(host, *a, **k)


# A proxy on loopback (developer machines, sandboxes) would hide a remote request behind a local
# connect: drop the proxy settings so every request goes direct and meets the guard.
for _k in [k for k in os.environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy")]:
    os.environ.pop(_k, None)

socket.socket.connect = _guard_connect
socket.socket.connect_ex = _guard_connect_ex
socket.getaddrinfo = _guard_getaddrinfo


@pytest.fixture(autouse=True)
def _restore_environ():
    """Environment changes never outlive a test (a leaked BLIZZARD_CLIENT_ID made a later test's
    server start the real hourly Blizzard sync against oauth.battle.net)."""
    saved = dict(os.environ)
    yield
    if os.environ != saved:
        os.environ.clear()
        os.environ.update(saved)


_APP_STATE = ("autowatcher", "backfill_worker", "datafile_worker", "db_path", "everloot_worker", "guide_worker",
              "hub_worker", "maintenance_worker", "quest_worker", "remote", "update_checker", "warm_process")


@pytest.fixture(autouse=True)
def _restore_app_state():
    """serve() (the self-tests call it) sets App.db_path and the App.*_worker hooks on the class: put them
    back, so a later test's handlers never poke a previous test's workers or database."""
    srv = sys.modules.get("goldintel.api.server")
    saved = {k: srv.App.__dict__.get(k) for k in _APP_STATE} if srv else None
    yield
    srv = srv or sys.modules.get("goldintel.api.server")
    if srv is None:
        return
    for k in _APP_STATE:
        v = (saved or {}).get(k)
        if srv.App.__dict__.get(k) is not v:
            setattr(srv.App, k, v)


@pytest.fixture(autouse=True)
def _no_network():
    """Fails the test that opened a non-local socket or looked up a remote name."""
    del _attempts[:]
    yield
    if _attempts:
        found = list(_attempts)
        del _attempts[:]
        pytest.fail("network access in a test (mock it): " + "; ".join(found), pytrace=False)
