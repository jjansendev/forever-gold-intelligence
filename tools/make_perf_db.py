"""Realistic-SCALE synthetic database for performance work (never for real use).

Starts from the sample DB (characters, recipes, ledger) and adds what a real install accumulates
from the shared data repo: two faction houses snapshotted hourly (~8k listings each, persistent
auction ids with churn) and Neutral addon scans every 4 hours, over DAYS days, then rolls up.

Usage: python3 tools/make_perf_db.py perf.db [--days 7] [--items 2500] [--listings 8000] [--old-layout] [--keep-raw]

At the end the app's own maintenance prune runs (force=True), so the raw tables hold what a running install
keeps (Blizzard snapshots: the last GOLDINTEL_BLIZZARD_RETENTION_DAYS days, default 4) and the prune is
exercised (GB-201). --keep-raw skips it and keeps every raw snapshot (the worst case before a prune).

--old-layout leaves auction_observation in the layout of databases created before the narrow dedup index
(GI-019): UNIQUE(source, market_id, auction_ref, observed_at) and ix_obs_batch, no (batch_id, auction_ref)
index. to_old_layout(path) does the same to any database (the route tests use it on the sample DB).
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "tools"))

from goldintel import maintenance  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

HOUR = 3_600_000
OBS_COLUMNS = ("obs_id, batch_id, source, market_id, item_key, item_id, item_level, auction_ref, quantity, unit_buyout, "
               "stack_buyout, bid, time_left, listing_count, observed_at, confidence")
OLD_OBS_DDL = """CREATE TABLE auction_observation (
    obs_id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER NOT NULL REFERENCES ingest_batch(batch_id),
    source TEXT NOT NULL, market_id TEXT NOT NULL REFERENCES market(market_id), item_key TEXT NOT NULL,
    item_id INTEGER NOT NULL, item_level INTEGER, auction_ref TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_buyout INTEGER CHECK (unit_buyout IS NULL OR unit_buyout > 0), stack_buyout INTEGER, bid INTEGER,
    time_left TEXT, listing_count INTEGER, observed_at INTEGER NOT NULL, confidence REAL NOT NULL,
    UNIQUE (source, market_id, auction_ref, observed_at))"""


def to_old_layout(path: str) -> int:
    """Rewrite auction_observation (same rows, same obs_id) in the pre-GI-019 layout. -> rows copied.
    Run it on a database no Gold Intel process has open."""
    c = sqlite3.connect(path)
    try:
        c.execute("PRAGMA foreign_keys = OFF")
        c.executescript(f"""BEGIN;
            ALTER TABLE auction_observation RENAME TO auction_observation_new;
            {OLD_OBS_DDL};
            INSERT INTO auction_observation ({OBS_COLUMNS}) SELECT {OBS_COLUMNS} FROM auction_observation_new;
            DROP TABLE auction_observation_new;
            CREATE INDEX ix_obs_item_time ON auction_observation (market_id, item_key, observed_at);
            CREATE INDEX ix_obs_batch ON auction_observation (batch_id);
            COMMIT;""")
        return c.execute("SELECT COUNT(*) FROM auction_observation").fetchone()[0]
    finally:
        c.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--items", type=int, default=2500)
    ap.add_argument("--listings", type=int, default=8000)
    ap.add_argument("--old-layout", action="store_true", help="auction_observation as in databases from before GI-019")
    ap.add_argument("--keep-raw", action="store_true", help="skip the maintenance prune: keep every raw snapshot")
    a = ap.parse_args(argv)
    import make_sample_db
    tmp = a.out + ".base"
    make_sample_db.build(tmp)
    shutil.move(tmp, a.out)
    repo = SQLiteRepository(a.out)
    rnd = random.Random(7)
    now = int(time.time() * 1000)
    items = list(range(9_100_000, 9_100_000 + a.items))
    base = {i: int(rnd.lognormvariate(7, 1.6)) + 5 for i in items}
    for i in items:
        repo.upsert_item(i, name=f"Perf Item {i - 9_100_000}", quality=rnd.choice([1, 1, 1, 2, 3]),
                         vendor_sell=max(1, base[i] // rnd.choice([4, 8, 20, 100])), source="manual", updated_at=now)
    for f in ("horde", "alliance", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    repo.commit()
    ing = IngestService(repo, clock=lambda: now)
    hours = a.days * 24
    t0 = time.time()
    for fac, seed in (("horde", 1), ("alliance", 2)):
        r = random.Random(seed)
        live: dict[int, tuple[int, int, int]] = {}
        next_id = seed * 10_000_000
        for h in range(hours, 0, -1):
            ts = now - h * HOUR
            # ~6% of listings sell/cancel each hour; new ones replace them
            for aid in [k for k in live if r.random() < 0.06]:
                del live[aid]
            while len(live) < a.listings:
                i = r.choice(items)
                drift = 1 + 0.25 * __import__("math").sin((ts / HOUR + i) / 37)
                live[next_id] = (i, r.choice([1, 1, 5, 10, 20]), max(1, int(base[i] * drift * r.uniform(0.85, 1.4))))
                next_id += 1
            doc = {"auctions": [{"id": k, "item": {"id": i}, "quantity": q, "unit_price": u, "time_left": "LONG"}
                                for k, (i, q, u) in live.items()]}
            ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=f"forever.us.pvp.{fac}",
                             observed_at=ts, scope="commodities")
        print(f"{fac}: {hours} snapshots, {time.time() - t0:.0f}s", flush=True)
    r = random.Random(3)
    for h in range(hours, 0, -4):
        ts = now - h * HOUR + 1800_000
        obs = [{"item_id": i, "quantity": r.choice([1, 5, 20]), "unit_buyout": max(1, int(base[i] * r.uniform(0.6, 1.6))),
                "auction_ref": f"n{h}:{i}:{k}"} for i in r.sample(items, min(900, len(items))) for k in range(2)]
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                         parser="json", market_id="forever.us.pvp.neutral", scope="all")
    print(f"neutral done, {time.time() - t0:.0f}s", flush=True)
    svc = Services(repo, clock=lambda: now)
    t1 = time.time()
    svc.refresh_rollups(now - (a.days + 1) * 86_400_000)
    print(f"rollups {time.time() - t1:.0f}s; rows:",
          repo.one("SELECT COUNT(*) n FROM auction_observation")["n"], flush=True)
    if not a.keep_raw:
        t2 = time.time()
        res = maintenance.prune(repo, now, force=True)
        print(f"prune {time.time() - t2:.0f}s: removed {res.get('removed_old', 0)} raw rows; rows:",
              repo.one("SELECT COUNT(*) n FROM auction_observation")["n"], flush=True)
    repo.close()
    if a.old_layout:
        print("old layout:", to_old_layout(a.out), "rows", flush=True)


if __name__ == "__main__":
    main()
