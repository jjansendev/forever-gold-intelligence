"""Content events: the Dec 9 raid unlock is built in; stockpile plan before, measured change after."""
import json

from goldintel.events import classify, measured, plan
from goldintel.market.history import DAY_MS, epoch_day
from goldintel.services import Services

from test_engines import MKT, T0, H, Market

FLASK, HERB, VIAL, AXE = 9_300_001, 9_300_002, 9_300_003, 9_300_004


def market(event_day_offset=5):
    mk = Market()
    r = mk.repo
    r.upsert_item(FLASK, name="Flask of Titans", class_id=0, subclass_id=3, quality=1, source="addon", updated_at=T0)
    r.upsert_item(HERB, name="Gromsblood", class_id=7, subclass_id=9, quality=1, source="addon", updated_at=T0)
    r.upsert_item(VIAL, name="Crystal Vial", class_id=7, quality=1, source="addon", updated_at=T0)
    r.upsert_item(AXE, name="Axe", class_id=2, quality=2, source="addon", updated_at=T0)
    r.add_vendor_price(1, "Vendor", VIAL, 20, 1, False, T0, "addon")
    pid = r.one("SELECT profession_id FROM profession WHERE name='Alchemy'")["profession_id"]
    r.conn.execute("INSERT INTO recipe (recipe_id, name, profession_id, source, verification) VALUES (1,'Flask',?,'x','unverified')", (pid,))
    r.conn.executemany("INSERT INTO recipe_reagent (recipe_id, item_id, quantity) VALUES (1,?,?)", [(HERB, 10), (VIAL, 1)])
    r.conn.execute("INSERT INTO recipe_output (recipe_id, item_id, qty_min, qty_max) VALUES (1,?,1,1)", (FLASK,))
    r.commit()
    for d in range(20):
        t = T0 + d * DAY_MS
        rows = []
        for item, price in ((FLASK, 50_000), (HERB, 2_000), (AXE, 9_000)):
            rows += [{"id": item * 100 + d * 10 + i, "item": {"id": item}, "quantity": 5, "unit_price": price + i,
                      "time_left": "VERY_LONG"} for i in range(6)]
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": rows}).encode(), market_id=MKT, observed_at=t, scope="all")
        # 6 h later 3 auctions per item are gone early: demand
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": [x for x in rows if x["id"] % 10 >= 3]}).encode(),
                            market_id=MKT, observed_at=t + 6 * H, scope="all")
        for item in (FLASK, HERB, AXE):
            mk.h.rollup_day(MKT, str(item), epoch_day(t))
    now = T0 + 19 * DAY_MS + 7 * H
    r.conn.execute("INSERT INTO content_event (name, day, categories, created_at) VALUES ('Raids', ?, "
                   "'raid_consumables,consumable_mats', 1)", (epoch_day(now) + event_day_offset,))
    r.commit()
    eid = r.one("SELECT event_id FROM content_event WHERE name='Raids'")["event_id"]
    return mk, Services(r, lambda: now), eid


def test_built_in_raid_event():
    mk = Market()
    ev = mk.repo.one("SELECT * FROM content_event WHERE key='forever-raids-2026-12-09'")
    assert ev and ev["day"] * DAY_MS // 1000 == 1796774400 and "blizzard" in ev["source"].lower()   # 2026-12-09 UTC


def test_categories_include_recipe_mats_but_not_vendor_ones():
    mk, svc, _ = market()
    c = classify(mk.repo, [FLASK, HERB, VIAL, AXE], {"raid_consumables", "consumable_mats"})
    assert c == {FLASK: "raid_consumables", HERB: "consumable_mats"}


def test_plan_before_the_event():
    mk, svc, eid = market()
    p = plan(svc, MKT, eid, rise=0.25, stock_days=7)
    assert p["days_until"] == 5 and not p["started"]
    f = next(r for r in p["items"] if r["item_id"] == FLASK)
    assert f["stock_units"] >= 1 and f["cost"] == f["avg_cost"] * f["stock_units"] or abs(f["cost"] - f["avg_cost"] * f["stock_units"]) < f["stock_units"]
    assert f["breakeven_price"] == round(f["avg_cost"] / 0.95) and f["breakeven_rise"] > 0
    assert f["scenario_profit"] == round(f["median_30d"] * 1.25 * 0.95 * f["stock_units"] - f["cost"])
    assert {r["item_id"] for r in p["items"]} == {FLASK, HERB}
    assert p["totals"]["items"] == 2 and "your scenario" in p["assumptions"][0]


def test_measured_after_the_event():
    mk, svc, eid = market(event_day_offset=-5)          # the event was 5 days ago
    ev_day = mk.repo.one("SELECT day FROM content_event WHERE event_id=?", (eid,))["day"]
    # prices of the last 5 days were 30% higher
    mk.repo.conn.execute("UPDATE price_daily SET market_value = market_value * 13 / 10 WHERE day >= ? AND item_key=?",
                         (ev_day, str(FLASK)))
    mk.repo.commit()
    p = plan(svc, MKT, eid)
    assert p["started"]
    f = next(r for r in p["items"] if r["item_id"] == FLASK)
    assert abs(f["measured"]["change"] - 0.30) < 0.01
    assert abs(p["categories"]["raid_consumables"]["median_change"] - 0.30) < 0.01
    assert measured(mk.repo, MKT, str(FLASK), ev_day + 100, ev_day + 100) is None


def test_api_add_and_delete(tmp_path):
    from goldintel.api.server import App
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "e.db")
    SQLiteRepository(db).close()
    app = App(db)
    app.dispatch("POST", "/api/events", {}, json.dumps({"name": "Spring raids", "date": "2027-03-09"}).encode())
    evs = app.dispatch("GET", "/api/events", {}, b"")
    mine = next(e for e in evs if e["name"] == "Spring raids")
    assert mine["source"] == "you" and mine["categories"] == "raid_consumables,consumable_mats"
    built = [e["name"] for e in evs if e["key"]]
    assert len(built) == 3
    app.dispatch("POST", f"/api/events/{evs[0]['event_id']}/delete", {}, b"")          # built-in: kept
    app.dispatch("POST", f"/api/events/{mine['event_id']}/delete", {}, b"")
    assert sorted(e["name"] for e in app.dispatch("GET", "/api/events", {}, b"")) == sorted(built)
    app.dispatch("POST", "/api/events", {}, json.dumps({"name": "Guild night", "date": "2026-12-03", "weekly": True,
                                                        "categories": ["raid_consumables"]}).encode())
    g = next(e for e in app.dispatch("GET", "/api/events", {}, b"") if e["name"] == "Guild night")
    assert g["recurs"] == "weekly:3"


def test_darkmoon_dates_and_weekly_fishing():
    from goldintel.events import dmf_start, next_occurrence, occurrences
    assert dmf_start(2026, 11) == 20766 and dmf_start(2026, 12) == 20794      # Nov 9 and Dec 7 2026 (reported)
    assert occurrences({"day": 20765, "recurs": "weekly:6"}, 20766, 20780) == [20772, 20779]   # Sundays
    assert next_occurrence({"day": 20766, "recurs": "dmf"}, 20795) == dmf_start(2027, 1)


def test_recurring_pattern_measured_from_past_occurrences():
    """A lure that's cheap early in the week and peaks on tournament Sunday: the plan finds the
    cheap day, the expensive day and the spread after the cut."""
    mk = Market()
    r = mk.repo
    LURE = 9_400_001
    r.upsert_item(LURE, name="Aquadynamic Fish Attractor", class_id=0, quality=1, source="addon", updated_at=T0)
    r.commit()
    first = epoch_day(T0)
    import datetime as dt
    for d in range(42):
        day = first + d
        wd = (dt.date(1970, 1, 1) + dt.timedelta(days=day)).weekday()
        price = {0: 800, 1: 700, 2: 750, 3: 800, 4: 900, 5: 1000, 6: 1100}[wd]
        r.save_price_daily({"market_id": MKT, "item_key": str(LURE), "day": day, "min_unit": price, "p10_unit": price,
                            "median_unit": price, "mean_unit": price, "max_unit": price, "market_value": price,
                            "units_listed": 50, "listings": 10, "snapshots": 24, "outliers_removed": 0,
                            "sources": "blizzard_api", "confidence": 1, "computed_at": 1})
    now = (first + 42) * DAY_MS + H
    svc = Services(r, lambda: now)
    ev = r.one("SELECT event_id FROM content_event WHERE key='stv-fishing-weekly'")
    r.conn.execute("UPDATE content_event SET day=? WHERE key='stv-fishing-weekly'", (first - 7,))
    p = plan(svc, MKT, ev["event_id"])
    lure = next(x for x in p["items"] if x["item_id"] == LURE)
    pr = lure["profile"]
    assert pr["cycles"] >= 5 and pr["buy_offset"] == -5 and pr["sell_offset"] == 0      # Tuesday -> Sunday
    assert abs(pr["spread"] - (1100 / 700 - 1)) < 0.01
    assert abs(lure["net_spread"] - ((1100 / 700) * 0.95 - 1)) < 0.01
    assert p["recurring"] and 0 <= p["days_until"] <= 6
