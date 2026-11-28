"""Daily history in the shared data repo: the fetcher folds hourly snapshots into one row per item per
day by the same rules as Gold Intel's own rollups, and the app fills the days it has no data for."""
import gzip
import json
import random

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import demand
from goldintel.market.stats import Listing, snapshot_stats
from goldintel.services import Services
from goldintel.sources import hub

from test_hub import FakeBlizzard, fetch, raw_server

H = 3_600_000
DAY = 24 * H
D0 = 20_400 * DAY                      # midnight UTC
FIELDS = ["min_unit", "p10_unit", "median_unit", "mean_unit", "max_unit", "market_value",
          "units_listed", "listings", "snapshots", "outliers_removed"]


def test_snapshot_stats_match_the_app():
    rnd = random.Random(7)
    for _ in range(400):
        n = rnd.randint(1, 25)
        base = rnd.randint(1, 50_000)
        rows = [(max(1, int(base * rnd.choice([1, 1, 1.1, 0.9, 0.01, 30, rnd.random() * 3]))), rnd.randint(1, 40))
                for _ in range(n)]
        if rnd.random() < 0.1:
            rows = [(base, rnd.randint(1, 5)) for _ in range(n)]          # zero-spread market
        ours = snapshot_stats([Listing(u, q) for u, q in rows])
        theirs = fetch.snapshot_stats(rows)
        assert theirs == [ours.min_unit, ours.p10_unit, ours.median_unit, ours.mean_unit, ours.max_unit,
                          ours.market_value, ours.units, ours.listings, ours.outliers_low + ours.outliers_high,
                          1 if ours.thin else 0]


class Market(FakeBlizzard):
    """One house whose listings change every hour: some sell (vanish early), new ones appear."""

    def __init__(self, lm):
        super().__init__({101: lm})

    def _resp(self, obj, headers=None):
        if obj.get("auctions") and "Last-Modified" in (headers or {}):
            commodities = obj["auctions"][0]["id"] % 100_000 >= 2000      # see test_hub.auctions()
            obj = {"auctions": self.book(self.lm[101], commodities)}
        return FakeBlizzard._resp(obj, headers)

    @staticmethod
    def book(lm, commodities):
        """Stackables in the commodities file, gear (with a random-suffix variant) in the items file."""
        hour = lm // H
        rnd = random.Random(hour)
        if not commodities:
            return [{"id": 900_000 + hour, "item": {"id": 2775, "bonus_lists": [5, 1]}, "quantity": 1,
                     "buyout": 5000 + rnd.randint(0, 9) * 7, "time_left": "VERY_LONG"},
                    {"id": 800_000 + hour, "item": {"id": 2776}, "quantity": 1,
                     "buyout": 900 + rnd.randint(0, 9) * 3, "time_left": "LONG"}]
        out = []
        for i in range(hour - 6, hour + 1):                 # auctions live ~6 h unless they "sell"
            r = random.Random(i)
            if i < hour and random.Random(i * 31 + hour).random() < 0.3:
                continue                                    # sold
            out.append({"id": 1000 + i, "item": {"id": 2770 + i % 3}, "quantity": r.randint(1, 20),
                        "unit_price": 100 + r.randint(0, 60), "time_left": "LONG" if hour - i < 4 else "SHORT"})
        return out


def run_hour(out, lm, now, **kw):
    api = fetch.Api("us", "id", "secret", opener=Market(lm))
    return fetch.run(api, out, 1, 24, 0, now=lambda: now, **kw)


def build_day(out, start=D0, hours=24, history_days=30):
    for k in range(hours):
        run_hour(out, start + k * H + 5 * 60_000, start + k * H + 23 * 60_000, history_days=history_days)


def test_history_day_equals_our_own_rollup(tmp_path):
    out = tmp_path / "data"
    # A: this computer was on all day and imported every snapshot itself, hour by hour.
    a = SQLiteRepository(str(tmp_path / "a.db"))
    for k in range(28):                                  # the day plus a few hours past the grace period
        run_hour(out, D0 + k * H + 5 * 60_000, D0 + k * H + 23 * 60_000)
        hub.sync_hub(a, "x/y", raw_server(out)[0], now=lambda: D0 + k * H + 30 * 60_000)
    m = json.loads((out / "manifest.json").read_text())
    assert [(h["day"], h["snapshots"]) for h in m["history"]] == [(D0 // DAY, 48)]   # items + commodities
    a.conn.execute("DELETE FROM price_daily"); a.conn.execute("DELETE FROM demand2_daily"); a.commit()
    Services(a, lambda: D0 + 28 * H).refresh_rollups(0, include_provisional=True)
    demand.backfill(a)

    # B: off all day; only the history file.
    b = SQLiteRepository(str(tmp_path / "b.db"))
    http, _ = raw_server(out)
    m2 = json.loads((out / "manifest.json").read_text())
    r = hub.import_history(b, m2, hub.base_url("x/y"), "us", http, D0 + 28 * H)
    assert r["days"] == 1 and not r["errors"]

    day = D0 // DAY
    q = f"SELECT item_key, {', '.join(FIELDS)} FROM price_daily WHERE day=? ORDER BY item_key"
    own, repo_rows = [tuple(x.values()) for x in a.query(q, (day,))], [tuple(x.values()) for x in b.query(q, (day,))]
    assert own and own == repo_rows
    assert any("|bz:1.5;" in k[0] for k in own)         # variants keyed exactly like ours
    market = b.one("SELECT market_id FROM price_daily LIMIT 1")["market_id"]
    a.conn.execute("UPDATE ingest_batch SET demand2_prev=NULL"); a.commit()
    demand.backfill(a)
    strip = lambda rows: [{k: v for k, v in r.items() if k not in ("source", "_k")} for r in rows]  # noqa: E731
    for (key,) in [(k[0],) for k in own]:
        ours = strip(demand.daily(a, market, key, day, day))
        theirs = strip(demand.daily(b, market, key, day, day))
        assert ours == theirs, key
    assert any(r["sales_est"] > 0 for k in own for r in demand.daily(a, market, k[0], day, day))


def test_history_fills_gaps_but_never_replaces_own_scans(tmp_path):
    out = tmp_path / "data"
    build_day(out, hours=28)
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    m = json.loads((out / "manifest.json").read_text())
    market = hub.house_market(r, "us", 101, "House 101")
    day = D0 // DAY
    base = {"p10_unit": 1, "median_unit": 1, "mean_unit": 1, "max_unit": 1, "market_value": 1, "units_listed": 1,
            "listings": 1, "outliers_removed": 0, "confidence": 1, "computed_at": 1, "min_unit": 1}
    r.save_price_daily({"market_id": market, "item_key": "2770", "day": day, **base, "snapshots": 3, "sources": "addon"})
    r.save_price_daily({"market_id": market, "item_key": "2771", "day": day, **base, "snapshots": 2,
                        "sources": "blizzard_api"})
    http, _ = raw_server(out)
    hub.import_history(r, m, hub.base_url("x/y"), "us", http, D0 + 28 * H)
    rows = {x["item_key"]: x for x in r.query("SELECT * FROM price_daily WHERE day=?", (day,))}
    assert rows["2770"]["sources"] == "addon" and rows["2770"]["market_value"] == 1      # own in-game scan kept
    assert rows["2771"]["snapshots"] > 2 and rows["2771"]["market_value"] > 1            # thinner Blizzard day replaced
    assert rows["2772"]["sources"] == "repo:blizzard_api"                                 # missing day filled (labelled)
    # A later rollup from this computer's few snapshots doesn't undo the fuller day.
    assert r.one("SELECT 1 FROM auction_observation LIMIT 1") is None
    snaps_before = rows["2772"]["snapshots"]
    Services(r, lambda: D0 + 28 * H).h.rollup_day(market, "2772", day)
    assert r.one("SELECT snapshots FROM price_daily WHERE item_key='2772' AND day=?", (day,))["snapshots"] == snaps_before
    # Imported once.
    again = hub.import_history(r, m, hub.base_url("x/y"), "us", http, D0 + 29 * H)
    assert again["days"] == 0


def test_seven_days_offline_still_gives_seven_days_of_history(tmp_path):
    out = tmp_path / "data"
    build_day(out, hours=7 * 24 + 4)
    m = json.loads((out / "manifest.json").read_text())
    assert len(m["history"]) == 7
    db = str(tmp_path / "gi.db")
    SQLiteRepository(db).close()
    http, _ = raw_server(out)
    import os
    os.environ["GOLDINTEL_HUB"] = "x/y"
    try:
        res = hub.hub_sync_once(db, http, now=lambda: D0 + 7 * DAY + 4 * H)
    finally:
        del os.environ["GOLDINTEL_HUB"]
    assert res["state"] == "ok" and res["history_days"] == 7
    r = SQLiteRepository(db)
    market = r.one("SELECT market_id FROM price_daily LIMIT 1")["market_id"]
    s = Services(r, lambda: D0 + 7 * DAY + 4 * H)
    summ = s.h.summary(market, "2770", (D0 + 7 * DAY) // DAY)
    assert summ["days_of_history"] >= 7


def test_history_expires_and_partials_stay_small(tmp_path):
    out = tmp_path / "data"
    build_day(out, hours=5 * 24 + 4, history_days=3)
    m = json.loads((out / "manifest.json").read_text())
    assert [h["day"] for h in m["history"]] == [D0 // DAY + 2, D0 // DAY + 3, D0 // DAY + 4]
    files = sorted(p.relative_to(out).as_posix() for p in (out / "history").rglob("*.gz"))
    assert files == [f"history/101/{d}.json.gz" for d in (D0 // DAY + 2, D0 // DAY + 3, D0 // DAY + 4)] + \
        [f"history/partial/101/{D0 // DAY + 5}.json.gz"]
    part = json.loads(gzip.decompress((out / files[-1]).read_bytes()))
    assert len(part["snaps"]) == 2 * 4                   # today's 4 hours, items + commodities
