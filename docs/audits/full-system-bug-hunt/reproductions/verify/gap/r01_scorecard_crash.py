"""SVC: scorecard crashes when an old BUY signal's item has no price_daily row after the signal day."""
from common import *
p = sample()
repo = SQLiteRepository(p); svc = Services(repo); now = svc.clock()
day = now // 86_400_000
row = repo.one("SELECT item_key, market_value FROM price_daily WHERE market_id=? AND day=? LIMIT 1", (MKT, day - 20))
k = row["item_key"]
# simulate: item last seen on the signal day (no daily rows after it)
repo.conn.execute("DELETE FROM price_daily WHERE market_id=? AND item_key=? AND day>?", (MKT, k, day - 20))
repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                  "VALUES ('buy:x','buy_signal',?,?,'BUY x',?,?)", (MKT, k, int(row["market_value"] * 0.5), now - 20 * 86_400_000))
repo.commit()
try:
    sc = svc.scorecard(MKT)
    print("OK", sc["evaluated"], sc["signals"][:1])
except Exception as e:
    import traceback; traceback.print_exc()
    print("CRASH:", type(e).__name__, e)
