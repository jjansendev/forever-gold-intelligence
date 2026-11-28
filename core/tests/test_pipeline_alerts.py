"""Undercut alerts for your own auctions (once per auction per undercut event) and alerts evaluated
as soon as data lands."""
import json

from goldintel import alerts
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services

H = 3_600_000
T0 = 1_795_000_000_000
MK = "forever.us.pvp.horde"


def setup(auctions):
    """auctions: (item, qty, buyout, seen_at, time_left_s, auction_id)"""
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Grukk", "us", faction="horde", home_market_id=MK)
    repo.upsert_item(2770, name="Copper Ore", source="addon", updated_at=T0)
    for item, qty, buyout, seen, left, aid in auctions:
        # as a schema-2 addon records it: the whole auction and its unit (a row without a unit holds the
        # game's raw buyoutAmount, per unit for a commodity: GI-031, market/owned.py)
        repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status, time_left_s, seen_at, unit_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (cid, "f", MK, aid, item, qty, buyout, 0, left, seen, buyout // qty))
    repo.commit()
    return repo


def snapshot(repo, at, units, base=0):
    """A Blizzard commodities snapshot of Copper Ore: units = unit prices of 20-stacks."""
    auctions = [{"id": 5000 + base + i, "item": {"id": 2770}, "quantity": 20, "unit_price": u, "time_left": "LONG"}
                for i, u in enumerate(units)]
    IngestService(repo, clock=lambda: at + H).import_bytes(
        "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=MK, observed_at=at, scope="commodities")


def run(repo, now):
    out = []
    alerts.undercut_alerts(Services(repo, lambda: now), now, out)
    repo.commit()
    return out


def test_undercut_is_announced_once_per_event():
    repo = setup([(2770, 20, 20 * 50, T0, 24 * 3600, 111)])
    snapshot(repo, T0 + H, [50, 52, 60])                      # yours (50) is the cheapest
    assert run(repo, T0 + H + 60_000) == []
    snapshot(repo, T0 + 2 * H, [45, 50, 52, 60], base=100)    # someone lists at 45
    a = run(repo, T0 + 2 * H + 60_000)
    assert len(a) == 1 and a[0]["kind"] == "undercut" and a[0]["value"] == 5
    assert "Copper Ore" in a[0]["title"] and "45c" in a[0]["detail"] and "20 unit(s) listed below yours" in a[0]["detail"]
    snapshot(repo, T0 + 3 * H, [44, 50, 52], base=200)        # still undercut: same event, no new alert
    assert run(repo, T0 + 3 * H + 60_000) == []
    snapshot(repo, T0 + 4 * H, [50, 55], base=300)            # cheapest again: the event ends
    assert run(repo, T0 + 4 * H + 60_000) == []
    assert repo.get_setting("alerts.undercut_state") == {}
    snapshot(repo, T0 + 5 * H, [49, 50], base=400)            # undercut again: a new event, a new alert
    again = run(repo, T0 + 5 * H + 60_000)
    assert len(again) == 1 and again[0]["alert_key"] != a[0]["alert_key"]
    assert repo.one("SELECT COUNT(*) n FROM deal_alert WHERE kind='undercut'")["n"] == 2


def test_own_cheaper_auction_and_ended_auctions_do_not_alert():
    repo = setup([(2770, 20, 20 * 50, T0, 24 * 3600, 1),        # undercut only by your own one at 45
                  (2770, 20, 20 * 45, T0, 24 * 3600, 2),
                  (2770, 20, 20 * 80, T0 - 60 * H, None, 3)])    # seen 60 h ago: must have ended
    snapshot(repo, T0 + H, [45, 50, 60])
    assert run(repo, T0 + H + 60_000) == []


def test_auction_past_its_time_left_is_ignored():
    repo = setup([(2770, 20, 20 * 50, T0, 2 * 3600, 7)])        # 2 h left when seen
    snapshot(repo, T0 + 3 * H, [40, 50])
    assert run(repo, T0 + 3 * H + 60_000) == []


def test_evaluate_now_records_the_round_and_respects_the_switch():
    repo = setup([(2770, 20, 20 * 50, T0, 24 * 3600, 9)])
    snapshot(repo, T0 + H, [40, 50])
    new = alerts.evaluate_now(repo, "test", now=T0 + H + 60_000)
    assert any(d["kind"] == "undercut" for d in new)
    last = repo.get_setting("alerts.last_eval")
    assert last["reason"] == "test" and last["fp"] == list(alerts._fingerprint(repo))
    repo.set_setting("alerts", {"undercuts": False})
    repo.set_setting("alerts.undercut_state", {})
    assert not any(d["kind"] == "undercut" for d in alerts.evaluate_now(repo, "test", now=T0 + H + 120_000))


def test_hub_sync_evaluates_alerts_when_hooks_are_on(tmp_path, monkeypatch):
    from goldintel.sources import hub
    calls = []
    monkeypatch.setattr(alerts, "ARRIVAL_HOOKS", True)
    monkeypatch.setattr(alerts, "evaluate_now", lambda repo, reason, now=None: calls.append(reason) or [])
    monkeypatch.setattr(hub, "sync_hub", lambda repo, spec, http, now: {"batch_ids": [1], "manifest_at": T0})
    monkeypatch.setattr("goldintel.sources.house_match.match_houses", lambda repo, now: [])
    monkeypatch.setattr("goldintel.services.Services.refresh_rollups", lambda self, batch_ids=None: 0)
    db = str(tmp_path / "h.db")
    SQLiteRepository(db).close()
    out = hub.hub_sync_once(db, now=lambda: T0)
    assert out["state"] == "ok" and calls == ["data repo sync"]
    assert alerts.evaluate_soon(":memory:", "x") is None
