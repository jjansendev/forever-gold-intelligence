"""Demand calibration (market/calibration.py): own auctions -> mail outcomes + snapshot evidence ->
measured weights and share, with the defaults kept until there are enough samples; and the hourly
own-house Blizzard sync decision (sources/own_sync.py) with the network mocked."""
import json

import pytest

from goldintel.companion.datafile import to_lua
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import calibration as cal
from goldintel.market import demand
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS, W_HIGH, W_NEAR, classify_pair
from goldintel.markets import canonical_market
from goldintel.sources import own_sync

H = 3_600_000
MIN = 60_000
T_S = 1_795_600_000
T = T_S * 1000
HORDE = "forever.us.pvp.horde"
NEUTRAL = "forever.us.pvp.neutral"


@pytest.fixture(autouse=True)
def _pinned_calibration_clock(monkeypatch):
    """The importer calibrates with the real clock; the fixtures date everything from T_S, so the look-back
    windows (EVIDENCE_DAYS, LATE_LOOKBACK_MS) would slide out from under them as real time passes."""
    from goldintel.companion import importer
    monkeypatch.setattr(importer, "_calibrate", lambda repo: cal.refresh(repo, T + 12 * H))


def _sv(t_s, owned, mail=None):
    c = {"info": {"name": "Tess", "faction": "horde", "region": "us", "guid": "Player-1"},
         "owned": {"f": {"t": t_s, "list": owned}}}
    c.update(mail or {})
    return ("GoldIntelDB = " + to_lua({"schema": 1, "characters": {"Player-1": c}, "scans": []})).encode()


def _snap(repo, t, auctions):
    doc = {"auctions": [{"id": a, "item": {"id": 2589}, "quantity": 20, "buyout": b, "time_left": tl}
                        for a, b, tl in auctions]}
    return IngestService(repo).import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE,
                                            observed_at=t, scope="items")


def test_matcher_links_own_auctions_to_mail_and_snapshots():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    comp = (50, 1900, "VERY_LONG")                         # a competitor that stays: the floor (95 each)
    _snap(repo, T - 10 * MIN, [comp, (101, 2000, "LONG"), (102, 2000, "LONG"), (103, 2000, "LONG")])
    _snap(repo, T + 45 * MIN, [comp, (101, 2000, "LONG"), (103, 2000, "LONG")])        # 102 cancelled
    _snap(repo, T + 110 * MIN, [comp, (103, 2000, "LONG")])                            # 101 bought
    _snap(repo, T + 430 * MIN, [comp])                                                 # 103 expired (5 h gap)
    owned = [f"2589,20,2000,0,{7 * 3600},{aid}" for aid in (101, 102, 103)]
    mail = {"sales": [{"t": T_S + 7200, "id": 2589, "name": "Linen Cloth", "qty": 20, "gross": 2000, "cut": 100,
                       "net": 1900, "house": "Horde Auction House"}],
            "returns": [{"t": T_S + 1800, "id": 2589, "name": "Linen Cloth", "qty": 20, "why": "cancelled",
                         "house": "Horde Auction House"},
                        {"t": T_S + 7 * 3600, "id": 2589, "name": "Linen Cloth", "qty": 20, "why": "expired",
                         "house": "Horde Auction House"}]}
    import_export(repo, _sv(T_S, owned))
    import_export(repo, _sv(T_S + 8 * 3600, [], mail))             # later save: all three gone, mail read
    cal.refresh(repo, T + 9 * H)                  # (the import already ran it once; it's repeatable)
    rows = {r["auction_id"]: r for r in repo.query("SELECT * FROM own_auction_track")}
    assert set(rows) == {101, 102, 103}
    assert all(r["gone_at"] == T + 8 * H for r in rows.values())
    assert (rows[101]["outcome"], rows[101]["snap_class"]) == ("sold", "early_near")
    assert (rows[102]["outcome"], rows[102]["snap_class"]) == ("cancelled", "early_near")
    assert (rows[103]["outcome"], rows[103]["snap_class"]) == ("expired", "ambiguous")
    assert rows[101]["snap_floor"] == 95 and rows[101]["snap_unit"] == 100 and rows[101]["snap_seen"] == 2
    assert rows[102]["snap_gone_at"] == T + 45 * MIN
    assert all(r["outcome_source"] == "mail" and r["mail_id"] for r in rows.values())
    # one mail per auction: running again changes nothing
    assert cal.refresh(repo, T + 10 * H)["matched"] == 0
    s = cal.summary(repo, T + 10 * H)
    near = next(b for b in s["bands"] if b["band"] == "early_near")
    assert near["n"] == 2 and near["sold"] == 1 and near["cancelled"] == 1 and not near["used"]
    assert near["in_use"] == W_NEAR                          # too few samples: default kept
    assert s["totals"]["tracked"] == 3 and s["totals"]["labelled"] == 3


def test_addon_seen_sold_without_mail_counts_as_sold():
    repo = SQLiteRepository()
    import_export(repo, _sv(T_S, ["2589,20,2000,1,0,201"]))
    cal.refresh(repo, T + H)
    r = repo.one("SELECT outcome, outcome_source FROM own_auction_track WHERE auction_id=201")
    assert (r["outcome"], r["outcome_source"]) == ("sold", "addon")


def test_expiry_mail_far_from_the_auction_end_is_not_matched():
    repo = SQLiteRepository()
    mail = {"returns": [{"t": T_S + 3 * 3600, "id": 2589, "name": "Linen Cloth", "qty": 20, "why": "expired",
                         "house": "Horde Auction House"}]}
    import_export(repo, _sv(T_S, [f"2589,20,2000,0,{20 * 3600},301"], mail))   # ends at +20 h, mail at +3 h
    cal.refresh(repo, T + 4 * H)
    assert repo.one("SELECT outcome FROM own_auction_track WHERE auction_id=301")["outcome"] is None


def _labelled(repo, band, sold, cancelled, start=1000):
    for i in range(sold + cancelled):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, outcome, outcome_at, snap_class, updated_at) "
                          "VALUES (?,1,'f',?,2589,1,100,?,?,?,?,?,0)",
                          (start + i, HORDE, T, T, "sold" if i < sold else "cancelled", T + H, band))


def test_weight_fit_falls_back_to_default_until_enough_samples():
    repo = SQLiteRepository()
    _labelled(repo, "early_near", 5, 5)
    cal.fit_weights(repo, T)
    wn, wh, info = cal.weights(repo)
    assert (wn, wh) == (W_NEAR, W_HIGH) and not info["early_near"]["calibrated"]
    assert demand._weights(repo) == (W_NEAR, W_HIGH)
    _labelled(repo, "early_near", 22, 8, start=2000)          # now 27 sold / 13 cancelled (40 >= MIN_BAND_N)
    cal.fit_weights(repo, T)
    wn, wh, info = cal.weights(repo)
    expect = (27 + cal.PRIOR_K * W_NEAR) / (40 + cal.PRIOR_K)
    assert abs(wn - expect) < 1e-3 and info["early_near"]["n"] == 40 and info["early_near"]["calibrated"]
    assert wh == W_HIGH                                       # the other band has no samples: default
    assert demand._weights(repo) == (wn, W_HIGH)
    row = repo.one("SELECT * FROM demand_calibration WHERE band='early_near'")
    assert row["used"] == 1 and row["lo80"] < wn < row["hi80"]


def test_fit_band_shrinks_toward_default():
    w, lo, hi = cal.fit_band(0, 0, 0.8)
    assert w == 0.8 and lo < 0.8 < hi
    w, _, _ = cal.fit_band(100, 0, 0.8)
    assert 0.98 < w < 1.0


def test_classifier_weights_change_the_estimate_but_not_the_defaults():
    before = {"bz:1": ("2589", 10, 100, "LONG"), "bz:2": ("2589", 10, 100, "VERY_LONG")}
    after = {"bz:2": ("2589", 10, 100, "VERY_LONG")}
    d = classify_pair(before, after, H, False)["2589"]
    c = classify_pair(before, after, H, False, w_near=0.5)["2589"]
    assert d[FIELDS.index("early")] == c[FIELDS.index("early")] == 10
    assert d[0] == 8.0 and c[0] == 5.0


def test_share_measured_with_enough_auctions_else_default():
    repo = SQLiteRepository()
    now = T + 3 * 86_400_000
    day = epoch_day(now)
    row = [100.0, 0, 100, 0, 100, 0, 0, 10, 86_400_000, 24, 0, H, 10000]       # ~100 sold/day, hourly pairs
    demand.add_rows(repo, HORDE, day - 1, "own", {"2589": row})
    demand.add_rows(repo, HORDE, day, "own", {"2589": row})
    # 12 auctions of 10, each listed 8 h back to back over 4 days... 4 sold
    for i in range(12):
        start = now - 2 * 86_400_000 + i * 4 * H
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, first_time_left_s, outcome, outcome_source, outcome_at, updated_at) "
                          "VALUES (?,1,'f',?,2589,10,1000,?,?,?,?,'addon',?,0)",
                          (500 + i, HORDE, start, start, 8 * 3600, "sold" if i < 4 else "expired", start + 8 * H))
    cal.compute_shares(repo, now)
    sh = repo.one("SELECT * FROM demand_share WHERE item_key='2589'")
    assert sh["auctions"] == 12 and sh["sold_units"] == 40 and sh["used"] == 1
    assert abs(sh["listed_h"] - (11 * 4 + 8)) < 0.01
    d = demand.estimate(repo, HORDE, "2589", now)
    assert d["share_basis"]["source"] == "yours" and d["share"] == sh["share"]
    assert cal.SHARE_CLAMP[0] <= demand.share(d) <= cal.SHARE_CLAMP[1]
    # fewer auctions: measured but not used, sizing keeps 25%
    repo.conn.execute("DELETE FROM own_auction_track WHERE auction_id >= 505")
    cal.compute_shares(repo, now)
    d = demand.estimate(repo, HORDE, "2589", now)
    assert d["share_basis"]["source"] == "default" and demand.share(d) == demand.DEFAULT_SHARE
    assert d["share_basis"]["auctions"] == 5 and d["share_basis"]["measured"] is not None
    assert demand.share(None) == demand.DEFAULT_SHARE


# ── own-house sync ───────────────────────────────────────────────────────────────────────────────
class FakeClient:
    region = "us"

    def __init__(self, ts):
        self.ts, self.calls = ts, []

    def house_raw(self, rid, hid, commodities):
        self.calls.append((hid, commodities))
        doc = {"auctions": [{"id": 9000 + hid * 10 + int(commodities), "item": {"id": 2589}, "quantity": 5,
                             "unit_price" if commodities else "buyout": 500, "time_left": "LONG"}]}
        return json.dumps(doc).encode(), self.ts


def _houses(repo, now, horde_age, neutral_age):
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    repo.conn.execute("INSERT INTO character (name, region, faction, home_market_id) VALUES ('Tess','us','horde',?)", (HORDE,))
    repo.add_market_alias("blizzard", "us:house:110", HORDE, verified=True)
    repo.add_market_alias("blizzard", "us:house:116", NEUTRAL, verified=True)
    ing = IngestService(repo)
    for mk, a in ((HORDE, horde_age), (NEUTRAL, neutral_age)):
        if a is not None:
            ing.import_bytes("blizzard_api", json.dumps({"auctions": [{"id": 1 if mk == HORDE else 2, "item": {"id": 1},
                             "quantity": 1, "buyout": 10, "time_left": "LONG"}]}).encode(),
                             market_id=mk, observed_at=now - a, scope="items")
    repo.commit()


def test_own_sync_decision():
    repo = SQLiteRepository()
    now = T
    _houses(repo, now, 30 * MIN, 2 * H)
    d = own_sync.decide(repo, now, keys=True)
    by = {h["market_id"]: h for h in d["houses"]}
    assert set(by) == {HORDE, NEUTRAL}
    assert by[HORDE]["action"] == "fresh" and by[NEUTRAL]["action"] == "fetch" and by[NEUTRAL]["house_ids"] == [116]
    assert d["due"] == [NEUTRAL] and d["state"] == "due"
    assert own_sync.decide(repo, now, keys=False)["state"] == "no_keys"
    assert own_sync.decide(repo, now + 50 * MIN, keys=True)["due"] == [HORDE, NEUTRAL]   # horde now 80 min old
    repo.set_setting(own_sync.SETTING, False)
    assert own_sync.decide(repo, now, keys=True)["state"] == "off"


def test_own_sync_unmatched_house_is_skipped():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "alliance"))
    repo.conn.execute("INSERT INTO character (name, region, faction, home_market_id) VALUES ('Ann','us','alliance',?)",
                      ("forever.us.pvp.alliance",))
    d = own_sync.decide(repo, T, keys=True)
    assert [h["action"] for h in d["houses"]] == ["skip", "skip"] and d["due"] == []


def test_scheduled_sync_fetches_only_stale_own_houses(tmp_path):
    from goldintel.workers.sync import sync_once
    db = str(tmp_path / "own.db")
    repo = SQLiteRepository(db)
    _houses(repo, T, 30 * MIN, 2 * H)
    repo.set_setting("hub.last", {"state": "ok", "manifest_at": T - 20 * MIN})      # the shared repo is current overall
    repo.commit()
    repo.close()
    client = FakeClient(T - 5 * MIN)
    out = sync_once(db, client, now=lambda: T)
    assert client.calls == [(116, False), (116, True)]           # neutral only (horde is 30 min old)
    assert out["batches"] == 2 and [f["market_id"] for f in out["fetched"]] == [NEUTRAL]
    repo = SQLiteRepository(db)
    b = repo.query("SELECT demand2_prev FROM ingest_batch WHERE market_id=? AND observed_at=?", (NEUTRAL, T - 5 * MIN))
    assert len(b) == 2 and all(r["demand2_prev"] is not None for r in b)   # went through the demand pairing
    assert repo.get_setting("own_sync.last")["state"] == "ok"
    repo.close()
    # setting off: the old behaviour (skip while the repo is current)
    repo = SQLiteRepository(db)
    repo.set_setting(own_sync.SETTING, False)
    repo.commit()
    repo.close()
    out = sync_once(db, now=lambda: T + 30 * MIN)
    assert "skipped" in out and "fetched" not in out


def test_api_routes(tmp_path):
    from goldintel.api.server import App
    db = str(tmp_path / "api.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.commit()
    mail = {"sales": [{"t": T_S, "id": 2589, "name": "Linen Cloth", "qty": 20, "gross": 2000, "house": "Horde Auction House"}],
            "returns": [{"t": T_S - 100, "id": 2589, "name": "Linen Cloth", "qty": 10, "why": "expired",
                         "house": "Horde Auction House"}]}
    import_export(repo, _sv(T_S, [], mail))
    repo.close()
    app = App(db, clock=lambda: T + H)
    s = app.dispatch("GET", "/api/item-sales", {"market": HORDE, "item": "2589"}, b"")
    assert s["sales"] == 1 and s["expired"] == 1 and s["sell_through"] == 0.5 and s["avg_sale_unit"] == 100
    assert s["share"] == demand.DEFAULT_SHARE and s["share_basis"]["source"] == "default"
    c = app.dispatch("GET", "/api/calibration", {}, b"")
    assert [b["band"] for b in c["bands"]] == ["early_near", "early_high"] and all(b["n"] == 0 for b in c["bands"])
    assert app.dispatch("POST", "/api/calibration/refresh", {}, b"")["at"] == T + H
    o = app.dispatch("GET", "/api/own-sync", {}, b"")
    assert o["enabled"] is True and o["stale_after_min"] == 75
    o = app.dispatch("POST", "/api/own-sync", {}, json.dumps({"enabled": False}).encode())
    assert o["enabled"] is False and o["state"] == "off"


def test_own_sync_skips_a_house_matched_in_another_region():
    """GB-179 (GAP-008): an eu:house:N alias made the US client download US house N into a new
    provisional market, and the EU market stayed stale and was fetched again every hour."""
    repo = SQLiteRepository()
    eu = canonical_market("eu", "pvp", "horde")
    repo.upsert_market(eu)
    repo.conn.execute("INSERT INTO character (name, region, faction, home_market_id) VALUES ('Ann','eu','horde',?)",
                      (eu.market_id,))
    repo.add_market_alias("blizzard", "eu:house:116", eu.market_id, verified=True)
    repo.commit()
    d = own_sync.decide(repo, T, keys=True, region="us")
    h = next(x for x in d["houses"] if x["market_id"] == eu.market_id)
    assert h["action"] == "skip" and "region eu" in h["why"] and eu.market_id not in d["due"]
    d = own_sync.decide(repo, T, keys=True, region="eu")
    assert next(x for x in d["houses"] if x["market_id"] == eu.market_id)["action"] == "fetch"


# ── KI-25: a sale mail read after the addon already saw the auction sold ─────────────────────────
def _sale(t_s, gross=2000, qty=20, house="Horde Auction House", more=()):
    def one(t, g):
        r = {"t": t, "id": 2589, "name": "Linen Cloth", "qty": qty, "gross": g, "cut": 100, "net": g - 100}
        if house:
            r["house"] = house
        return r
    return {"sales": [one(t_s, gross), *(one(t, g) for t, g in more)]}


def _import(repo, t_s, owned, mail=None):
    """import_export that fails the test when the post-import calibration was skipped (the importer
    swallows errors there as a warning)."""
    rep = import_export(repo, _sv(t_s, owned, mail))
    assert not [w for w in rep.warnings if "calibration" in w], rep.warnings


def _track(repo, aid):
    return repo.one("SELECT outcome, outcome_source, outcome_at, mail_id FROM own_auction_track WHERE auction_id=?",
                    (aid,))


def test_late_sale_mail_links_and_redates_addon_sold_track():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,401"])
    assert _track(repo, 401)["outcome_source"] == "addon"
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600))
    r = _track(repo, 401)
    assert (r["outcome"], r["outcome_source"], r["outcome_at"]) == ("sold", "mail", T + 3600_000)
    assert r["mail_id"]
    assert cal.refresh(repo, T + 3 * H)["matched"] == 0          # idempotent
    assert _track(repo, 401)["outcome_at"] == T + 3600_000


def test_late_sale_mail_outside_window_is_not_linked():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,402"])
    _import(repo, T_S + 6 * 3600, [], _sale(T_S + 5 * 3600))      # far past seen-sold + 75 min
    r = _track(repo, 402)
    assert (r["outcome_source"], r["mail_id"]) == ("addon", None)


def test_late_sale_mail_with_two_fitting_tracks_stays_unlinked():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,403", "2589,20,2000,1,0,404"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600))
    assert [_track(repo, i)["outcome_source"] for i in (403, 404)] == ["addon", "addon"]


def test_late_sale_mail_exact_price_breaks_the_tie():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,405", "2589,20,2500,1,0,406"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600, gross=2500))
    assert _track(repo, 405)["outcome_source"] == "addon"
    assert _track(repo, 406)["outcome_source"] == "mail" and _track(repo, 406)["mail_id"]


def test_late_sale_mail_already_used_is_not_reused():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,407", "2589,20,2000,0,7200,408"])     # sold (addon) + still open
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600))                      # the open track takes the mail
    assert _track(repo, 408)["outcome_source"] == "mail"
    first = _track(repo, 408)["mail_id"]
    cal.refresh(repo, T + 3 * H)                       # the mail is used: not offered to 407 (would be UNIQUE)
    cal.refresh(repo, T + 4 * H)
    assert _track(repo, 408)["mail_id"] == first
    r = _track(repo, 407)
    assert (r["outcome_source"], r["mail_id"]) == ("addon", None)


def test_late_sale_mail_goes_to_the_open_track_first():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,409", "2589,20,2000,0,7200,410"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600))
    assert _track(repo, 410)["outcome_source"] == "mail" and _track(repo, 410)["outcome"] == "sold"
    assert _track(repo, 409)["outcome_source"] == "addon"


def test_late_sale_one_track_two_identical_mails_stays_unlinked():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,411"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3000, more=[(T_S + 3600, 2000)]))
    assert repo.one("SELECT COUNT(*) n FROM auction_mail WHERE kind='sale'")["n"] == 2
    assert _track(repo, 411)["outcome_source"] == "addon"


def test_late_sale_one_track_two_mails_exact_price_links():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,412"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3000, gross=1900, more=[(T_S + 3600, 2000)]))
    r = _track(repo, 412)
    assert (r["outcome_source"], r["outcome_at"]) == ("mail", T + 3600_000)
    assert repo.one("SELECT gross FROM auction_mail WHERE mail_id=?", (r["mail_id"],))["gross"] == 2000


def test_late_sale_mail_found_although_a_newer_open_track_exists():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,413"])
    _import(repo, T_S + 10 * 3600, [f"2589,10,3000,0,{3600 * 5},414"], _sale(T_S + 3600))   # open one is 10 h newer
    assert _track(repo, 413)["outcome_source"] == "mail"


def test_late_sale_mail_from_another_market_is_not_linked():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,415"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600, house="Neutral Auction House"))
    m = repo.one("SELECT market_id FROM auction_mail WHERE kind='sale'")["market_id"]
    assert m and m != repo.one("SELECT market_id FROM own_auction_track WHERE auction_id=415")["market_id"]
    assert _track(repo, 415)["outcome_source"] == "addon"


def test_late_sale_mail_without_a_market_links():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,416"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600, house=None))
    assert repo.one("SELECT market_id FROM auction_mail WHERE kind='sale'")["market_id"] is None
    assert _track(repo, 416)["outcome_source"] == "mail"


def test_late_sale_part_stack_mail_is_not_linked():
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,417"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + 3600, qty=10, gross=1000))
    assert _track(repo, 417)["outcome_source"] == "addon"


def test_late_sale_mail_window_edge():
    edge = 75 * 60                                   # last_seen + SALE_MAIL_DELAY (65 min) + SLACK (10 min)
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,418"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + edge))
    assert _track(repo, 418)["outcome_source"] == "mail"
    repo = SQLiteRepository()
    _import(repo, T_S, ["2589,20,2000,1,0,419"])
    _import(repo, T_S + 2 * 3600, [], _sale(T_S + edge + 1))
    assert _track(repo, 419)["outcome_source"] == "addon"


# ── KI-26: only recent addon-sold tracks are offered late mail ───────────────────────────────────
def _addon_sold_with_mail(sold_t_s=T_S):
    """An addon-sold track (last_seen = sold_t_s) and its unread-so-far sale mail 1 h later, inserted
    directly so the importer's own calibration (wall-clock now) does not link it first."""
    repo = SQLiteRepository()
    _import(repo, sold_t_s, ["2589,20,2000,1,0,501"])
    tr = repo.one("SELECT character_id, market_id, last_seen FROM own_auction_track WHERE auction_id=501")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "cut, net, fingerprint) VALUES (?,'sale',?,?,2589,20,2000,100,1900,'ki26')",
                      (tr["character_id"], tr["last_seen"] + 3600_000, tr["market_id"]))
    repo.commit()
    assert _track(repo, 501)["outcome_source"] == "addon"
    return repo, tr["last_seen"]


def test_late_mail_for_a_track_30_days_old_still_links():
    repo, seen = _addon_sold_with_mail()
    cal.match_outcomes(repo, seen + 30 * 86_400_000)
    assert _track(repo, 501)["outcome_source"] == "mail"


def test_late_mail_for_a_track_32_days_old_is_not_linked():
    repo, seen = _addon_sold_with_mail()
    cal.match_outcomes(repo, seen + 32 * 86_400_000)
    r = _track(repo, 501)
    assert (r["outcome"], r["outcome_source"], r["mail_id"], r["outcome_at"]) == ("sold", "addon", None, seen)


def test_late_lookback_boundary_is_31_days_inclusive():
    repo, seen = _addon_sold_with_mail()
    cal.match_outcomes(repo, seen + cal.LATE_LOOKBACK_MS + 1)
    assert _track(repo, 501)["outcome_source"] == "addon"
    cal.match_outcomes(repo, seen + cal.LATE_LOOKBACK_MS)
    assert _track(repo, 501)["outcome_source"] == "mail"


def test_old_addon_sold_track_does_not_pull_the_mail_look_back():
    repo, seen = _addon_sold_with_mail()
    now = seen + 40 * 86_400_000
    repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                      "buyout, first_seen, last_seen, updated_at) VALUES (502, 1, 'f', ?, 2589, 20, 2000, ?, ?, 0)",
                      (HORDE, now - H, now - H))
    seen_args = []
    real = repo.query

    def spy(sql, args=()):
        if "FROM auction_mail" in sql:
            seen_args.append(args)
        return real(sql, args)
    repo.query = spy
    cal.match_outcomes(repo, now)
    assert seen_args and seen_args[0][0] >= now - H - 10 * MIN         # not back at the 40-day-old track
    assert _track(repo, 501)["outcome_source"] == "addon"


def test_relinked_mail_drops_out_of_history_matches():
    from goldintel.market import history_match as hm
    repo, seen = _addon_sold_with_mail()
    mid = repo.one("SELECT mail_id FROM auction_mail WHERE fingerprint='ki26'")["mail_id"]
    repo.conn.execute("INSERT INTO own_auction_hist_match (mail_id, character_id, market_id, item_id, quantity, outcome, "
                      "outcome_at, status, candidates, confidence, auction_ref, snap_class, updated_at) VALUES "
                      "(?,1,?,2589,20,'sold',?,'matched',1,'high','bz:9999','early_near',0)", (mid, HORDE, seen))
    assert hm.totals(repo)["matched"] == 1 and hm.band_counts(repo)["early_near"]["sold"] == 1
    cal.match_outcomes(repo, seen + H)
    assert _track(repo, 501)["mail_id"] == mid
    assert hm.totals(repo)["matched"] == 0 and hm.totals(repo)["superseded"] == 1
    assert hm.band_counts(repo)["early_near"]["sold"] == 0


def test_late_lookback_is_31_days():
    assert cal.LATE_LOOKBACK_MS == 31 * 86_400_000


def test_late_mail_for_a_track_30_and_a_half_days_old_links():
    repo, seen = _addon_sold_with_mail()
    cal.match_outcomes(repo, seen + 30 * 86_400_000 + 12 * H)
    assert _track(repo, 501)["outcome_source"] == "mail"


def test_late_lookback_counts_from_last_seen_not_first_seen():
    repo, seen = _addon_sold_with_mail()
    now = seen + 30 * 86_400_000
    # posted 32 days ago, seen active until 30 days ago (2 days later), then seen sold: first_seen is out of range
    repo.conn.execute("UPDATE own_auction_track SET first_seen=? WHERE auction_id=501", (now - 32 * 86_400_000,))
    cal.match_outcomes(repo, now)
    assert _track(repo, 501)["outcome_source"] == "mail"


# ── KI-24: a time left of 0 (or less) is unrecorded, not "listed one full length ago" ─────────────
@pytest.mark.parametrize("tl", [0, -5])
def test_post_time_unrecorded_time_left_is_first_seen(tl):
    a = {"first_seen": T, "first_time_left_s": tl}
    assert cal._post_time(a) == T


def test_post_time_none_unchanged():
    assert cal._post_time({"first_seen": T, "first_time_left_s": None}) == T


@pytest.mark.parametrize("hours", [2, 8, 24])
def test_post_time_positive_time_left_unchanged(hours):
    a = {"first_seen": T, "first_time_left_s": hours * 3600}
    assert cal._post_time(a, (2 * 3600, 8 * 3600, 24 * 3600)) == T                # full length left: posted just now
    a = {"first_seen": T, "first_time_left_s": hours * 3600 - 1800}
    assert cal._post_time(a, (2 * 3600, 8 * 3600, 24 * 3600)) == T - 1800 * 1000   # 30 min into its length


def test_share_zero_time_left_adds_no_listed_time():
    repo = SQLiteRepository()
    now = T + 3 * 86_400_000
    start = now - 86_400_000
    repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                      "buyout, first_seen, last_seen, first_time_left_s, outcome, outcome_source, outcome_at, updated_at) "
                      "VALUES (1,1,'f',?,2589,10,1000,?,?,0,'sold','addon',?,0)", (HORDE, start, start, start + 3 * H))
    cal.compute_shares(repo, now)
    sh = repo.one("SELECT * FROM demand_share WHERE item_key='2589'")
    assert abs(sh["listed_h"] - 3) < 0.01                                          # seen -> ended, not 2 h earlier


# ── KI-30: a time left of 0 is an unknown end, not "ends at last_active" ─────────────────────────
def _tr(**kw):
    a = {"seen_sold": 0, "first_seen": T, "last_seen": T, "last_active": T, "time_left_s": 0, "gone_at": None,
         "snap_last_at": None, "snap_gone_at": None, "buyout": 2000, "quantity": 20}
    a.update(kw)
    return a


def _ml(kind, t, gross=2000):
    return {"kind": kind, "occurred_at": t, "gross": gross}


def test_expected_end_unknown_for_zero_or_negative_time_left():
    assert cal._expected_end(_tr(time_left_s=0)) is None
    assert cal._expected_end(_tr(time_left_s=-1)) is None
    assert cal._expected_end(_tr(time_left_s=None)) is None
    assert cal._expected_end(_tr(time_left_s=3600)) == T + 3_600_000


def test_zero_time_left_sale_at_3h_matches():
    assert cal._candidate_cost(_tr(), _ml("sale", T + 3 * H)) is not None


def test_zero_time_left_cancellation_at_2h_matches():
    assert cal._candidate_cost(_tr(), _ml("cancelled", T + 2 * H)) is not None


def test_zero_time_left_expiry_is_costlier_than_any_known_end_fit():
    c = cal._candidate_cost(_tr(), _ml("expired", T + 30 * MIN))
    assert c is not None and c > cal.EXPIRY_TOL_MS
    assert cal._candidate_cost(_tr(time_left_s=3600), _ml("expired", T + 30 * MIN)) < cal.EXPIRY_TOL_MS


def test_zero_time_left_expiry_needs_the_snapshot_bracket_and_the_longest_length():
    a = _tr(snap_last_at=T + 20 * MIN, snap_gone_at=T + 40 * MIN)
    assert cal._candidate_cost(a, _ml("expired", T + 30 * MIN)) == cal.EXPIRY_TOL_MS + 1
    assert cal._candidate_cost(a, _ml("expired", T + 45 * MIN)) == cal.EXPIRY_TOL_MS + 1 + 5 * MIN   # 5 min past it
    assert cal._candidate_cost(a, _ml("expired", T + 15 * MIN)) == cal.EXPIRY_TOL_MS + 1 + 5 * MIN   # 5 min before it
    assert cal._candidate_cost(a, _ml("expired", T + 60 * MIN)) is None
    assert cal._candidate_cost(a, _ml("expired", T + 5 * MIN)) is None
    assert cal._candidate_cost(_tr(), _ml("expired", T + max(cal.DURATIONS_S) * 1000 + cal.SLACK_MS + 1)) is None


def test_unknown_end_sale_window_covers_a_48h_listing():
    assert 48 * 3600 in cal.DURATIONS_S
    a = _tr(time_left_s=None)                                                      # the old 24 h fallback case
    assert cal._candidate_cost(a, _ml("sale", T + 30 * H)) is not None             # past the old fixed 24 h
    assert cal._candidate_cost(a, _ml("sale", T + 47 * H)) is not None             # near the end of a 48 h one
    assert cal._candidate_cost(a, _ml("sale", T + 49 * H + 66 * MIN)) is None


def test_known_end_auction_claims_the_expiry_before_a_zero_time_left_one():
    repo = SQLiteRepository()
    _import(repo, T_S - 3600, [])                                                  # creates the character
    cid = repo.one("SELECT character_id FROM character")["character_id"]
    for aid, tl in ((1, 4500), (2, 0)):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, last_active, time_left_s, first_time_left_s, updated_at) "
                          "VALUES (?,?,'f',?,2589,20,2000,?,?,?,?,?,0)", (aid, cid, HORDE, T, T, T, tl, tl))
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "cut, net, fingerprint) VALUES (?,'expired',?,?,2589,20,NULL,NULL,NULL,'ki30')",
                      (cid, T + 30 * MIN, HORDE))
    repo.commit()
    cal.match_outcomes(repo, T + 12 * H)
    assert _track(repo, 1)["outcome"] == "expired"
    assert _track(repo, 2)["outcome"] is None


def test_zero_time_left_cancellation_at_30h_matches():
    assert cal._candidate_cost(_tr(), _ml("cancelled", T + 30 * H)) is not None
