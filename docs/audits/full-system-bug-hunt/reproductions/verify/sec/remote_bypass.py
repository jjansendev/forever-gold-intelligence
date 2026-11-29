"""Remote (LAN) view: BLOCKED_GET and the sensitive-GET CSRF rule are checked on the raw (percent-encoded)
path, while routing uses the unquoted path. Runs the real Remote handler on 127.0.0.1:8873 with a temp DB."""
import os, sys, threading, http.client, re, urllib.parse
sys.path.insert(0, "/home/claude/bughunt/src/core")
from http.server import ThreadingHTTPServer
from goldintel.api.server import App, make_handler
from goldintel.api.remote import RemoteControl
db = "/home/claude/bughunt/work/verify/sec/remote.db"
app = App(db)
rc = RemoteControl(app, make_handler)
repo = app.services().repo
st = rc.enable.__func__  # avoid apply() binding the LAN address: set the config by hand
c = {"enabled": True, "tokens": []}
pin = rc._fresh_pin(c)
repo.set_setting("remote", c); repo.commit()
srv = ThreadingHTTPServer(("127.0.0.1", 8873), rc.handler())
threading.Thread(target=srv.serve_forever, daemon=True).start()
def req(method, path, body=b"", headers=None):
    h = http.client.HTTPConnection("127.0.0.1", 8873, timeout=10)
    h.request(method, path, body=body, headers=headers or {})
    r = h.getresponse(); data = r.read(); return r.status, dict(r.getheaders()), data
s, hd, _ = req("POST", "/remote/pair", f"pin={pin}".encode(), {"Content-Type": "application/x-www-form-urlencoded"})
cookie = hd["Set-Cookie"].split(";")[0]
print("pair:", s, "cookie flags:", hd["Set-Cookie"].split(";", 1)[1])
# seed an advisor conversation so history has something to show
repo.conn.execute("CREATE TABLE IF NOT EXISTS _x(a)")
for p in ["/api/secrets", "/api/%73ecrets", "/api/advisor/status", "/api/%61dvisor/status",
          "/api/advisor/history?conversation_id=x", "/api/%61dvisor/history?conversation_id=x",
          "/api/alert-settings", "/api/%61lert-settings",
          "/api/app-update", "/api/%61pp-update", "/api/profile?path=/api/status", "/api/%70rofile?path=/api/status",
          "/api/backups", "/api/settings"]:
    s, hd, data = req("GET", p, headers={"Cookie": cookie})
    print(f"{p:45s} {s} {data[:150]!r}")
srv.shutdown()
