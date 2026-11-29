"""The test network guard (P6-04, GB-199), shared by conftest.py (this process) and by every Python child
process a test starts (warm process, data-file child, self-test): conftest points PYTHONUSERBASE at a
directory whose usercustomize.py calls install() with a recorder that appends to GOLDINTEL_TEST_NETLOG.

Anything other than loopback / a Unix socket is refused AND recorded, so a test fails even when the code
under test swallows the error."""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable

_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", ""}
_TEST_NET = ipaddress.ip_network("192.0.2.0/24")     # RFC 5737: documentation only, never routed
_REAL = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex, "getaddrinfo": socket.getaddrinfo}


def is_local_host(host) -> bool:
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


def install(record: Callable[[str], None]) -> None:
    """Patch socket.connect / connect_ex / getaddrinfo in this process; record(msg) each refused attempt."""
    def check(sock, address) -> None:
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
        if not is_local_host(host):
            msg = f"test tried to reach the network: {address!r}"
            record(msg)
            raise OSError(msg)

    def guard_connect(self, address):
        check(self, address)
        return _REAL["connect"](self, address)

    def guard_connect_ex(self, address):
        check(self, address)
        return _REAL["connect_ex"](self, address)

    def guard_getaddrinfo(host, *a, **k):
        if not is_local_host(host):
            msg = f"test tried to resolve {host!r}"
            record(msg)
            raise socket.gaierror(socket.EAI_NONAME, msg)
        return _REAL["getaddrinfo"](host, *a, **k)

    socket.socket.connect = guard_connect          # type: ignore[method-assign]
    socket.socket.connect_ex = guard_connect_ex    # type: ignore[method-assign]
    socket.getaddrinfo = guard_getaddrinfo         # type: ignore[assignment]


CHILD_HOOK = '''# written by core/tests/conftest.py: the network guard in a child process of the test suite (GB-199)
import os, sys
_log = os.environ.get("GOLDINTEL_TEST_NETLOG")
if _log:
    sys.path.insert(0, {tests_dir!r})
    try:
        import netguard
    finally:
        sys.path.pop(0)

    def _record(msg, _log=_log):
        with open(_log, "a", encoding="utf-8") as f:
            f.write("child pid %d (%s): %s\\n" % (os.getpid(), " ".join(sys.argv[:2])[:80], msg))
    netguard.install(_record)
'''
