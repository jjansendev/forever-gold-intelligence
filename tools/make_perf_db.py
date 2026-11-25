"""Realistic-SCALE synthetic database for performance work (never for real use).

Starts from the sample DB (characters, recipes, ledger) and adds what a real install accumulates
from the shared data repo: two faction houses snapshotted hourly (~8k listings each, persistent
auction ids with churn) and Neutral addon scans every 4 hours, over DAYS days, then rolls up.

Usage: python3 tools/make_perf_db.py perf.db [--days 7] [--items 2500] [--listings 8000]
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "tools"))

from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

HOUR = 3_600_000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--items", type=int, default=2500)
    ap.add_argument("--listings", type=int, default=8000)
    a = ap.parse_args()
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
                "auction_ref": f"n{h}:{i}:{k}"} for i in r.sample(items, 900) for k in range(2)]
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                         parser="json", market_id="forever.us.pvp.neutral", scope="all")
    print(f"neutral done, {time.time() - t0:.0f}s", flush=True)
    svc = Services(repo, clock=lambda: now)
    t1 = time.time()
    svc.refresh_rollups(now - (a.days + 1) * 86_400_000)
    print(f"rollups {time.time() - t1:.0f}s; rows:",
          repo.one("SELECT COUNT(*) n FROM auction_observation")["n"], flush=True)
    repo.close()


if __name__ == "__main__":
    main()
