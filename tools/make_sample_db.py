"""Create a SAMPLE database for dashboard development and tests.

Everything here is SYNTHETIC: item ids 9000001+, names prefixed 'Sample', invented prices.
The database is flagged sample_data=True so the dashboard shows a banner. Never point the
real server at this file.

Usage: python3 tools/make_sample_db.py sample.db
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from goldintel.companion.importer import import_export  # noqa: E402
from goldintel.db.repository import SQLiteRepository, now_ms  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

DAY, HOUR = 86_400_000, 3_600_000
ITEMS = {  # id: (name, quality, base price copper, class, subclass)
    9000001: ("Sample Ore", 1, 1000, 7, 7), 9000002: ("Sample Bar", 1, 1700, 7, 7),
    9000003: ("Sample Vial", 1, 20, 7, 0), 9000005: ("Sample Herb", 1, 450, 7, 9),
    9000006: ("Sample Potion", 1, 1400, 0, 1), 9000007: ("Sample Cloth", 1, 180, 7, 5),
    9000008: ("Sample Bandage", 1, 600, 0, 7), 9000009: ("Sample Sword", 3, 450000, 2, 7),
}


def build(path: str, seed: int = 42) -> str:
    rnd = random.Random(seed)
    p = Path(path)
    if p.exists():
        p.unlink()
    repo = SQLiteRepository(path)
    repo.set_setting("sample_data", True)
    m = canonical_market("us", "pvp", "horde")
    repo.upsert_market(m)
    repo.set_setting("default_market", m.market_id)
    now = now_ms()
    if now - now // DAY * DAY < 2 * HOUR:     # first 2 h of a UTC day: build as of the end of the day before (below)
        now = now // DAY * DAY - 1
    svc = IngestService(repo, clock=lambda: now + HOUR)
    for iid, (name, q, base, cls, sub) in ITEMS.items():
        repo.upsert_item(iid, name=name, quality=q, vendor_sell=max(1, base // 8), class_id=cls, subclass_id=sub,
                         source="sample", verification="unverified", updated_at=now)
    aid = 1
    live: dict[int, list[dict]] = {}
    # Snapshot times: three per past UTC day (04:00, 12:00, 20:00 of that day) and "today" three snapshots 2 h,
    # 1 h and 0 h before `now`. Daily rows are UTC days: a past snapshot placed relative to `now` fell into the
    # next day after 20:00 UTC, and today's snapshots straddled midnight before 02:00 UTC; either made the
    # sample's numbers depend on the time of day (the sample flip vanished between 20:00 and midnight UTC, the
    # sample vendor flip just after midnight). So in the first 2 h of a UTC day the sample is built as of the end
    # of the previous day (set above): its newest snapshot is then up to 2 h old, which every page treats as fresh.
    day0 = now // DAY * DAY
    for d in range(45, -1, -1):
        for hour in (0, 8, 16) if d else (0, 6, 12):
            ts = day0 - d * DAY + (4 + hour) * HOUR if d else now - (12 - hour) * HOUR // 6
            auctions = []
            for iid, (_, _, base, _, _) in ITEMS.items():
                drift = 1 + 0.15 * __import__("math").sin(d / 6 + iid % 7)
                if iid == 9000003:
                    drift = 1.0                         # a steady market ...
                price = base * drift
                if iid == 9000003 and d == 0:
                    price *= 0.7                        # ... with a dip today: the sample flip (not a falling market)
                if iid == 9000001 and d == 0:
                    price *= 0.62                       # an undervalued material today
                if iid == 9000009 and d == 0:
                    price *= 2.4                        # a spike in a thin market
                keep = [a for a in live.get(iid, []) if rnd.random() > 0.3]
                n_new = rnd.randint(2, 6) if iid != 9000009 else rnd.randint(0, 1)
                for _ in range(n_new):
                    keep.append({"id": aid, "item": {"id": iid}, "quantity": 1 if iid == 9000009 else rnd.choice([5, 10, 20]),
                                 "unit_price": max(1, int(price * rnd.uniform(0.92, 1.25))), "time_left": "VERY_LONG"})
                    aid += 1
                if iid == 9000001 and d == 0:
                    for a in keep:
                        a["unit_price"] = int(price * rnd.uniform(0.95, 1.1))
                live[iid] = keep
                auctions += keep
            svc.import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=m.market_id,
                             observed_at=ts, scope="commodities", note="SAMPLE")
    # the neutral house (addon scans only: no third-party source covers it); some items cheaper, some dearer
    nm = canonical_market("us", "pvp", "neutral")
    repo.upsert_market(nm)
    for d in range(6, -1, -1):
        ts = now - d * DAY - 2 * HOUR
        obs = []
        for iid, (_, _, base, _, _) in ITEMS.items():
            factor = (0.45, 1.0, 1.9, 0.8, 1.5)[iid % 5]
            for k in range(3):
                obs.append({"item_id": iid, "quantity": 5, "unit_buyout": int(base * factor * (1 + 0.04 * k)),
                            "auction_ref": f"n{d}:{iid}:{k}"})
        svc.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                             sort_keys=True).encode(), parser="json", market_id=nm.market_id,
                         scope="all", note="SAMPLE neutral")
    # characters, recipes, sessions, ledger via the addon fixture format
    fixture = (ROOT / "core" / "tests" / "fixtures" / "GoldIntel_sample.lua").read_text()
    shift = (now // 1000) - 1795003600
    import re
    fixture = re.sub(r'(\["(?:t|startT|endT)"\] = )(\d+)', lambda mm: f"{mm.group(1)}{int(mm.group(2)) + shift}", fixture)
    fixture = re.sub(r'"Player-0-0A1B2C3D-(\d+)"', lambda mm: f'"Player-0-0A1B2C3D-{int(mm.group(1)) + shift}"', fixture)
    import_export(repo, fixture.encode())
    # a second recipe and more sessions for richer screens
    repo.upsert_recipe(recipe_id=9100002, name="Sample Healing Potion", profession_id=171,
                       reagents=[(9000005, 2), (9000003, 1)], outputs=[(9000006, 1, 1)], source="sample",
                       verification="unverified", skill_colors=(1, 55, 75, 95))
    repo.upsert_recipe(recipe_id=9100003, name="Sample Bandage", profession_id=129,
                       reagents=[(9000007, 2)], outputs=[(9000008, 1, 1)], source="sample", verification="unverified",
                       skill_colors=(1, 40, 60, 80))
    repo.conn.execute("UPDATE recipe SET skill_orange=1, skill_yellow=125, skill_green=150, skill_grey=175 WHERE recipe_id=9100001")
    repo.set_known_recipes(1, [9100002, 9100003], now)
    repo.set_profession(1, 171, 60, 150, now)
    for i, zone in enumerate(["Sample Highlands", "Sample Highlands", "Sample Marsh", "Sample Peaks"]):
        start = now - (i + 1) * DAY
        cur = repo.conn.execute("INSERT INTO farming_session (character_id, started_at, ended_at, zone, source, notes, "
                                "consumables_cost, external_ref) VALUES (1,?,?,?,?,?,?,?)",
                                (start, start + (1 + i % 2) * HOUR, zone, "sample", json.dumps({"lootCopper": 15000 + i * 4000}),
                                 500, f"sample-{i}"))
        repo.conn.execute("INSERT INTO farming_session_item VALUES (?,?,?)",
                          (cur.lastrowid, 9000007 if zone == "Sample Marsh" else 9000001, 60 + 20 * i))
    repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) VALUES (?,?,?,?,?)",
                      (m.market_id, "9000001", "below", 800, now))
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", (m.market_id, "9000005", now))
    repo.conn.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, acquired_at, source) "
                      "VALUES (1,?,?,?,?,?,?)", (m.market_id, "9000005", 200, 380, now - 5 * DAY, "sample"))
    repo.commit()
    Services(repo, lambda: now).refresh_rollups(0)
    repo.close()
    return path


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "sample.db"
    if arg.startswith("-"):                    # "--help" used to be taken as the file name and created a database
        raise SystemExit("usage: make_sample_db.py [path]   (default: sample.db)")
    print(build(arg))
