"""Read-only probes on a copy of /tmp/dv2.db (mode=ro)."""
import sqlite3, json, time
c = sqlite3.connect("file:/home/claude/bughunt/work/edge/tmp/dv2copy.db?mode=ro", uri=True); c.row_factory = sqlite3.Row
q = lambda s, *a: [dict(r) for r in c.execute(s, a)]
now = int(time.time() * 1000)
print("user_setting rows:", q("SELECT COUNT(*) n, SUM(LENGTH(value)) bytes FROM user_setting")[0])
print("alerts.active.* rows:", q("SELECT COUNT(*) n FROM user_setting WHERE key LIKE 'alerts.active.%'")[0])
print("deal_alert rows:", q("SELECT COUNT(*) n, SUM(notified IS NULL) nul, SUM(notified='') empty FROM deal_alert")[0])
print("biggest settings:", q("SELECT key, LENGTH(value) l FROM user_setting ORDER BY l DESC LIMIT 6"))
print("characters:", q("SELECT character_id, name, realm, guid IS NOT NULL g, level FROM character"))
for t, col in [("ingest_batch", "observed_at"), ("auction_mail", "occurred_at"), ("gold_snapshot", "observed_at"),
               ("inventory_snapshot", "observed_at"), ("own_auction", "seen_at"), ("character_gear", "observed_at"),
               ("ledger_transaction", "occurred_at"), ("farming_session", "ended_at"), ("craft_log", "crafted_at")]:
    try:
        r = q(f"SELECT MIN({col}) mn, MAX({col}) mx, SUM({col} > ?) fut, SUM({col} < 1600000000000) old FROM {t}", now)[0]
        print(f"  {t}.{col}: future={r['fut']} pre-2020={r['old']} max={r['mx']}")
    except sqlite3.Error as e:
        print("  ", t, e)
print("price_daily future days:", q("SELECT COUNT(*) n FROM price_daily WHERE day > ?", now // 86400000)[0])
print("cart:", json.loads((q("SELECT value FROM user_setting WHERE key='cart'") or [{"value": "null"}])[0]["value"]) and "present")
for k in ("sv_ack", "sv_receipt", "last_addon_import", "maintenance", "autowatch", "addon_data", "hub.imported"):
    v = q("SELECT value FROM user_setting WHERE key=?", k)
    s = v[0]["value"] if v else None
    print(f"  {k}: {(s or '')[:260]}")
print("mail by fingerprint dup-ish (same char/kind/item/qty/amount, buckets 1 apart):",
      q("""SELECT COUNT(*) n FROM auction_mail a JOIN auction_mail b ON a.character_id=b.character_id AND a.kind=b.kind
           AND a.item_name=b.item_name AND a.quantity=b.quantity AND IFNULL(a.gross,0)=IFNULL(b.gross,0)
           AND b.occurred_at - a.occurred_at BETWEEN 1 AND 600000 AND a.mail_id < b.mail_id""")[0])
