"""PERF: inventory_snapshot keeps every snapshot (only an EMPTY location is cleared); the 'latest' queries
scan all of it. Synthetic history: 3 characters x 4 locations x 150 items x S snapshots."""
import sys, sqlite3, time, re, os
sys.path.insert(0, "/home/claude/bughunt/src/core")
sql = open("/home/claude/bughunt/src/core/goldintel/db/schema.sql").read()
ddl = re.search(r"CREATE TABLE IF NOT EXISTS inventory_snapshot \((.*?)\n\);", sql, re.S).group(0)
Q = {
 "item_detail held (services.py:726)": ("SELECT quantity FROM inventory_snapshot WHERE item_id=? AND observed_at=(SELECT MAX(observed_at) FROM inventory_snapshot s2 WHERE s2.character_id=inventory_snapshot.character_id AND s2.location=inventory_snapshot.location)", (1005,)),
 "latest per char/location (tracker/inventory_health)": ("SELECT s.item_id, s.location, s.quantity, s.observed_at FROM inventory_snapshot s JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot GROUP BY character_id, location) m ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at", ()),
 "ingame intel (intel.py:105)": ("SELECT item_id, quantity FROM inventory_snapshot WHERE observed_at=(SELECT MAX(observed_at) FROM inventory_snapshot s2 WHERE s2.character_id=inventory_snapshot.character_id AND s2.location=inventory_snapshot.location)", ()),
}
for S in (1, 3, 10, 30, 300):
    c = sqlite3.connect(":memory:"); c.execute(ddl)
    rows = [(ch, loc, 1000 + i, 5, t * 3600_000) for t in range(S) for ch in (1, 2, 3)
            for loc in ("bags", "bank", "auctions", "mail") for i in range(150)]
    c.executemany("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", rows)
    out = []
    for name, (q, p) in Q.items():
        if name.startswith("ingame") and S > 30: out.append(name + ": skipped (quadratic)"); continue
        t = time.perf_counter(); c.execute(q, p).fetchall(); out.append(f"{name}: {1000*(time.perf_counter()-t):.0f} ms")
    print(f"snapshots={S:5d} rows={len(rows):8d}  " + " | ".join(out))
