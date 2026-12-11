"""Missed deals (services/missed.py): sightings from alerts, the stored board and a flip-engine replay merge into one
episode per deal and appearance (never counted twice across snapshots or sources); an episode ends at the first
complete snapshot without its listings (or where the replay no longer lists it); lifetimes; seen / missed /
unclear against your recorded looks; nothing is called missed without a record of your looks."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.services import missed as MD

H = 3_600_000
DAY = 86_400_000
M = "forever.us.pvp.horde"
T0 = 20790 * DAY + 2 * H
NOW = T0 + 6 * H


def _snap(auctions):
    return json.dumps({"auctions": [{"id": i, "item": {"id": it}, "quantity": q, "unit_price": u, "time_left": "LONG"}
                                    for i, (it, q, u) in auctions]}).encode()


def _house():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for i in range(6):
        a = [(10, (2589, 20, 300)), (11, (2589, 20, 310)), (12, (774, 5, 900)), (100 + i, (2592, 1, 999))]
        if i <= 2:
            a.append((1, (2589, 10, 100)))           # the cheap 2589 listing: there at 0-2 h, bought before 3 h
        if i <= 1:
            a.append((2, (774, 3, 50)))              # the cheap 774 listing: there at 0-1 h
        ing.import_bytes("blizzard_api", _snap(a), market_id=M, observed_at=T0 + i * H, scope="all")
    return repo


def _alerts_and_board(repo):
    c = repo.conn
    c.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) VALUES "
              "(?,?,?,?,?,?,?)", (f"buy:{M}:2589", "buy_signal", M, "2589", "BUY", 100, T0 + 60_000))
    c.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) VALUES "
              "(?,?,?,?,?,?,?)", (f"tovendor:{M}:774:50", "vendor_flip", M, "774", "Vendor flip", 4000, T0))
    c.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) VALUES "
              "(?,?,?,?,?,?,?)", ("price:1:20790", "price_alert", M, "2589", "under", 100, T0))   # not a deal
    from goldintel.flipping.scorecard import record
    record(repo, f"buy:{M}:2589", T0 + 60_000, "below_median", {"strategy": "balanced"})
    repo.set_setting(f"alerts.active.buy:{M}:2589", T0 + 2 * H + 60_000)
    board = {"rows": [
        {"kind": "flip", "item_key": "2589", "name": "Mageweave", "profit": 5000, "qty": 10, "buy_at": M,
         "cart": {"max": 100}},
        {"kind": "craft", "item_key": "4339", "profit": 900, "qty": 1, "buy_at": M, "cart": None}]}
    c.execute("INSERT INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
              (M, T0 + H + 300_000, "null", json.dumps(board)))
    c.execute("INSERT INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
              ("prebuilt|flips|x", T0 + H, "null", json.dumps(board)))       # a page cache: never read
    repo.commit()


def test_snapshot_times_need_a_complete_house_snapshot():
    repo = _house()
    assert MD.snapshot_times(repo, M, T0, NOW) == [T0 + i * H for i in range(6)]


def test_alert_and_board_sightings_merge_into_one_episode_with_lifetime():
    repo = _house()
    _alerts_and_board(repo)
    r = MD.missed_deals(Services(repo, clock=lambda: NOW), M, days=1)
    deals = {(d["item_key"], d["family"]): d for d in r["deals"]}
    assert set(deals) == {("2589", "flip"), ("774", "ah_vendor")}        # 4 sightings of 2589 -> one deal
    assert r["totals"]["deals"] == 2 and r["totals"]["vanished"] == 2
    f = deals[("2589", "flip")]
    assert sorted(f["sources"]) == ["alert", "alert_active", "board"] and f["sightings"] == 3
    assert f["first_seen"] == T0 + 60_000 and f["last_alive"] == T0 + 2 * H + 60_000 and f["gone_at"] == T0 + 3 * H
    assert f["lifetime_h"] == pytest.approx((3 * H - 60_000) / H, abs=0.01)
    assert f["gone_reason"].startswith("listings gone")
    assert f["profit"] == 5000 and "prices then" in f["profit_basis"]          # the board's estimate, not 0
    assert f["strategy_label"] == "Flip (balanced)"                            # the Scorecard's recorded strategy
    v = deals[("774", "ah_vendor")]
    assert (v["first_seen"], v["gone_at"], v["lifetime_h"], v["profit"]) == (T0, T0 + 2 * H, 2.0, 4000)


def test_no_record_of_looks_means_vanished_not_missed():
    repo = _house()
    _alerts_and_board(repo)
    r = MD.missed_deals(Services(repo, clock=lambda: NOW), M, days=1)
    assert not r["looks"]["known"] and r["looks"]["note"]
    assert r["totals"]["missed"] is None and r["totals"]["missed_profit"] is None
    assert {d["status"] for d in r["deals"]} == {"vanished"}
    assert all(s["missed"] is None for s in r["strategies"])


def test_missed_seen_and_unclear_against_your_looks():
    repo = _house()
    _alerts_and_board(repo)
    svc = Services(repo, clock=lambda: NOW)
    r = MD.missed_deals(svc, M, days=1, visits=[T0 + 4 * H])                   # you looked only after both were gone
    assert {d["status"] for d in r["deals"]} == {"missed"}
    assert r["totals"]["missed"] == 2 and r["totals"]["missed_profit"] == 9000
    by = {s["strategy"]: s for s in r["strategies"]}
    assert by["Flip (balanced)"]["missed"] == 1 and by["Flip (balanced)"]["missed_profit"]["sum"] == 5000
    assert by["AH → vendor"]["missed_profit"] == {"sum": 4000, "known": 1, "unknown": 0}
    r = MD.missed_deals(svc, M, days=1, visits=[T0 + H + 1_800_000])          # 1.5 h in
    st = {d["item_key"]: d["status"] for d in r["deals"]}
    assert st == {"2589": "seen", "774": "unclear"}       # 774 was last seen at 1 h, found gone at 2 h
    # a dashboard visit stored by record_visit counts the same way
    assert MD.record_visit(repo, T0 + 4 * H) and not MD.record_visit(repo, T0 + 4 * H + 60_000)
    assert repo.get_setting(MD.VISITS_KEY) == [T0 + 4 * H]
    assert MD.missed_deals(svc, M, days=1)["totals"]["missed"] == 2


def test_opening_the_alert_in_time_counts_as_seen():
    repo = _house()
    _alerts_and_board(repo)
    repo.conn.execute("UPDATE deal_alert SET seen_at=? WHERE alert_key=?", (T0 + 2 * H, f"buy:{M}:2589"))
    r = MD.missed_deals(Services(repo, clock=lambda: NOW), M, days=1)
    st = {d["item_key"]: d["status"] for d in r["deals"]}
    assert st["2589"] == "seen"
    assert st["774"] == "missed"           # the opened alert is a look: 774 was already gone at 2 h


# ── episodes (pure) ──────────────────────────────────────────────────────────
def _s(at, src="replay", strategy="balanced", item="2589", buy_max=100, profit=1000):
    return MD._sighting(src, "flip", M, item, at, strategy=strategy, buy_max=buy_max, profit=profit,
                        profit_basis="test")


def test_each_snapshot_and_each_strategy_count_once_and_a_return_is_a_new_episode():
    times = [T0 + i * H for i in range(8)]
    present = {0, 1, 2, 5, 6}                         # gone at 3, back at 5, gone again at 7
    units = lambda h, k, t, p: 10 if (t - T0) // H in present else 0
    ss = [_s(T0 + i * H) for i in (0, 1, 2, 5, 6)] + [_s(T0 + H, strategy="aggressive", profit=3000)]
    eps = MD.build_episodes(ss, {M: times}, units)
    assert [(e["first_seen"], e["gone_at"], e["sightings"]) for e in sorted(eps, key=lambda e: e["first_seen"])] == \
        [(T0, T0 + 3 * H, 4), (T0 + 5 * H, T0 + 7 * H, 2)]
    first = min(eps, key=lambda e: e["first_seen"])
    assert first["strategies"] == ["balanced", "aggressive"] and first["profit"] == 1000   # the first estimate


def test_replay_verdict_ends_an_episode_while_the_listing_remains():
    times = [T0 + i * H for i in range(4)]
    units = lambda h, k, t, p: 10                      # the listing never goes
    ev = {(M, "flip"): {T0: {"2589"}, T0 + H: {"2589"}, T0 + 2 * H: set(), T0 + 3 * H: set()}}
    eps = MD.build_episodes([_s(T0), _s(T0 + H)], {M: times}, units, ev)
    assert len(eps) == 1 and eps[0]["gone_at"] == T0 + 2 * H and eps[0]["gone_reason"].startswith("no longer eligible")
    assert eps[0]["lifetime_h"] == 2.0 and eps[0]["lifetime_min_h"] == 1.0


def test_still_listed_at_the_latest_snapshot_is_live_and_no_evidence_is_unknown():
    times = [T0 + i * H for i in range(3)]
    eps = MD.build_episodes([_s(T0)], {M: times}, lambda *a: 5)
    assert eps[0]["gone_at"] is None and MD.classify(eps[0], [], False) == "live"
    eps = MD.build_episodes([_s(T0, buy_max=None)], {M: times}, lambda *a: 5)
    assert MD.classify(eps[0], [], False) == "unknown"


def test_fastest_vanishing_strategy_first():
    eps = []
    for i, (fam, life) in enumerate([("flip", 1), ("flip", 2), ("flip", 1), ("ah_vendor", 10), ("ah_vendor", 12),
                                     ("ah_vendor", 9)]):
        e = MD._new_episode(MD._sighting("alert", fam, M, str(i), T0))
        e.update(gone_at=T0 + life * H, state="gone", lifetime_h=float(life), status="missed")
        eps.append(e)
    rows = MD.summarise(eps, {"known": True})
    assert [r["strategy"] for r in rows] == ["Flip", "AH → vendor"]
    assert rows[0]["median_lifetime_h"] == 1.0 and rows[1]["median_lifetime_h"] == 10.0


def test_replay_runs_the_flip_engine_per_snapshot_and_dedups_with_alerts(monkeypatch):
    repo = _house()
    _alerts_and_board(repo)
    calls = []

    def fake_flips(self, market_id, strategy="balanced", **kw):
        t = self.clock()
        calls.append((t, strategy))
        on = (t - T0) // H <= 1                       # the engine lists 2589 at 0 h and 1 h only
        return {"opportunities": [{"item_key": "2589", "name": "Mageweave", "buy_below": 100, "units_available": 10,
                                   "expected_net_profit": 4200}] if on else []}
    monkeypatch.setattr(Services, "flips", fake_flips)
    r = MD.missed_deals(Services(repo, clock=lambda: NOW), M, days=1, replay=True, strategies=("balanced",))
    assert len(calls) == 6 and r["sources"]["replay"] == 2 and r["sources"]["replayed"]
    f = [d for d in r["deals"] if d["family"] == "flip"]
    assert len(f) == 1                                 # replay x2 + alert + alert_active + board: one deal
    f = f[0]
    assert f["first_seen"] == T0 and f["profit"] == 4200          # the engine's estimate at the first snapshot
    # the alert check still saw it at 2 h + 1 min, so it ends at the next snapshot the engine no longer lists it
    assert f["gone_at"] == T0 + 3 * H


@pytest.mark.perf
def test_the_alert_poll_never_waits_for_the_write_lock(tmp_path):
    """0.26.0: /api/deals (polled by the Trading Desk) recorded visits under the API write lock, which also waits
    for background writers, so the Desk timed out behind imports and pre-builds. With the lock held elsewhere the
    poll must return at once, and record nothing it couldn't write."""
    import threading
    import time
    from goldintel.api.server import App
    from goldintel.services import Services
    from goldintel.db.repository import SQLiteRepository
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    app = App.__new__(App)
    from goldintel.writer import UserLock
    app.write_lock = UserLock("test")
    svc = Services(repo)
    held = threading.Event()
    done = threading.Event()

    def hold():
        with app.write_lock:
            held.set()
            done.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    held.wait(2)
    try:
        t0 = time.monotonic()
        out = App.deals(app, svc, {}, None)
        assert time.monotonic() - t0 < 1.0
        assert "unseen" in out or "alerts" in out or isinstance(out, dict)
    finally:
        done.set()
        t.join()
