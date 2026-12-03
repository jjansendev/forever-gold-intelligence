"""Event playbooks (eventplaybook.py + data/event_playbook.json): the file validates against Forever's client
catalogue and cites sources; the Events page's view has hand-checked numbers on a small fixture (prices,
holdings, craft cost vs sell after the cut, suggested actions); the measured response around an event and
its kept copy; the small flags for Deals/Crafting/briefing; the in-game "Upcoming" line."""
import copy
import gzip
import json
from importlib import resources
from types import SimpleNamespace

import pytest

from goldintel import eventplaybook as EP
from goldintel.db.seeds import BUILT_IN_EVENTS
from goldintel.market.history import DAY_MS, epoch_day
from goldintel.services import Services

from test_engines import MKT, T0, H, Market

GFPP, EFIRE, DREAM, VIAL, LOTUS = 13457, 7068, 13463, 8925, 13468
DAYS = 20
NOW = T0 + (DAYS - 1) * DAY_MS + 7 * H
TODAY = epoch_day(NOW)


def catalogue_names() -> dict[int, str]:
    raw = gzip.decompress(resources.files("goldintel").joinpath("data/recipes.json.gz").read_bytes())
    return {int(k): v["name"] for k, v in json.loads(raw)["items"].items()}


# ── the file ─────────────────────────────────────────────────────────────────
def test_playbook_file_validates_against_the_forever_catalogue():
    doc = EP.load()
    assert EP.validate(doc, catalogue_names()) == []
    assert doc["format"] == 1 and doc["version"]
    names = catalogue_names()
    for k in doc.get("not_in_forever") or []:                     # left out on purpose: Forever's client lacks them
        assert k not in names.values()


def test_every_claim_has_sources_and_no_invented_magnitudes():
    doc = EP.load()
    for k, s in doc["sources"].items():
        assert s["url"].startswith("https://") and s["publisher"] and s["accessed"], k
    for k, h in doc["history"].items():
        assert h["sources"] and h["summary"], k
        assert h["magnitude"] is None or isinstance(h["magnitude"], str), k     # null = not quantified by a source
    for pk, p in doc["playbooks"].items():
        for it in p["items"]:
            assert it["why"] and it["confidence"] in ("high", "medium", "low"), (pk, it["name"])
            # an item without past evidence is never claimed with more than medium confidence
            if not it["evidence"]:
                assert it["confidence"] != "high", it["name"]
    for s in doc["schedule"]:
        assert s["sources"]
        if s["status"] == "confirmed":
            assert len(s["when"]) == 10                           # an ISO date, only when confirmed
        else:
            assert not s["when"][:4].isdigit() or "-" not in s["when"]     # windows, never an invented date


def test_the_built_in_raid_event_has_its_playbook_and_date():
    doc = EP.load()
    keys = {e["key"]: e for e in BUILT_IN_EVENTS}
    for k, e in doc["events"].items():
        assert k in keys
        import datetime
        assert (datetime.date.fromisoformat(e["date"]) - datetime.date(1970, 1, 1)).days == keys[k]["day"]
    assert doc["events"]["forever-raids-2026-12-09"]["playbooks"] == ["raid_general", "fire_resistance"]


def test_recipes_match_the_catalogue_recipes():
    raw = json.loads(gzip.decompress(resources.files("goldintel").joinpath("data/recipes.json.gz").read_bytes()))
    by_id = {r["id"]: r for r in raw["recipes"]}
    for p in EP.load()["playbooks"].values():
        for it in p["items"]:
            rc = it.get("recipe")
            if rc:
                r = by_id[rc["recipe_id"]]
                assert r["makes"][0] == it["item_id"] and r["reagents"] == rc["reagents"], it["name"]


def test_validate_reports_problems():
    doc = copy.deepcopy(EP.load())
    doc["history"]["classic-p1-mc-ony"]["sources"].append("nowhere")
    it = doc["playbooks"]["fire_resistance"]["items"][0]
    it["item_id"] = 1
    it["confidence"] = "sure"
    del doc["history"]["sod-p4-mc"]["magnitude"]
    errs = "\n".join(EP.validate(doc, catalogue_names()))
    assert "unknown source nowhere" in errs and "confidence must be" in errs and "magnitude must be given" in errs
    assert "item 1 is" in errs or "item 1 is not in the catalogue" in errs


def test_items_for_flags_materials_from_the_recipes_but_not_vendor_ones():
    rows = {r["item_id"]: r for r in EP.items_for(["fire_resistance"])}
    assert rows[GFPP]["role"] == "consumable"
    fire = rows[EFIRE]
    assert fire["role"] == "material" and {"item_id": GFPP, "name": "Greater Fire Protection Potion", "qty": 1} in fire["used_in"]
    assert rows[DREAM]["role"] == "material"
    assert VIAL not in rows                                       # Crystal Vial: a vendor sells it
    both = EP.items_for(["raid_general", "fire_resistance"])
    assert len({r["item_id"] for r in both}) == len(both)         # each item once
    assert next(r for r in both if r["item_id"] == DREAM)["playbooks"] == ["raid_general", "fire_resistance"]


# ── the fixture market ───────────────────────────────────────────────────────
def snap(mk, ts, prices):
    rows = []
    for item, price in prices.items():
        rows += [{"id": item * 1000 + (ts // DAY_MS) % 1000 * 10 + i, "item": {"id": item}, "quantity": 10, "unit_price": price,
                  "time_left": "VERY_LONG"} for i in range(5)]
    mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": rows}).encode(), market_id=MKT, observed_at=ts, scope="commodities")


@pytest.fixture
def world():
    """20 days of flat prices: Greater Fire Protection Potion 1g50s, Elemental Fire 50s, Dreamfoil 20s,
    Black Lotus 1g (1g30s on the last day); Crystal Vial 20c at a vendor. The built-in Dec 9 raid event."""
    mk = Market()
    r = mk.repo
    for iid, nm in ((GFPP, "Greater Fire Protection Potion"), (EFIRE, "Elemental Fire"), (DREAM, "Dreamfoil"),
                    (VIAL, "Crystal Vial"), (LOTUS, "Black Lotus")):
        r.upsert_item(iid, name=nm, source="addon", updated_at=T0)
    r.add_vendor_price(1, "Vendor", VIAL, 20, 1, False, T0, "addon")
    r.commit()
    for d in range(DAYS):
        t = T0 + d * DAY_MS
        snap(mk, t, {GFPP: 15000, EFIRE: 5000, DREAM: 2000, LOTUS: 13000 if d == DAYS - 1 else 10000})
        for item in (GFPP, EFIRE, DREAM, LOTUS):
            mk.h.rollup_day(MKT, str(item), epoch_day(t))
    # the built-in event, moved 2 days ahead of the fixture's clock
    r.conn.execute("UPDATE content_event SET day=? WHERE key='forever-raids-2026-12-09'", (TODAY + 2,))
    cid = r.upsert_character("Me", "us", faction="horde")
    r.replace_inventory(cid, "bags", {GFPP: 99}, NOW - 5 * DAY_MS)          # older snapshot: not counted
    r.replace_inventory(cid, "bags", {GFPP: 4}, NOW - H)
    r.replace_inventory(cid, "bank", {GFPP: 6, EFIRE: 3}, NOW - H)
    r.commit()
    eid = r.one("SELECT event_id FROM content_event WHERE key='forever-raids-2026-12-09'")["event_id"]
    return mk, Services(r, lambda: NOW), eid


def test_view_before_the_event_hand_checked(world):
    mk, svc, eid = world
    v = EP.view(svc, MKT, eid)
    assert v["days_until"] == 2 and v["phase"] == "stock" and not v["started"]
    assert [p["key"] for p in v["playbooks"]] == ["raid_general", "fire_resistance"]
    assert v["label"] == "estimate, not a guarantee" and v["cut_rate"] == 0.05
    rows = {r["item_id"]: r for r in v["items"]}
    g = rows[GFPP]
    assert g["market_value"] == 15000 and g["median_30d"] == 15000 and g["now_vs_usual"] == 0
    assert g["held"] == {"bags": 4, "bank": 6, "auctions": 0, "total": 10}
    # materials: Elemental Fire 5000 + Dreamfoil 2000 + Crystal Vial 20 (vendor) = 7020; sells 15000, 14250 after 5%
    c = g["craft"]
    assert (c["cost"], c["sell"], c["net"], c["margin"]) == (7020, 15000, 14250, 7230) and c["missing"] == []
    codes = [a["code"] for a in g["actions"]]
    assert codes == ["craft", "hold"]
    assert "Craft before launch: materials 70s 20c vs 1g 42s 50c after the 5% cut" == g["actions"][0]["text"]
    assert g["estimate"] is True
    f = rows[EFIRE]
    assert f["role"] == "material" and f["held"]["total"] == 3
    assert [a["code"] for a in f["actions"]] == ["stock_mats"] and "+0% vs its usual price" in f["actions"][0]["text"]
    lot = rows[LOTUS]
    assert lot["market_value"] == 13000 and lot["median_30d"] == 10000
    assert lot["actions"][0]["code"] == "wait" and "+30%" in lot["actions"][0]["text"]
    assert VIAL not in rows
    nope = rows[274273]                                            # a Forever flask with no prices here
    assert nope["market_value"] is None and nope["actions"][0]["code"] == "no_price"
    assert v["summary"]["held_items"] == 2 and v["summary"]["measured_items"] == 0


def test_actions_rules():
    base = {"role": "material", "market_value": 100, "median_30d": 100, "held": None}
    assert EP.actions(base, "stock", 0.05)[0]["code"] == "stock_mats"
    assert EP.actions({**base, "market_value": 125}, "stock", 0.05)[0]["code"] == "wait"
    assert EP.actions({**base, "market_value": 110}, "stock", 0.05)[0]["code"] == "watch"
    cons = {"role": "consumable", "market_value": 120, "median_30d": 100, "held": {"total": 5},
            "craft": {"cost": 150, "net": 114, "margin": -36}}
    assert [a["code"] for a in EP.actions(cons, "launch", 0.05)] == ["sell"]          # +20% >= +15%
    assert [a["code"] for a in EP.actions({**cons, "market_value": 110}, "launch", 0.05)] == ["hold_or_sell"]
    assert [a["code"] for a in EP.actions({**cons, "market_value": 100}, "stock", 0.05)] == ["stock", "hold"]
    assert "cheaper than crafting it" in EP.actions({**cons, "market_value": 100}, "stock", 0.05)[0]["text"]
    assert EP.actions(cons, "after", 0.05)[0]["code"] == "measured"
    thin = EP.actions({**base, "provisional": True, "days_of_history": 2}, "stock", 0.05)
    assert thin[-1]["code"] == "thin" and "2 day(s)" in thin[-1]["text"]


def test_measured_response_math():
    mk = Market()
    r = mk.repo
    day = 20_000
    rows = [(day - 3, 100, 50), (day - 2, 110, 40), (day - 1, 120, 60), (day, 150, 20), (day + 1, 160, 30)]
    for d, mv, u in rows:
        r.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, snapshots, "
                       "outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,1,1,0,'x',1,0)", (MKT, "5", d, mv, u))
    for d, s1, s2 in ((day - 3, 1, 1), (day - 2, 2, 2), (day - 1, 3, 3), (day, 5, 5), (day + 1, 6, 6)):
        for src, s in (("a", s1), ("b", s2)):                        # two sources on a day are added up
            r.conn.execute("INSERT INTO demand2_daily VALUES (?,?,?,?,?,0,0,0,0,0,0,0,0,0,0,0,0)", (MKT, "5", d, src, s))
    r.commit()
    m = EP.measure(r, MKT, "5", day, day + 1)
    assert (m["before"], m["after"]) == (110, 155)
    assert m["price_x"] == round(155 / 110, 4) and m["change"] == round(155 / 110 - 1, 4)
    assert (m["units_before"], m["units_after"], m["supply_x"]) == (50, 25, 0.5)
    assert (m["sales_before"], m["sales_after"], m["sales_x"]) == (4, 11, 2.75)
    assert (m["days_before"], m["days_after"]) == (3, 2)
    assert EP.measure(r, MKT, "5", day - 1, day + 1) is None        # only 2 days before: not measured


def test_after_the_event_measured_kept_and_learned_at_the_next_event(world):
    mk, svc, eid = world
    r = mk.repo
    past = TODAY - 5
    r.conn.execute("INSERT INTO content_event (name, day, categories, created_at) VALUES ('Old raids', ?, "
                   "'raid_consumables,consumable_mats', 1)", (past,))
    old = r.one("SELECT event_id FROM content_event WHERE name='Old raids'")["event_id"]
    r.conn.execute("UPDATE price_daily SET market_value = market_value * 13 / 10 WHERE day >= ? AND item_key=?", (past, str(DREAM)))
    r.commit()
    v = EP.view(svc, MKT, old)
    assert v["started"] and v["phase"] == "launch" and v["playbooks"][0]["key"] == "raid_general"
    d = next(x for x in v["items"] if x["item_id"] == DREAM)
    assert d["measured"]["price_x"] == 1.3 and d["measured"]["before"] == 2000 and d["measured"]["after"] == 2600
    # kept by the daily maintenance, then the history is gone: the kept copy is shown at the next event
    assert EP.record(r, NOW) > 0
    kept = r.get_setting(EP.MEASURED_KEY)["events"][f"user:{old}"]["markets"][MKT][str(DREAM)]
    assert kept["price_x"] == 1.3 and kept["days_after"] == 6          # the event day and the 5 after it
    r.conn.execute("DELETE FROM price_daily WHERE item_key=? AND day >= ?", (str(DREAM), past - 7))
    r.commit()
    nxt = next(x for x in EP.view(svc, MKT, eid)["items"] if x["item_id"] == DREAM)
    assert nxt["learned"][0]["event"] == "Old raids" and nxt["learned"][0]["basis"] == "kept result"
    assert nxt["learned"][0]["price_x"] == 1.3 and nxt["learned"][0]["this_house"]


def test_record_freezes_a_complete_window(world):
    mk, svc, _ = world
    r = mk.repo
    r.conn.execute("INSERT INTO content_event (name, day, categories, created_at) VALUES ('Older', ?, 'raid_consumables', 1)",
                   (TODAY - 9,))
    r.commit()
    EP.record(r, NOW)
    key = "user:" + str(r.one("SELECT event_id FROM content_event WHERE name='Older'")["event_id"])
    first = r.get_setting(EP.MEASURED_KEY)["events"][key]["markets"][MKT][str(DREAM)]
    assert first["days_after"] == 7
    r.conn.execute("UPDATE price_daily SET market_value = 1 WHERE item_key=?", (str(DREAM),))
    r.commit()
    EP.record(r, NOW + DAY_MS)
    assert r.get_setting(EP.MEASURED_KEY)["events"][key]["markets"][MKT][str(DREAM)] == first


def test_maintenance_records_before_pruning(world, monkeypatch):
    mk, _svc, _ = world
    calls = []
    monkeypatch.setattr(EP, "record", lambda repo, now: calls.append(now))
    from goldintel import maintenance
    maintenance._tail_prune_rows(mk.repo, TODAY)
    assert calls == [TODAY * DAY_MS]


def test_playbooks_for_user_events(world):
    mk, svc, _ = world
    r = mk.repo
    assert EP.playbooks_for(r, {"event_id": 50, "categories": "raid_consumables"}) == ["raid_general"]
    assert EP.playbooks_for(r, {"event_id": 50, "categories": "fishing_gear"}) == []
    assert EP.playbooks_for(r, {"event_id": 50, "categories": "raid_consumables", "recurs": "weekly:1"}) == []
    r.set_setting(EP.PLAYBOOKS_KEY, {"50": ["raid_general", "nature_resistance", "gone"]})
    assert EP.playbooks_for(r, {"event_id": 50, "categories": "raid_consumables"}) == ["raid_general", "nature_resistance"]


def test_flags_for_deals_crafting_and_briefing(world):
    mk, svc, _ = world
    f = EP.flags(mk.repo, TODAY)
    assert f[GFPP]["days"] == 2 and f[GFPP]["role"] == "consumable" and f[GFPP]["confidence"] == "high"
    assert f[EFIRE]["role"] == "material" and VIAL not in f
    assert EP.flags(mk.repo, TODAY, horizon=1) == {}
    b = svc.briefing(MKT)
    line = b["lines"][-1]
    assert line.startswith("Upcoming: Raids unlock") and "in 2 days" in line and "estimate, not a guarantee" in line
    assert b["line_trust"][-1]["flags"] == ["estimate"] and b["facts"]["upcoming_event"]["days_until"] == 2
    assert len(b["lines"]) == len(b["line_trust"]) == len(b["line_items"])


def test_api_add_event_with_playbooks_and_schedule(tmp_path):
    from goldintel.api.server import App
    # through a file database: the API path (playbooks on add, validated; the announced schedule)
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "e.db")
    SQLiteRepository(db).close()
    app = App(db, clock=lambda: NOW)
    out = app.dispatch("POST", "/api/events", {}, json.dumps({"name": "Spring", "date": "2027-04-06",
                                                                "playbooks": ["raid_general", "frost_resistance"]}).encode())
    assert out["ok"] and out["event_id"]
    from goldintel.api.server import ApiError
    with pytest.raises(ApiError):
        app.dispatch("POST", "/api/events", {}, json.dumps({"name": "X", "date": "2027-04-06", "playbooks": "fire"}).encode())
    r = SQLiteRepository(db)
    assert r.get_setting(EP.PLAYBOOKS_KEY)[str(out["event_id"])] == ["raid_general", "frost_resistance"]
    r.close()
    sched = app.dispatch("GET", "/api/event-schedule", {}, b"")
    assert any(s["when"] == "Spring 2027" for s in sched["schedule"])


def test_in_game_upcoming_line(world):
    from goldintel.companion.ingame import deals
    mk, svc, _ = world
    up = EP.upcoming(mk.repo, TODAY)
    assert up["days"] == 2 and up["playbooks"] == ["raid_general", "fire_resistance"]
    ev = deals.event_line(SimpleNamespace(svc=svc), MKT, up)
    assert ev["n"] == "Raids unlock: Barrow Deeps, Hyjal Summi…" and ev["d"] == 2
    assert ev["s"] == ["Dreamfoil", "Elemental Fire"]           # materials at or below their usual price, playbook order
    assert deals.event_line(SimpleNamespace(svc=svc), MKT, None) is None


def test_in_game_deals_section_carries_the_line_per_house(world):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    import ingame_harness as IH
    from goldintel.companion.ingame import deals
    mk, svc, _ = world
    data = IH.build_data([("deals", deals)], svc=svc, now_ms=NOW, houses={"horde": MKT})
    sec = data["ext"]["deals"]
    # e/w: the event's epoch day and sell window, so the game counts down from today (TAB-PAR-008)
    assert sec["ev"]["horde"] == {"n": "Raids unlock: Barrow Deeps, Hyjal Summi…", "d": 2, "s": ["Dreamfoil", "Elemental Fire"],
                                  "e": NOW // 86_400_000 + 2, "w": EP.load()["timing"]["sell_window_days"]}
    assert set(sec["houses"]["horde"]) == {"flips", "cross", "tovendor", "fromvendor"}      # the lists stay lists only
