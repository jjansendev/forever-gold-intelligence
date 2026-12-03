"""TAB-PAR-003 / TAB-GAMEB-004: the in-game tooltip row (GoldIntelData.lua, companion/datafile.bulk_items) carries
the same N-day median, days and resale as the app's Item page (item_detail) for the same item and house:
the app's 30-day window (day > today-30, not 31 days), auctionhouse.fyi days where the house has none of its
own, the median rounded as the app rounds it (not truncated), and "last seen" from the newest raw
observation (not the day's rollup). All ids and prices are SYNTHETIC."""
import json

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import analysis as AN
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services

H = 3_600_000
NOW = 1_795_000_000_000 + 12 * H
TODAY = NOW // DAY_MS
M = "forever.us.pvp.horde"
ITEM = 9_600_001


def _daily(repo, day, v):
    repo.save_price_daily({"market_id": M, "item_key": str(ITEM), "day": day, "min_unit": v, "p10_unit": v,
                           "median_unit": v, "mean_unit": v, "max_unit": v, "market_value": v, "units_listed": 40,
                           "listings": 8, "snapshots": 2, "outliers_removed": 0, "sources": "blizzard_api",
                           "confidence": 0.8, "computed_at": 1})


def build():
    AN.invalidate()
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    # two raw scans 3 days ago (nothing current): 800 then 900, so the day's rollup is not the last price seen
    for ts, p in ((NOW - 3 * DAY_MS - 6 * H, 800), (NOW - 3 * DAY_MS - 2 * H, 900)):
        obs = [{"item_id": ITEM, "quantity": 4, "unit_buyout": p, "auction_ref": f"{ts}-{i}"} for i in range(8)]
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                         parser="json", market_id=M, scope="all")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 20 * DAY_MS)
    # own days today-30 .. today-12 (today-30 is outside the app's 30-day window), alternating so the median of
    # an even count is a half copper; auctionhouse.fyi days today-11 .. today-5 where the house has none
    for i, day in enumerate(range(TODAY - 30, TODAY - 11)):
        _daily(repo, day, 1001 if i % 2 else 1000)
    for day in range(TODAY - 11, TODAY - 4):
        repo.conn.execute("INSERT INTO external_daily (source, market_id, item_key, day, low, last, quantity, fetched_at) "
                          "VALUES ('ahfyi',?,?,?,?,?,?,?)", (M, str(ITEM), day, 990, 1002, 50, NOW))
    repo.commit()
    AN.invalidate()
    return svc


def test_tooltip_row_matches_the_item_page():
    svc = build()
    d = svc.item_detail(M, str(ITEM))
    a = d["analysis"]
    trust: dict = {}
    items, _ = datafile.bulk_items(svc.repo, svc, M, [str(ITEM)], {}, NOW, trust)
    tr = trust["tr"]
    f = dict(zip(("mv", "min", "dpd", "med", "sig", "code", "lo", "cf", "days", "ag", "rs"), items[ITEM].split(",") + [""] * 11))
    med, days = int(f["med"]), int(f["days"] or tr.get("days", 0))
    rs = int(f["rs"]) if f["rs"] else (int(f["mv"]) if f["mv"] else None)
    cf = int(f["cf"] or tr.get("cf", 0))

    assert a["days_of_history"] == 26                       # 18 own + 7 auctionhouse.fyi + the scanned day
    assert med == a["hist_median_30d"] and days == a["days_of_history"]
    assert rs == d["sell_quote"]["value"]
    assert cf == round(d["sell_quote"]["confidence"] * 100)

def test_tooltip_uses_the_last_raw_price_not_the_days_rollup():
    from goldintel.companion import trustexport as TX
    from goldintel.market.quote import TrustModel
    svc = build()
    model = TrustModel(svc.repo, svc.h, M, NOW)
    hv = [(day, 1000) for day in range(TODAY - 20, TODAY - 3)] + [(TODAY - 3, 850)]
    seen = NOW - 3 * DAY_MS - 2 * H
    t = TX.item_trust(model, str(ITEM), st=None, observed_at=None, source=None, hv_days=hv, units_usual=None,
                      snapshots=1, demand=None, now=NOW, seen_at=lambda: seen,
                      last_seen=lambda ts: (900, "addon") if ts == seen else None)
    # sell side, nothing current: the lower of the median (1000) and the last price seen: 900, the raw scan,
    # not the day's 850 rollup; dated by that scan
    assert t["rs"] == 900 and t["basis"] == "last_seen" and t["observed_at"] == seen
