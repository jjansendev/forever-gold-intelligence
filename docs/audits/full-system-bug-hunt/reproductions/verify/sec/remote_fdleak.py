"""Remote view server is a plain ThreadingHTTPServer: request threads never call App.release_thread(),
so each request's SQLite connection stays open until GC. Counts open fds of this process."""
import os, sys, threading, http.client, gc
sys.path.insert(0, "/home/claude/bughunt/src/core")
from http.server import ThreadingHTTPServer
from goldintel.api.server import App, make_handler
from goldintel.api.remote import RemoteControl
db = "/home/claude/bughunt/work/verify/sec/remote.db"
app = App(db); rc = RemoteControl(app, make_handler); repo = app.services().repo
c = {"enabled": True, "tokens": []}; pin = rc._fresh_pin(c); repo.set_setting("remote", c); repo.commit()
srv = ThreadingHTTPServer(("127.0.0.1", 8873), rc.handler()); threading.Thread(target=srv.serve_forever, daemon=True).start()
def req(path, cookie=""):
    h = http.client.HTTPConnection("127.0.0.1", 8873, timeout=10); h.request("GET", path, headers={"Cookie": cookie}); r = h.getresponse(); r.read(); return r
fds = lambda: len(os.listdir("/proc/self/fd"))
#gc.disable()
print("fds before:", fds())
for _ in range(1000): req("/api/status", "gi_remote=nope")
print("fds after 1000 requests:", fds())
gc.collect(); print("fds after gc:", fds())
srv.shutdown()
