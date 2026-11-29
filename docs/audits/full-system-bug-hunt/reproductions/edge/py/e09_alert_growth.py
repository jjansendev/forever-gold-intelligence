"""EDGE: alert bookkeeping: per-alert user_setting rows are never removed; failed notifications are stored
as notified='' and never retried; a failed Windows toast (non-zero exit) is recorded as sent."""
import subprocess
from common import *
from make_sample_db import build as make_db
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel import alerts
db = make_db(fresh_db("alerts"))
repo = SQLiteRepository(db)
repo.set_setting("alerts", {"enabled": True, "mac": False, "discord": False})
DAY = 86_400_000
n0 = repo.one("SELECT COUNT(*) n FROM user_setting WHERE key LIKE 'alerts.active.%'")["n"]
# a price alert on an item (fires daily: its key carries the day)
items = repo.query("SELECT DISTINCT item_key, market_id FROM price_daily LIMIT 3")
print("sample items:", items[:2])
try:
    for it in items:
        repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) VALUES (?,?,?,?,?)",
                          (it["market_id"], it["item_key"], "below", 10**9, now_ms()))
    repo.commit()
except Exception as e:
    print("price_alert insert:", e); print(repo.query("SELECT sql FROM sqlite_master WHERE name='price_alert'"))
for d in range(10):
    alerts.evaluate_now(repo, "test", now=now_ms() + d * DAY)
n1 = repo.one("SELECT COUNT(*) n FROM user_setting WHERE key LIKE 'alerts.active.%'")["n"]
print("alerts.active.* setting rows: before", n0, "after 10 daily evaluations", n1, "(nothing ever deletes them)")
print("deal_alert rows:", repo.one("SELECT COUNT(*) n, SUM(notified='') not_sent FROM deal_alert"))
# Windows toast that fails (PowerShell exits 1): recorded as sent
import sys
sys.platform = "win32"
fail = lambda *a, **k: subprocess.CompletedProcess(a, 1, b"", b"toast failed")
repo.set_setting("alerts", {"enabled": True, "mac": True, "discord": False})
d = [{"alert_key": "x1", "title": "t", "detail": "d"}]
repo.conn.execute("INSERT OR IGNORE INTO deal_alert (alert_key, kind, market_id, item_key, title, detail, value, created_at) VALUES ('x1','buy_signal','m','1','t','d',1,1)")
print("windows toast exited 1 -> notify() says sent:", alerts.notify(repo, d, runner=fail),
      "| stored notified =", repo.one("SELECT notified FROM deal_alert WHERE alert_key='x1'")["notified"])
repo.close()
