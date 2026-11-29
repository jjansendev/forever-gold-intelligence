"""Network guard for benchmarks (copy of the idea in tests/conftest.py): refuse non-loopback connects."""
import socket
_orig_connect = socket.socket.connect
_orig_gai = socket.getaddrinfo
def _ok(host): return host in ("127.0.0.1","localhost","::1") or str(host).startswith("127.")
def connect(self, addr):
    if isinstance(addr, tuple) and not _ok(addr[0]): raise OSError(f"bench guard: no network ({addr})")
    return _orig_connect(self, addr)
def gai(host, *a, **k):
    if host and not _ok(host): raise OSError(f"bench guard: no name lookup ({host})")
    return _orig_gai(host, *a, **k)
socket.socket.connect = connect; socket.getaddrinfo = gai
