"""Tab audit, batch D (controls and the rest): server-side regressions. The dashboard side is in
tools/web_test/test_tab_d.js (test_dashboard_tab_d_js below), the addon side in tools/addon_test/test_tabd_*.lua."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.api.server import ApiError, App  # noqa: E402

HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("tabd") / "sample.db"))


@pytest.fixture()
def app(sample, tmp_path):
    db = str(tmp_path / "gi.db")
    shutil.copy(sample, db)
    a = App(db)
    a.local.keep_conn = True
    yield a
    a.release_thread()


def call(app, method, path, body=None, q=None):
    return app.dispatch(method, path, q or {}, json.dumps(body).encode() if body is not None else b"")


def svc(app):
    return app.services()


# ── TAB-APPA-002: a cloud model without its key ─────────────────────────────────
def test_briefing_with_a_cloud_model_and_no_key_keeps_the_rule_based_briefing(app, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    call(app, "POST", "/api/settings", {"llm": {"provider": "anthropic"}})
    out = call(app, "GET", "/api/briefing", q={"market": HORDE, "ai": "1"})
    assert "ANTHROPIC_API_KEY" in out["ai_note"] and out.get("facts") is not None


def test_advisor_with_a_cloud_model_and_no_key_answers_from_the_data(app, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    call(app, "POST", "/api/settings", {"llm": {"provider": "openai"}})
    out = call(app, "POST", "/api/advisor/chat", {"message": "what should I flip?", "profile": "balanced"})
    assert out["mode"] == "rule_based_fallback" and "OPENAI_API_KEY" in out["ai_note"] and out["answer"]


# ── TAB-APPA-011: compact with the maintenance worker off ───────────────────────
def test_compact_refused_when_the_maintenance_worker_is_off(app, monkeypatch):
    monkeypatch.setattr(App, "maintenance_worker", None)
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/db-compact", {})
    assert e.value.status == 409 and "GOLDINTEL_MAINTENANCE" in str(e.value)
    assert not call(app, "GET", "/api/db-compact")["requested"], "no request left behind"


# ── TAB-APPA-013 / TAB-APPA-020 (3): add and remove events ─────────────────────
@pytest.mark.parametrize("body,msg", [
    ({"name": "x", "date": "2026-12-20", "categories": []}, "pick at least one category"),
    ({"name": "x", "date": ""}, "pick a date"),
    ({"name": None, "date": "2026-12-20"}, "give the event a name"),
    ({"name": "x", "date": "20.12.2026"}, "the date must look like"),
])
def test_add_event_friendly_refusals(app, body, msg):
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/events", body)
    assert e.value.status == 400 and msg in str(e.value)


def test_add_event_default_categories_and_remove_drops_its_playbook(app):
    from goldintel.eventplaybook import PLAYBOOKS_KEY
    eid = call(app, "POST", "/api/events", {"name": "Raid", "date": "2026-12-20", "playbooks": ["raid_general"]})["event_id"]
    s = svc(app)
    assert s.repo.one("SELECT categories FROM content_event WHERE event_id=?", (eid,))["categories"] == "raid_consumables,consumable_mats"
    assert str(eid) in (s.repo.get_setting(PLAYBOOKS_KEY) or {})
    call(app, "POST", f"/api/events/{eid}/delete", {})
    assert str(eid) not in (svc(app).repo.get_setting(PLAYBOOKS_KEY) or {})


# ── TAB-APPA-018: backups to keep ──────────────────────────────────────────────
def test_backups_keep_goes_through_the_user_write_path(app, monkeypatch):
    seen = []
    real = App._user_write
    monkeypatch.setattr(App, "_user_write", lambda self, s, fn, what: (seen.append(what), real(self, s, fn, what))[1])
    assert call(app, "POST", "/api/backups/keep", {"keep": 4})["keep"] == 4
    assert seen == ["backups to keep"]
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/backups/keep", {"keep": 1.5})
    assert e.value.status == 400


# ── TAB-APPA-014: Send a test says why nothing went ─────────────────────────────
def test_notify_reports_why_an_enabled_channel_did_not_send(app, monkeypatch):
    from goldintel import alerts
    monkeypatch.setattr(alerts.sys, "platform", "linux")
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    call(app, "POST", "/api/alert-settings", {"enabled": True, "mac": True, "discord": True})
    out = call(app, "POST", "/api/deals/test", {})
    assert out["sent"] == []
    assert any("aren't supported on this system" in f for f in out["failed"])
    assert any("DISCORD_WEBHOOK_URL" in f for f in out["failed"])
    monkeypatch.setattr(alerts.sys, "platform", "darwin")
    failed: list = []
    alerts.notify(svc(app).repo, [{"alert_key": "t", "title": "T", "detail": "d"}],
                  runner=lambda *a, **k: type("R", (), {"returncode": 1, "stderr": b"boom"})(), failed=failed)
    assert any("osascript" in f for f in failed)


# ── TAB-APPA-012: price alerts carry the item's name ───────────────────────────
def test_price_alerts_list_names_the_item(app):
    call(app, "POST", "/api/alerts", {"market_id": HORDE, "item_key": "9000001", "direction": "below", "threshold": "1g"})
    rows = call(app, "GET", "/api/alerts")
    assert rows[0]["name"] == "Test Ore" and rows[0]["market_id"] == HORDE


# ── TAB-APPA-006: one money grammar ────────────────────────────────────────────
def test_decimal_amounts_the_dashboard_writes_can_be_typed_back(app):
    from goldintel.money import parse_money
    assert parse_money("1.5g") == 15000 and parse_money("2.55g") == 25500 and parse_money("12.5s") == 1250
    assert parse_money("35g/h") == 350000 and parse_money("0.65g") == 6500
    with pytest.raises(ValueError):
        parse_money("1.5")                                     # no unit: still refused
    call(app, "POST", "/api/alerts", {"market_id": HORDE, "item_key": "9000001", "direction": "below", "threshold": "6.5s"})
    call(app, "POST", "/api/alerts", {"market_id": HORDE, "item_key": "9000001", "direction": "pct_under_median", "threshold": "12.5%"})
    thr = sorted(r["threshold"] for r in call(app, "GET", "/api/alerts"))
    assert 650 in thr and 12 in thr
    assert call(app, "POST", "/api/settings", {"capital": "1.20g"})["capital"] == 12000
    assert call(app, "POST", "/api/settings", {"user_costs": {"9000005": "1.5g"}})["user_costs"]["9000005"] == 15000
    with pytest.raises(ApiError):
        call(app, "POST", "/api/alerts", {"market_id": HORDE, "item_key": "9000001", "direction": "supply_below", "threshold": "1.5"})


# ── TAB-APPA-010: why there's no disenchant value ──────────────────────────────
def test_disenchant_reason_when_the_item_level_is_unknown(app):
    tip = call(app, "GET", "/api/item-tip/9000009", q={"market": HORDE})
    assert tip["disenchant"]["value"] is None and "item level unknown" in tip["disenchant"]["why"]
    d = call(app, "GET", "/api/items/9000009", q={"market": HORDE})
    assert d["disenchant"] is None and "item level unknown" in d["disenchant_note"]
    assert call(app, "GET", "/api/items/9000001", q={"market": HORDE})["disenchant_note"] is None, "ore: no disenchant line"


# ── TAB-APPB-004: skip reasons group ───────────────────────────────────────────
def test_skip_reasons_group_without_each_items_numbers():
    from goldintel.services.flips import reason_group
    assert reason_group("no listings at or below 124c (cheapest 130c)") == reason_group("no listings at or below 423c (cheapest n/a)")
    assert reason_group("volatility 0.45 > 0.3") == reason_group("volatility 0.61 > 0.3")
    assert reason_group("confidence 0.42 < 0.5 (short-history threshold)") == "confidence below the strategy's minimum (short-history threshold)"
    assert reason_group("needs 7+ days of history (have 3)") == "needs 7+ days of history"
    assert reason_group("possible manipulation flagged") == "possible manipulation flagged"


# ── TAB-APPB-010: ended and sold auctions carry no live estimates ──────────────
def test_ended_auction_has_no_live_estimates(app):
    s = svc(app)
    now = int(time.time() * 1000)
    s.repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status,"
                        " time_left_s, seen_at, unit_price) VALUES (1,'f',?,1,9000001,5,5000,0,3600,?,1000)", (HORDE, now - 3 * 86_400_000))
    s.repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status,"
                        " time_left_s, seen_at, unit_price) VALUES (1,'f',?,2,9000005,2,900,1,3600,?,450)", (HORDE, now - 3_600_000))
    s.repo.commit()
    rows = {r["auction_id"]: r for r in s.my_auctions()["auctions"]}
    ended, sold = rows[1], rows[2]
    assert ended["status"] == "ended" and sold["status"] == "sold"
    for r in (ended, sold):
        assert r["cheapest"] is None and r["units_ahead"] is None and r["days_to_sell"] is None and not r["undercut"]
    assert ended["net"] is None and ended["expected_profit"] is None, "no 'Pays (est.)' for an ended auction"
    assert sold["net"] is not None, "a sale's money is actual"


# ── TAB-APPB-015 / TAB-PAR-007: what you hold is what you can sell at the house ─
def _alliance_alt_with_herbs(s):
    s.repo.conn.execute("INSERT INTO character (character_id, name, faction, realm, region) VALUES (9, 'Allyalt', 'alliance', '', 'us')")
    s.repo.conn.execute("INSERT INTO inventory_snapshot (character_id, location, item_id, quantity, observed_at) "
                        "VALUES (9, 'bags', 9000005, 500, ?)", (int(time.time() * 1000),))
    s.repo.commit()


def test_inventory_health_counts_only_characters_at_the_house(app):
    s = svc(app)
    _alliance_alt_with_herbs(s)
    from goldintel.inventory_health import inventory_health
    ids = {e["item_id"] for e in inventory_health(s, HORDE)["items"]}
    assert 9000005 not in ids and 9000001 in ids, ids
    assert 9000005 in {e["item_id"] for e in inventory_health(s, None)["items"]}, "no house: every character"


def test_intel_tab_held_counts_only_characters_at_the_house(app):
    s = svc(app)
    _alliance_alt_with_herbs(s)
    from goldintel.companion.ingame.intel import _held
    assert _held(s.repo, s.characters_at(HORDE)).get(9000005) is None
    assert _held(s.repo).get(9000005) == 500
    assert _held(s.repo, s.characters_at(HORDE)).get(9000001) == 40


# ── TAB-APPC-003: Send to game with no addon folder answers at once ────────────
def test_send_to_game_without_an_addon_folder_says_so_at_once(app, monkeypatch, tmp_path):
    class Worker:
        sv_path_fn = staticmethod(lambda: str(tmp_path / "nowhere" / "SavedVariables" / "GoldIntel.lua"))
        sent = 0

        def write_soon(self):
            Worker.sent += 1

        def trigger(self):
            pass
    monkeypatch.setattr(App, "datafile_worker", Worker())
    out = call(app, "POST", "/api/cart", {"items": [], "seen": [], "edited": [], "send": True, "market": HORDE})
    assert out["sending"] is False and out["addon_data"]["state"] == "no_addon"
    assert Worker.sent == 0, "nothing to wait for"


# ── TAB-APPC-015: recipe colours ───────────────────────────────────────────────
def test_recipe_bands_unknown_recipe_404_and_reset(app):
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/recipes/999999999/bands", {"orange": 1, "yellow": 2, "green": 3, "grey": 4})
    assert e.value.status == 404
    s = svc(app)
    s.repo.conn.execute("INSERT INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, yellow, green, grey, learn, orange)"
                        " VALUES (9100003, 'Sample Bandage', 'First Aid', 129, '[]', 30, 45, 60, 'trainer', 1)")
    s.repo.commit()
    assert call(app, "POST", "/api/recipes/9100003/bands", {"orange": 1, "yellow": 2, "green": 3, "grey": 4})["bands"] == [1, 2, 3, 4]
    out = call(app, "POST", "/api/recipes/9100003/bands", {"orange": "", "yellow": "", "green": "", "grey": ""})
    assert out["reset"] and out["bands"] == [1, 30, 45, 60]
    assert "9100003" not in (svc(app).repo.get_setting("recipe_band_overrides") or {})
    r = svc(app).repo.one("SELECT skill_yellow FROM recipe WHERE recipe_id=9100003")
    assert r["skill_yellow"] == 30


# ── TAB-APPC-018: Everloot failure message ─────────────────────────────────────
def test_everloot_failure_message_is_plain(app):
    from goldintel.sources import everloot_sync
    from goldintel.sources.http import HttpError

    class Down:
        def get_json(self, *a, **k):
            raise HttpError(503, "<urlopen error Tunnel connection failed: 403 Forbidden>")
    st = everloot_sync.run_feed(app.db_path, "world", http=Down())
    assert st["state"] == "waiting" and st["message"] == "Everloot unreachable right now; retrying next hour"
    assert "Tunnel" in st["error"]


# ── TAB-APPC-020: Blizzard-numbered houses are places to sell ──────────────────
def test_tracker_faction_from_the_market_table(app):
    from goldintel.flipping.tracker import _faction
    s = svc(app)
    s.repo.conn.execute("INSERT INTO market (market_id, region, ruleset, faction, house_type, provisional) "
                        "VALUES ('forever.us.house-114', 'us', 'pvp', 'alliance', 'faction', 0)")
    s.repo.commit()
    assert _faction("forever.us.house-114") is None
    assert _faction("forever.us.house-114", s.repo) == "alliance"
    assert _faction(NEUTRAL, s.repo) == "neutral"


# ── TAB-APPA-016: the shortage watch is warmed ─────────────────────────────────
def test_warmer_seeds_the_shortage_watch():
    import inspect

    from goldintel.workers.warmer import CacheWarmer
    assert "/api/signals/shortage" in inspect.getsource(CacheWarmer.seed)


# ── TAB-APPA-020 (6): the same "doesn't change page data" list on both sides ───
def test_no_invalidate_matches_the_dashboards_keeps_cache():
    import re
    src = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    m = re.search(r"const KEEPS_CACHE = /(.+)/;", src)
    rx = re.compile(m.group(1).replace("\\/", "/"))
    for p in ("/api/backups/create", "/api/backups/keep", "/api/app-update/channel"):
        assert rx.match(p) and p in App.NO_INVALIDATE, p


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_tab_d_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_tab_d.js")], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=180, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout
