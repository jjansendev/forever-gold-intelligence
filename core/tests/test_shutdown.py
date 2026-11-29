"""GI-106: SIGTERM stops accepting, lets requests and the current write finish (bounded), then exits."""
import signal
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler

from goldintel import shutdown
from goldintel.api.server import AppServer


class FakeWriter:
    def __init__(self, holders):
        self.holders = list(holders)

    def status(self):
        return {"holder": self.holders.pop(0) if len(self.holders) > 1 else self.holders[0]}


def test_drain_waits_for_requests_and_the_write_turn_then_gives_up():
    class Srv:
        active = 2
    srv, t = Srv(), [0.0]

    def sleep(dt):
        t[0] += dt
        srv.active = max(0, srv.active - 1)
    w = FakeWriter(["import", "import", "import", None])
    res = shutdown.drain(srv, 5, writer=w, sleep=sleep, clock=lambda: t[0])
    assert res["requests"] == 0 and res["writer"] is None and res["waited_s"] < 1
    stuck = shutdown.drain(srv, 1.0, writer=FakeWriter(["compact"]), sleep=sleep, clock=lambda: t[0])
    assert stuck["writer"] == "compact" and stuck["waited_s"] >= 1.0          # bounded: never hangs


def test_sigterm_shuts_the_server_down_after_the_request_in_progress():
    release = threading.Event()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            release.wait(5)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"done")
    srv = AppServer(("127.0.0.1", 8864), H)
    old = signal.getsignal(signal.SIGTERM)
    try:
        assert shutdown.install(srv, grace_s=5)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        got = []
        cl = threading.Thread(target=lambda: got.append(urllib.request.urlopen("http://127.0.0.1:8864/", timeout=10).read()))
        cl.start()
        for _ in range(100):
            if srv.active:
                break
            time.sleep(0.02)
        assert srv.active == 1
        # raise_signal, not os.kill: on Windows os.kill(pid, SIGTERM) is TerminateProcess (it would end the
        # whole test run); raise() runs the installed handler in-process on every platform.
        signal.raise_signal(signal.SIGTERM)
        th.join(5)
        assert not th.is_alive() and srv.stop_requested.is_set()                # stopped accepting
        threading.Timer(0.3, release.set).start()
        res = shutdown.drain(srv, 5)
        cl.join(5)
        assert got == [b"done"] and res["requests"] == 0                       # the request finished
    finally:
        signal.signal(signal.SIGTERM, old)
        release.set()
        srv.server_close()
