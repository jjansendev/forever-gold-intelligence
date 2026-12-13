"""Every API route, table-driven, on the sample database (P6-02, GI-059, TST-002).

The route list comes from the server's own route table (App.routes): `test_every_route_has_a_case`
fails when a route is added without a case here. Each case runs through App.dispatch (the same path
the HTTP handler takes: cache, write invalidation, the transaction guard) and checks the status and a
little of the answer. Background workers the handlers poke (hub, datafile, everloot, backfill, guides,
update checker, autowatch, remote view, maintenance) are stand-ins that record what was asked; nothing
here reaches the network (conftest.py fails a test that tries).
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_perf_db import to_old_layout  # noqa: E402
from make_sample_db import build  # noqa: E402

from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402

HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("routes") / "sample.db"))


class FakeWorker:
    """Records the calls a handler makes on a background worker."""

    def __init__(self, result=None):
        self.calls, self.result = [], result

    def trigger(self):
        self.calls.append("trigger")

    def run_once(self, force=False, trigger=None):     # trigger: the update checker's (manual / automatic)
        self.calls.append(("run_once", force))
        return self.result if self.result is not None else {"state": "written"}

    def run_now(self):
        self.calls.append("run_now")
        return {"imported": 0}

    def retry(self):
        self.calls.append("retry")
        return None

    def check_soon(self):
        self.calls.append("check_soon")

    def busy(self):
        return False


class FakeRemote:
    def __init__(self):
        self.calls = []

    def status(self, repo):
        return {"enabled": False, "fake": True}

    def enable(self, repo, on):
        self.calls.append(("enable", on))
        return {"enabled": on}

    def new_pin(self, repo):
        self.calls.append("new_pin")
        return {"pin": "0000"}


@pytest.fixture(scope="module")
def env(sample, tmp_path_factory):
    """A copy of the sample DB, an App on it, and stand-in workers (module-wide: the POST cases build
    on each other, in table order)."""
    d = tmp_path_factory.mktemp("routes-app")
    db = str(d / "gi.db")
    shutil.copy(sample, db)
    mp = pytest.MonkeyPatch()
    workers = {k: FakeWorker() for k in ("hub_worker", "datafile_worker", "everloot_worker", "backfill_worker",
                                           "guide_worker", "update_checker", "autowatcher", "maintenance_worker",
                                           "shared_sales_worker", "external_sales_worker")}
    for k, w in workers.items():
        mp.setattr(App, k, w)
    remote = FakeRemote()
    mp.setattr(App, "remote", remote)
    mp.setattr(App, "db_path", None)
    mp.setenv("GOLDINTEL_ENV_FILE", str(d / "settings.env"))
    mp.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    mp.setenv("GOLDINTEL_BACKUP_DIR", str(d / "backups"))
    for k in ("BLIZZARD_CLIENT_ID", "BLIZZARD_CLIENT_SECRET", "DISCORD_WEBHOOK_URL", "GOLDINTEL_HUB"):
        mp.setenv(k, "")
        mp.delenv(k)
    # side effects that must never happen in a test: a restart (os.execv of pytest), a git update
    from goldintel import appupdate
    from goldintel.update import runner
    restarts, updates = [], []
    mp.setattr(appupdate, "restart_in_place", lambda *a, **k: restarts.append(a))
    mp.setattr(runner, "_git_update_thread", lambda *a, **k: updates.append(a))
    import goldintel.guides.service as gsvc
    mp.setattr(gsvc, "follow_channel", lambda repo, http, url, lock=None: {"source_key": "yt:fake", "url": url})
    app = App(db)
    app.local.keep_conn = True
    yield {"app": app, "db": db, "workers": workers, "remote": remote, "restarts": restarts,
           "updates": updates, "dir": d}
    app.release_thread()
    mp.undo()


def call(app, method, path, q=None, body=None):
    """-> (status, result) like the HTTP handler would answer."""
    raw = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else b"")
    try:
        return 200, app.dispatch(method, path, {k: str(v) for k, v in (q or {}).items()}, raw)
    except ApiError as e:
        return e.status, str(e)


def repo_of(env):
    return env["app"].services().repo


def _one(env, sql, args=()):
    return repo_of(env).one(sql, args)


class Dyn:
    """A path with an id known only when the case runs: `shape` (any id) for the route check."""

    def __init__(self, shape: str, fn):
        self.shape, self.fn = shape, fn


# ── the table: (method, path or callable(env) -> path, query, body, expected status, check) ──────────
# A check gets (result, env). Cases run in this order; POSTs build on earlier ones.
M = {"market": HORDE}
def _health_ok(r):
    """Each part asserted on its own, so a failure says which (the Windows build once failed here unreadably)."""
    assert r["journal_mode"] == "wal", r["journal_mode"]
    assert r["plans"]["checked"] >= 20, r["plans"]
    assert not r["plans"]["findings"], (r["sqlite"], r["plans"]["findings"])
    assert "db_slow_query" in r["strict_tables"], (r["sqlite"], r["strict_tables"])
    assert {a["id"] for a in r["advice"]} <= {"checkpoint", "compact", "analyze", "integrity", "plans"}, r["advice"]
    assert r["archive"]["files"] == 0, r["archive"]
    assert "tables" not in r
    return True


def _has_dbstat() -> bool:
    """dbstat is a compile-time option of SQLite: python.org's Windows build has none (found by the 0.18.0
    Windows build), so the size tables are empty there and the page says so."""
    import sqlite3
    c = sqlite3.connect(":memory:")
    try:
        c.execute("SELECT 1 FROM dbstat LIMIT 1").fetchall()
        return True
    except sqlite3.Error:
        return False
    finally:
        c.close()


def _health_full_ok(r):
    assert r["plans"]["all"], r["plans"]
    if _has_dbstat():
        assert any(t["name"] == "auction_observation" for t in r["tables"]) and r["indexes"], (r["tables"], r["indexes"])
    else:
        assert r["tables"] == [] and r["indexes"] == [], (r["tables"], r["indexes"])
    return True


CASES = [
    # read pages
    ("GET", "/api/status", {}, None, 200, lambda r, e: r["default_market"] == HORDE),
    ("GET", "/api/version", {}, None, 200, lambda r, e: "version" in r),
    ("GET", "/api/privacy", {}, None, 200, lambda r, e: "cloud_llm_allowed" in r and "stored_player_names" in r),
    ("POST", "/api/privacy/purge-names", {}, {}, 200, lambda r, e: r.get("stored_player_names") == 0 and "purged" in r),
    ("GET", "/api/markets", {}, None, 200, lambda r, e: {m["market_id"] for m in r} >= {HORDE, NEUTRAL}),
    ("GET", "/api/overview", M, None, 200, None),
    ("GET", "/api/items", {**M, "limit": 5}, None, 200, lambda r, e: 0 < len(r) <= 5),
    # paging (Market Scanner): offset skips rows in the same order; past the end is an empty page, not an error
    ("GET", "/api/items", {**M, "limit": 2, "offset": 1}, None, 200, lambda r, e: 0 < len(r) <= 2),
    ("GET", "/api/items", {**M, "limit": 5, "offset": 100000}, None, 200, lambda r, e: r == []),
    ("GET", "/api/items", {**M, "limit": 5, "offset": -3}, None, 200, lambda r, e: 0 < len(r) <= 5),
    ("GET", "/api/items/9000001", M, None, 200, lambda r, e: r["listings"]),
    ("GET", "/api/items/9000001/signals", M, None, 200, None),
    ("GET", "/api/items/9000001/hours", M, None, 200, None),
    ("GET", "/api/items/9000001/hourly", M, None, 200, lambda r, e: isinstance(r["points"], list) and r["window_days"] == 7 and "estimate" not in r["trust"]["flags"]),
    ("GET", "/api/items/9000001/hourly", {**M, "days": 31}, None, 200, lambda r, e: r["window_days"] == 31),
    ("GET", "/api/items/9000001/hourly", {**M, "days": 32}, None, 400, None),
    ("GET", "/api/item-tip/9000001", M, None, 200, lambda r, e: r["item_id"] == 9000001 and "resale" in r and "held" in r),
    ("GET", "/api/hours", M, None, 200, None),
    ("GET", "/api/signals/shortage", M, None, 200, None),
    ("GET", "/api/signals/flow", M, None, 200, None),
    ("GET", "/api/signals/flow", {**M, "flag": "nonsense"}, None, 400, None),
    ("GET", "/api/signals/dips", {**M, "declining": 1}, None, 200,
     lambda r, e: isinstance(r["items"], list) and isinstance(r.get("breaks", []), list)),
    ("GET", "/api/signals/demand-jumps", M, None, 200,
     lambda r, e: isinstance(r["items"], list) and r["estimate"] is True and "cancel" in r["caveat"]),
    ("GET", "/api/signals/gaps", M, None, 200,
     lambda r, e: isinstance(r["items"], list) and isinstance(r["unconfirmed"], list) and r["speculative"] is True),
    ("GET", "/api/signals/gaps", {**M, "min_profit": "lots"}, None, 400, None),
    ("GET", "/api/flips", {**M, "strategy": "balanced"}, None, 200, None),
    ("GET", "/api/opportunities", M, None, 200, lambda r, e: isinstance(r["rows"], list) and "counts" in r),
    ("GET", "/api/opportunities", {**M, "rank": "score", "risk": "cautious"}, None, 200, lambda r, e: isinstance(r["rows"], list)),
    ("GET", "/api/opportunities", {**M, "risk": "reckless"}, None, 400, None),
    ("GET", "/api/opportunities/best", M, None, 200, lambda r, e: isinstance(r["actions"], list) and "prefs" in r),
    ("GET", "/api/opportunities/best", {**M, "n": 99}, None, 400, None),
    ("GET", "/api/farming/realised", {**M, "session": 999999}, None, 404, None),
    ("GET", "/api/farming/realised", M, None, 400, None),
    ("GET", "/api/houses", None, None, 200, lambda r, e: r["rule_version"] >= 1 and isinstance(r["houses"], list)),
    ("POST", "/api/houses/confirm", None, {}, 400, None),
    ("POST", "/api/houses/confirm", None, {"house": "nonsense", "market": "x"}, 400, None),
    ("POST", "/api/houses/undo", None, {}, 400, None),
    ("POST", "/api/houses/undo", None, {"house": "us:house:999"}, 200, lambda r, e: r["applied"] is False),
    ("GET", "/api/pipeline/health", None, None, 200,
     lambda r, e: r["status"] in ("healthy", "unknown", "degraded", "failing", "off") and "reasons" in r and "unknown" in r),
    ("GET", "/api/track-record", {}, None, 200, lambda r, e: isinstance(r["strategies"], list)),
    ("GET", "/api/confidence-calibration", {**M, "days": 3}, None, 200,
     lambda r, e: r["horizon_days"] == 3 and set(r) >= {"replay", "realised", "calibration"}
     and [b["bucket"] for b in r["realised"]["buckets"]] == ["High", "Medium", "Low"]
     and r["calibration"]["enabled"] is False),
    ("GET", "/api/patterns", M, None, 200, lambda r, e: r["status"] in ("ok", "no_pattern", "not_enough_weeks")),
    ("GET", "/api/patterns", {**M, "block": 5}, None, 400, None),
    ("GET", "/api/items/9000001/weekly", M, None, 200, lambda r, e: "day_of_week" in r),
    ("GET", "/api/missed-deals", {**M, "days": 3}, None, 200, lambda r, e: "strategies" in r),
    ("GET", "/api/alts", None, None, 200, lambda r, e: "available" in r),
    ("GET", "/api/alts", {"kinds": "nonsense"}, None, 400, None),
    ("GET", "/api/session-plan", {**M, "minutes": 30}, None, 200, lambda r, e: "steps" in r),
    ("GET", "/api/session-plan", {**M, "minutes": 0}, None, 400, None),
    ("GET", "/api/session-plan", {**M, "minutes": 30, "objective": "bogus"}, None, 400, None),
    ("GET", "/api/session-plan", {**M, "minutes": 30, "min_conf": 5}, None, 400, None),
    ("GET", "/api/undercut/validation", {"market": "nope"}, None, 404, None),
    ("GET", "/api/data/health", None, None, 200, lambda r, e: "houses" in r and "pipeline" in r),
    ("GET", "/api/undercut/validation", M, None, 200, lambda r, e: r["model_switched_on"] is False),
    ("GET", "/api/craft-plan", {}, None, 200, None),
    ("GET", "/api/craft-tracker", {}, None, 200, None),
    ("GET", "/api/flip-tracker", {}, None, 200, None),
    ("GET", "/api/disenchant-tracker", {}, None, 200, lambda r, e: set(r["windows"]) == {"30", "60", "90"} and "summary" in r),
    ("GET", "/api/disenchant-tracker", {"days": "30", "basis": "market", "character": "Nobody"}, None, 200,
     lambda r, e: r["days"] == 30 and r["summary"]["count"] == 0 and r["filters"]["basis"] == "market"),
    ("GET", "/api/disenchant-tracker", {"days": "lots"}, None, 400, None),
    ("GET", "/api/item-names", {"q": "sample"}, None, 200, lambda r, e: len(r) >= 5),
    ("GET", "/api/sniper-settings", {}, None, 200, None),
    ("GET", "/api/posting-rules", {}, None, 200, None),
    ("GET", "/api/events", {}, None, 200, lambda r, e: isinstance(r, list)),
    ("GET", "/api/swing", M, None, 200, None),
    ("GET", "/api/cross-ah", {**M, "min_roi": 0.15}, None, 200, None),
    ("GET", "/api/disenchant", M, None, 200, lambda r, e: isinstance(r, (dict, list))),
    ("GET", "/api/disenchant", {**M, "min_roi": "lots"}, None, 400, None),
    ("GET", "/api/upgrades", M, None, 200, None),
    ("GET", "/api/my-auctions", {}, None, 200, None),
    ("GET", "/api/recipe-names", {}, None, 200,
     lambda r, e: {x["recipe_id"] for x in r} >= {9100002, 9100003} and all(set(x) == {"recipe_id", "name", "profession"} for x in r)),
    ("GET", "/api/crafting", M, None, 200, None),
    ("GET", "/api/crafting/cooldowns", M, None, 200,
     lambda r, e: isinstance(r["rows"], list) and r["estimate"] is True and "counts" in r),
    ("GET", "/api/crafting/catalog", {**M, "limit": 5, "offset": 0}, None, 200,
     lambda r, e: {"can_craft", "needs_recipe", "filtered"} <= set(r) and r["limit"] == 5
     and isinstance(r["can_craft"]["rows"], list)),
    ("GET", "/api/crafting/catalog", {**M, "limit": 0}, None, 400, None),
    ("GET", "/api/crafting/catalog", {**M, "offset": -1}, None, 400, None),
    ("GET", "/api/leveling", {**M, "profession": "Alchemy", "target": 150, "character": 1, "current": "60"}, None, 200, None),
    ("GET", "/api/leveling", {**M, "profession": "Alchemy", "target": "x"}, None, 400, None),
    ("GET", "/api/farming", M, None, 200, None),
    ("GET", "/api/farming/route", {**M, "map_id": 1, "refs": "npc:1,object:2,bogus"}, None, 200, None),
    ("GET", "/api/farming/route", M, None, 400, None),
    ("GET", "/api/farming/route/active", {}, None, 200, lambda r, e: "active" in r),
    ("GET", "/api/world", M, None, 200, None),
    ("GET", "/api/everloot", {}, None, 200, lambda r, e: r["enabled"] is True and r["has_key"] is False),
    ("GET", "/api/hub", {}, None, 200, lambda r, e: r["running"] is True and r["local_keys"] is False),
    ("GET", "/api/shared-sales", {}, None, 200, lambda r, e: r["share"] is False and r["use"] is True and r["url"] == r["default_url"]),
    ("GET", "/api/shared-sales/preview", {}, None, 200, lambda r, e: isinstance(r["rows"], list) and r["days"] == 14),
    ("GET", "/api/shared-sales/items", {**M, "days": "7"}, None, 200,
     lambda r, e: isinstance(r["rows"], list) and r["days"] == 7 and "note" in r),
    ("GET", "/api/shared-sales/items", {**M, "days": "x"}, None, 400, None),
    ("GET", "/api/external-sales/status", {}, None, 200,
     lambda r, e: r["sources"]["umbral"]["enabled"] is False and r["sources"]["tsm"]["state"] == "off"
     and r["stays_local"] is True and r["running"] is True),
    ("GET", "/api/external-sales/item/9000001", M, None, 200,
     lambda r, e: r["house"] is None and r["region"] is None and r["credits"] == [] and "own_estimate" in r),
    ("GET", "/api/external-sales/check", M, None, 200, lambda r, e: r["state"] == "off" and "meaning" in r),
    # the Umbral Market page: empty and labelled until Umbral is on; a filter that is not a number is refused
    ("GET", "/api/umbral/market", M, None, 200,
     lambda r, e: r["rows"] == [] and r["house_items"] == 0 and r["enabled"] is False and r["mode"] == "blizzard"
     and r["credits"][0]["text"] == "Data by Umbral Market"),
    ("GET", "/api/umbral/market", {**M, "chg_min": "abc"}, None, 400, None),
    ("GET", "/api/umbral/item", {"item": "2589"}, None, 200, lambda r, e: r["houses"] == [] and r["history"] == [] and bool(r["credits"])),
    ("GET", "/api/umbral/item", {"item": "abc"}, None, 400, None),
    # Forever AH: off by default, nothing stored; turning it on validates its body; fetching while off is refused
    # margin alerts: listed with their last check; added only with a valid kind, house, target and floor
    ("GET", "/api/crafting/trainer-payback", M, None, 200, lambda r, e: isinstance(r["rows"], list)),
    ("GET", "/api/embed/item", {**M, "item": "9000001"}, None, 200,
     lambda r, e: r["json"]["credits"][0]["text"].startswith("Source data: Blizzard") and "Observed" in r["text"]),
    ("GET", "/api/embed/item", {**M, "item": "x"}, None, 400, None),
    ("GET", "/api/embed/item", {**M, "item": "424242"}, None, 404, None),
    ("GET", "/api/margin-alerts", M, None, 200, lambda r, e: r["alerts"] == [] and r["default_max_age_s"] == 10800),
    ("POST", "/api/margin-alerts", M, {"kind": "cross", "market_id": "nope", "target": "2589", "floor": "2g"}, 400, None),
    ("POST", "/api/margin-alerts", M, {"kind": "cross", "market_id": HORDE, "target": "2589", "floor": "x"}, 400, None),
    ("POST", "/api/margin-alerts", M, {"kind": "cross", "market_id": HORDE, "target": "2589", "floor": "2g", "max_age_h": 2}, 200,
     lambda r, e: r["ok"] is True and r["alert_id"] > 0),
    ("POST", "/api/margin-alerts/delete", M, {"alert_id": "x"}, 400, None),
    ("POST", "/api/margin-alerts/delete", M, {"alert_id": 999}, 200, lambda r, e: r["ok"] is True),
    ("GET", "/api/foreverah/status", M, None, 200, lambda r, e: r["on"] is False and r["credit"]["url"] == "https://forever-ah.com"),
    ("POST", "/api/foreverah/settings", M, {"on": "yes"}, 400, None),
    ("POST", "/api/foreverah/settings", M, {"on": False}, 200, lambda r, e: r["on"] is False),
    ("GET", "/api/foreverah/item", {**M, "item": "2589"}, None, 200, lambda r, e: r["houses"] == [] and r["history"] == []),
    ("GET", "/api/foreverah/item", {**M, "item": "x"}, None, 400, None),
    ("POST", "/api/foreverah/item/fetch", M, {"item": 2589}, 409, None),
    ("GET", "/api/foreverah/movers", M, None, 200, lambda r, e: r["risers"] == [] and r["fallers"] == []),
    ("GET", "/api/foreverah/deals", {**M, "mode": "vendor"}, None, 200, lambda r, e: r["rows"] == [] and r["mode"] == "vendor"),
    ("GET", "/api/foreverah/deals", {**M, "mode": "x"}, None, 400, None),
    # the sales-rate fusion in shadow mode: never computed in the request (building, or the kept run); validated
    ("GET", "/api/demand/fused", M, None, 200, lambda r, e: r["status"] in ("building", "ready") and r["shadow"] is True
     and r["evidence_class"] == "estimate" and r["days"] == 14 and r["limit"] == 500),
    ("GET", "/api/demand/fused", {**M, "days": 7, "limit": 1}, None, 200, lambda r, e: r["days"] == 7 and r["limit"] == 1),
    ("GET", "/api/demand/fused", {**M, "days": 6}, None, 400, None),
    ("GET", "/api/demand/fused", {**M, "days": 31}, None, 400, None),
    ("GET", "/api/demand/fused", {**M, "limit": 0}, None, 400, None),
    ("GET", "/api/demand/fused", {**M, "limit": 5001}, None, 400, None),
    ("GET", "/api/demand/fused", {"market": "forever.us.pvp.nowhere"}, None, 404, None),
    ("GET", "/api/calibration", {}, None, 200, None),
    ("GET", "/api/item-sales", {**M, "item": "9000001"}, None, 200, None),
    ("GET", "/api/item-sales", {**M, "item": "x;drop"}, None, 400, None),
    ("GET", "/api/own-sync", {}, None, 200, None),
    ("GET", "/api/sales", {}, None, 200, None),
    ("GET", "/api/addon-data", {}, None, 200, lambda r, e: r == {"state": "not_written"} or "state" in r),
    ("GET", "/api/app-update", {}, None, 200, lambda r, e: "enabled" in r and "last_install" in r and "phase" in r["state"]),
    ("GET", "/api/backups", {}, None, 200, None),
    ("GET", "/api/perf", {}, None, 200, None),
    ("GET", "/api/profile", {"path": "/api/markets"}, None, 200, None),
    ("GET", "/api/profile", {"path": "/api/profile"}, None, 400, None),
    ("GET", "/api/profile", {"path": "/api/nope"}, None, 404, None),
    ("GET", "/api/shuffles", {**M, "depth": 2}, None, 200, None),
    ("GET", "/api/deals", {}, None, 200, lambda r, e: r["deals"] == [] and r["unseen"] == 0 and isinstance(r["event_flags"], dict)),
    ("GET", "/api/alert-settings", {}, None, 200, lambda r, e: r["discord_configured"] is False),
    ("GET", "/api/briefing", M, None, 200, None),
    ("GET", "/api/remote", {}, None, 200, lambda r, e: r.get("fake") is True),
    ("GET", "/api/inventory-health", M, None, 200, None),
    ("GET", "/api/my-items", {}, None, 200, None),
    ("GET", "/api/scorecard", M, None, 200, None),
    ("GET", "/api/scorecard/rules", {**M, "days": 99}, None, 200, None),
    ("GET", "/api/capital-rank", M, None, 200, None),
    ("GET", "/api/vendor-flips", M, None, 200, None),
    ("GET", "/api/shopping-list", {**M, "items": "9100002:3,bogus,9100003:0"}, None, 200, None),
    ("GET", "/api/shopping-list", {**M, "items": "x"}, None, 400, None),
    ("GET", "/api/cart", {}, None, 200, lambda r, e: "items" in r),
    ("GET", "/api/cart/allocation", {"mode": "prop", "house": "all", "capital": "50g"}, None, 200,
     lambda r, e: r["capital"] == 500000 and r["source"] == "override" and r["spent"] <= r["capital"] and "houses" in r),
    ("GET", "/api/guides", {"category": "", "q": "x" * 300}, None, 200, None),
    ("GET", "/api/guides/check", {"id": "no-such-guide"}, None, 404, None),
    ("GET", "/api/secrets", {}, None, 200, None),
    ("GET", "/api/ledger", {"days": 100000}, None, 200, None),
    ("GET", "/api/characters", {}, None, 200, lambda r, e: len(r) >= 1),
    ("GET", "/api/characters/worth", M, None, 200, None),
    ("GET", "/api/portfolio", {}, None, 200, None),
    ("GET", "/api/watchlist", {}, None, 200, None),
    ("GET", "/api/alerts", {}, None, 200, lambda r, e: len(r) == 1),
    ("GET", "/api/settings", {}, None, 200, None),
    ("GET", "/api/db-compact", {}, None, 200,
     lambda r, e: r["requested"] is False and r["size_mb"] >= 0 and r["disk_free_mb"] is not None and "old_index" in r),
    ("GET", "/api/db/health", {}, None, 200, lambda r, e: _health_ok(r)),
    ("GET", "/api/db/health", {"full": "1"}, None, 200, lambda r, e: _health_full_ok(r)),
    ("GET", "/api/advisor/status", {}, None, 200, None),
    ("GET", "/api/advisor/history", {"conversation_id": "x"}, None, 200, None),
    ("GET", "/api/meta", {}, None, 200, lambda r, e: "balanced" in r["strategies"]),
    ("GET", "/api/nope", {}, None, 404, None),

    # writes
    ("POST", "/api/craft-plan", {}, {"plan": []}, 200, None),
    ("POST", "/api/craft-plan/clear", {}, {}, 200, None),
    ("POST", "/api/sniper-settings", {}, {"pct": 30, "roi": 25, "min_profit": 15000, "resale": False}, 200, None),
    ("POST", "/api/posting-rules", {}, {"default": {"min": 80}, "items": {"9000001": {"hold": True}}}, 200, None),
    ("POST", "/api/events", {}, {"name": "Route test night", "date": "2027-01-05"}, 200, None),
    ("GET", Dyn("/api/events/1/plan", lambda e: f"/api/events/{_one(e, 'SELECT event_id FROM content_event WHERE name=?', ('Route test night',))['event_id']}/plan"),
     {**M, "rise": 30, "days": 3}, None, 200, lambda r, e: isinstance(r, dict) and "items" in r),
    ("GET", "/api/events/999999/plan", M, None, 404, None),
    ("GET", Dyn("/api/events/1/playbook", lambda e: f"/api/events/{_one(e, 'SELECT event_id FROM content_event WHERE key=?', ('forever-raids-2026-12-09',))['event_id']}/playbook"),
     M, None, 200, lambda r, e: r["playbooks"][0]["key"] == "raid_general" and r["items"] and r["label"] == "estimate, not a guarantee"),
    ("GET", "/api/events/999999/playbook", M, None, 404, None),
    ("GET", "/api/event-schedule", {}, None, 200, lambda r, e: r["schedule"][0]["status"] == "confirmed" and r["sources"]),
    ("POST", "/api/events", {}, {"name": "Route test raid", "date": "2027-04-06", "playbooks": ["raid_general", "nope"]}, 400, None),
    ("GET", "/api/events/1/plan", {**M, "rise": "lots"}, None, 400, None),
    ("POST", Dyn("/api/events/1/delete", lambda e: f"/api/events/{_one(e, 'SELECT event_id FROM content_event WHERE name=?', ('Route test night',))['event_id']}/delete"),
     {}, {}, 200, lambda r, e: _one(e, "SELECT 1 FROM content_event WHERE name='Route test night'") is None),
    ("POST", "/api/capital-plan", M, {"bankroll": "500g"}, 200, None),
    ("POST", "/api/capital-plan", M, {"bankroll": "lots"}, 400, None),
    ("POST", "/api/tracker/remove", {}, {"tracker": "flip", "item_id": 9000001, "quantity": 2, "reason": "used", "value": "3s"}, 200,
     lambda r, e: r["removal_id"] > 0),
    ("POST", Dyn("/api/tracker/remove/1/undo", lambda e: f"/api/tracker/remove/{_one(e, 'SELECT MAX(removal_id) r FROM tracker_removal')['r']}/undo"), {}, {}, 200,
     lambda r, e: _one(e, "SELECT COUNT(*) n FROM tracker_removal")["n"] == 0),
    ("POST", "/api/tracker/remove/999999/undo", {}, {}, 404, None),
    ("POST", "/api/upgrades/weights", {}, {"class": "WARRIOR", "spec": "Arms", "weights": {"str": 1.0}}, 200, None),
    ("POST", "/api/upgrades/weights", {}, {"class": "NOPE", "spec": "x", "weights": {}}, 400, None),
    ("POST", "/api/recipes/9100002/bands", {}, {"orange": 1, "yellow": 50, "green": 60, "grey": 70}, 200,
     lambda r, e: _one(e, "SELECT skill_yellow y FROM recipe WHERE recipe_id=9100002")["y"] == 50),
    ("POST", "/api/recipes/9100002/bands", {}, {"orange": 50, "yellow": 10, "green": 60, "grey": 70}, 400, None),
    ("POST", "/api/farming/route/active", {}, {"clear": True}, 200, None),
    ("POST", "/api/everloot/sync", {}, {}, 200, lambda r, e: e["workers"]["everloot_worker"].calls == ["trigger"]),
    ("POST", "/api/calibration/refresh", {}, b"", 200, None),
    ("POST", "/api/own-sync", {}, {"enabled": False, "run_now": True}, 200, lambda r, e: r["started"] is False),
    ("POST", "/api/autowatch/retry", {}, {}, 200,
     lambda r, e: r["imported"] is False and e["workers"]["autowatcher"].calls == ["retry"]),
    ("POST", "/api/addon-data", {}, {}, 200,
     lambda r, e: r == {"state": "written"} and ("run_once", True) in e["workers"]["datafile_worker"].calls),
    ("POST", "/api/shopping-list/save", {}, {"items": [{"rid": 9100002, "n": 99999}, {"rid": "x", "n": 1}], "craft": False}, 200,
     lambda r, e: r == {"saved": 1} and repo_of(e).get_setting("shopping.list") == [{"rid": 9100002, "n": 10000}]
     and repo_of(e).get_setting("shopping.craft") is False and "trigger" in e["workers"]["datafile_worker"].calls),
    ("GET", "/api/shopping-saved", {}, None, 200,
     lambda r, e: isinstance(r["items"], list) and isinstance(r["craft"], bool)),
    ("POST", "/api/app-update/check", {}, {}, None, None),       # 200, or 409 when updates are off here
    ("POST", "/api/app-update/seen", {}, {}, 200, None),
    ("POST", "/api/app-update/auto", {}, {"on": False}, None, None),
    ("POST", "/api/app-update/channel", {}, {"channel": "release"}, None, None),
    ("POST", "/api/app-update/install", {}, {}, 409, lambda r, e: e["updates"] == []),
    ("POST", "/api/backups/create", {}, {}, 200, None),
    ("POST", "/api/backups/keep", {}, {"keep": 3}, 200, None),
    ("POST", "/api/backups/restore", {}, {"name": "../../etc/passwd"}, 404, lambda r, e: e["restarts"] == []),
    ("POST", "/api/hub", {}, {"repo": "https://evil.example/x"}, 400, None),
    ("POST", "/api/shared-sales", {}, {"url": "http://plain.example"}, 400, None),
    ("POST", "/api/shared-sales", {}, {"url": "https://collector.example.workers.dev", "share": True}, 200,
     lambda r, e: r["share"] is True and r["url"] == "https://collector.example.workers.dev"
     and e["workers"]["shared_sales_worker"].calls == ["trigger"]),
    ("POST", "/api/shared-sales", {}, {"share": False, "url": ""}, 200, lambda r, e: r["share"] is False and r["url"] == ""),
    ("POST", "/api/hub", {}, {"all_houses": True, "sync_now": True}, 200,
     lambda r, e: r["all_houses"] is True and r["result"] == {"imported": 0}
     and e["workers"]["hub_worker"].calls == ["run_now"]),
    ("POST", "/api/deals/seen", {}, {}, 200, None),
    ("POST", "/api/alert-settings", {}, {"enabled": True, "mac": False, "discord": True, "min_profit": "2g"}, 200,
     lambda r, e: r["enabled"] is True and r["min_profit"] == 20000),
    ("POST", "/api/deals/test", {}, {}, 200,
     lambda r, e: r["sent"] == [] and _one(e, "SELECT title FROM deal_alert WHERE alert_key='test'")["title"] == "Test alert"),
    ("GET", "/api/deals", {}, None, 200, lambda r, e: r["unseen"] == 1 and r["deals"][0]["alert_key"] == "test"),
    ("POST", "/api/deals/seen", {}, {}, 200, None),
    ("GET", "/api/deals", {}, None, 200, lambda r, e: r["unseen"] == 0 and r["deals"][0]["seen_at"]),
    ("POST", "/api/remote", {}, {"new_pin": True}, 200, lambda r, e: r == {"pin": "0000"}),
    ("POST", "/api/remote", {}, {"enabled": True}, 200, lambda r, e: e["remote"].calls == ["new_pin", ("enable", True)]),
    ("POST", "/api/capital-rank/crafts", {}, {"crafts": [
        {"recipe_id": 9100002, "name": "Sample Healing Potion", "crafts": 5, "cost": 3000, "profit": 2500,
         "output_item": 9000006, "days_to_sell": 2}, {"recipe_id": 9100003, "crafts": 0, "cost": 1, "profit": 1}],
        "bankroll": "100g"}, 200, None),
    ("POST", "/api/capital-rank/crafts", {}, {"crafts": [{"recipe_id": "x"}]}, 400, None),
    ("POST", "/api/cart", {}, {"items": []}, 200, None),
    ("POST", "/api/cart/recheck", {"market": HORDE, "threshold": 0.5}, {}, 200, None),
    ("POST", "/api/guides/state", {}, {"guide_id": "yt:BEZJxNYR-SU", "state": "saved", "user_gph": "45g"}, 200, None),
    ("POST", "/api/guides/state", {}, {"guide_id": "nope", "state": "saved"}, 400, None),
    ("POST", "/api/guides/link", {}, {"url": "not a url"}, 400, None),
    ("POST", "/api/guides/follow", {}, {"url": "https://www.youtube.com/@somechannel"}, 200,
     lambda r, e: r["source_key"] == "yt:fake"),
    ("POST", "/api/guides/follow", {}, {"source_key": "yt:fake", "follow": True}, 200, None),
    ("POST", "/api/guides/refresh", {}, {}, 200, lambda r, e: e["workers"]["guide_worker"].calls.count("trigger") == 3),
    ("POST", "/api/secrets", {}, {"name": "PATH", "value": "/tmp"}, 400, None),
    ("POST", "/api/ledger/manual", {}, {"character_id": 1, "amount": "-1g 50s", "category": "repair"}, 200,
     lambda r, e: _one(e, "SELECT amount FROM gold_transaction WHERE source='manual' ORDER BY tx_id DESC LIMIT 1")["amount"] == -15000),
    ("POST", "/api/ledger/manual", {}, {"character_id": 1, "amount": 2500, "category": "loot", "ref": "manual:route-test"}, 200,
     lambda r, e: _one(e, "SELECT amount FROM gold_transaction WHERE source_ref='manual:route-test'")["amount"] == 2500),
    ("POST", "/api/ledger/manual", {}, {"character_id": 1}, 400, None),
    ("POST", Dyn("/api/ledger/manual/1/delete", lambda e: f"/api/ledger/manual/{_one(e, 'SELECT MAX(tx_id) t FROM gold_transaction WHERE source=' + chr(39) + 'manual' + chr(39))['t']}/delete"),
     {}, {}, 200, lambda r, e: r == {"ok": True}),
    ("POST", "/api/portfolio", {}, {"market_id": HORDE, "item_key": "9000001", "quantity": 10, "unit_cost": "1g"}, 200, None),
    ("POST", Dyn("/api/portfolio/1/close", lambda e: f"/api/portfolio/{_one(e, 'SELECT MAX(position_id) p FROM portfolio_position')['p']}/close"), {},
     {"unit_sale": "2g"}, 200, None),
    ("POST", Dyn("/api/portfolio/1/delete", lambda e: f"/api/portfolio/{_one(e, 'SELECT MAX(position_id) p FROM portfolio_position')['p']}/delete"), {}, {}, 200, None),
    ("POST", "/api/watchlist", {}, {"market_id": HORDE, "item_key": "9000001"}, 200, None),
    ("POST", "/api/watchlist", {}, {"market_id": "nowhere", "item_key": "9000001"}, 400, None),
    ("POST", "/api/watchlist/delete", {}, {"market_id": HORDE, "item_key": "9000001"}, 200,
     lambda r, e: _one(e, "SELECT 1 FROM watchlist WHERE item_key='9000001'") is None),
    ("POST", "/api/alerts", {}, {"market_id": HORDE, "item_key": "9000002", "direction": "pct_under_median", "threshold": "20%"}, 200,
     None),
    ("POST", "/api/alerts", {}, {"market_id": HORDE, "item_key": "1", "direction": "sideways", "threshold": "1g"}, 400, None),
    ("POST", Dyn("/api/alerts/1/delete", lambda e: f"/api/alerts/{_one(e, 'SELECT MAX(alert_id) a FROM price_alert')['a']}/delete"), {}, {}, 200,
     lambda r, e: _one(e, "SELECT COUNT(*) n FROM price_alert")["n"] == 1),
    ("POST", "/api/db-compact", {}, {}, 200,
     lambda r, e: r["requested"] is True and "trigger" in e["workers"]["maintenance_worker"].calls),
    ("POST", "/api/db/health", {}, {"do": "checkpoint"}, 200,
     lambda r, e: r["do"] == "checkpoint" and r["result"]["mode"] == "TRUNCATE" and "advice" in r["health"]),
    ("POST", "/api/db/health", {}, {"do": "analyze"}, 200,
     lambda r, e: r["health"]["analyzed_at"] and not any(a["id"] == "analyze" for a in r["health"]["advice"])),
    ("POST", "/api/db/health", {}, {"do": "integrity"}, 200, lambda r, e: _integrity_done(r, e)),
    ("POST", "/api/db/health", {}, {"do": "vacuum"}, 400, None),
    ("POST", "/api/db/health", {}, {}, 400, None),
    ("POST", "/api/settings", {}, {"api_key": "x"}, 400, None),
    ("POST", "/api/settings", {}, {"ruleset": "pvp"}, 200, None),
    ("POST", "/api/settings", {}, {"tsm.realm_slug": "Bad Slug!"}, 400, None),
    ("POST", "/api/settings", {}, {"external_sales.umbral": "yes"}, 400, None),
    ("POST", "/api/settings", {}, {"external_sales.tsm": True, "tsm.realm_slug": "", "demand.external": None}, 200,
     lambda r, e: r["external_sales.tsm"] is True and r["tsm.realm_slug"] == ""
     and e["workers"]["external_sales_worker"].calls == ["trigger"]),
    ("POST", "/api/settings", {}, {"external_sales.tsm": False}, 200, lambda r, e: r["external_sales.tsm"] is False),
    ("POST", "/api/settings", {}, {"demand.fusion_shadow": "on"}, 400, None),
    ("POST", "/api/settings", {}, {"demand.fusion_shadow": True}, 200, lambda r, e: r["demand.fusion_shadow"] is True),
    ("POST", "/api/settings", {}, {"demand.fusion_shadow": None}, 200, lambda r, e: r["demand.fusion_shadow"] is None),
    ("POST", "/api/import/observations", {"format": "json", "market": HORDE},
     {"observed_at": 1_795_000_000_000, "observations": [{"item_id": 9000001, "quantity": 1, "unit_buyout": 900}]}, 200,
     lambda r, e: r["accepted"] == 1),
    ("POST", "/api/import/observations", {"format": "xml", "market": HORDE}, b"", 400, None),
    ("POST", "/api/import/savedvariables", {}, b'GoldIntelDB = os.exit(1)', 400, None),
    ("POST", "/api/advisor/chat", {}, b"not json", 400, None),
    ("POST", "/api/advisor/chat", {}, {"message": "hi", "profile": "nope"}, 400, None),
    ("GET", "/api/advisor/stream", {"job": "nope"}, None, 404, None),
    ("GET", "/api/advisor/preferences", {}, None, 200, lambda r, e: r["preferences"]["focus"] == "any"),
    ("POST", "/api/advisor/preferences", {}, {"risk": "low", "capital_limit": "50g", "solo": True, "focus": "crafting"},
     200, lambda r, e: r["preferences"] == {"risk": "low", "capital_limit": 500_000, "solo": True, "focus": "crafting"}),
    ("POST", "/api/advisor/preferences", {}, {"risk": "reckless"}, 400, None),
    ("POST", "/api/advisor/preferences", {}, {"mood": "happy"}, 400, None),
    ("GET", "/api/advisor/metrics", {"last": "50"}, None, 200, lambda r, e: "answers" in r and "question" not in json.dumps(r)),
    ("POST", "/api/backfill/ahfyi", {}, {}, 200, lambda r, e: e["workers"]["backfill_worker"].calls == ["trigger"]),
    ("POST", "/api/nope", {}, {}, 404, None),
]


def _integrity_done(r, env) -> bool:
    """POST /api/db/health {"do": "integrity"} started the check in the background: wait for its result."""
    import time
    from goldintel.db import health
    assert r["result"]["started"] is True
    for _ in range(200):
        if not health.INTEGRITY_RUNNING:
            break
        time.sleep(0.05)
    got = SQLiteRepository(env["db"])
    try:
        res = got.get_setting("db.integrity")
    finally:
        got.close()
    return bool(res) and res["ok"] is True and res["problems"] == [] and res["seconds"] >= 0


def _path(case, env):
    p = case[1]
    return p.fn(env) if isinstance(p, Dyn) else p


def _shape(case) -> str:
    return case[1].shape if isinstance(case[1], Dyn) else case[1]


def _ids():
    return [f"{i:03d}-{c[0]}-{_shape(c)}-{c[4]}" for i, c in enumerate(CASES)]


@pytest.mark.parametrize("i", range(len(CASES)), ids=_ids())
def test_route(env, i):
    method, _, q, body, want, check = CASES[i]
    path = _path(CASES[i], env)
    status, result = call(env["app"], method, path, q, body)
    if want is None:
        assert status in (200, 409), (status, result)
    else:
        assert status == want, (path, status, result)
    if status == 200:
        json.dumps(result, default=str)                  # the handler can serialise every answer
        if check is not None:
            assert check(result, env), (path, result)


def test_every_route_has_a_case(sample):
    """The route table is the list: a new route needs a case above (and one that succeeds)."""
    routes = [(m, pat) for m, pat, _ in App(sample).routes]
    assert len(routes) >= 120
    covered, ok = set(), set()
    for c in CASES:
        for m, pat in routes:                          # dispatch takes the first match
            if m == c[0] and pat.match(_shape(c)):
                covered.add((m, pat.pattern))
                if c[4] in (200, None):
                    ok.add((m, pat.pattern))
                break
    missing = [f"{m} {p.pattern}" for m, p in routes if (m, p.pattern) not in covered]
    assert not missing, "routes without a case in test_routes_all.CASES: " + ", ".join(missing)
    no_success = [f"{m} {p.pattern}" for m, p in routes if (m, p.pattern) not in ok]
    # routes whose only cases are error paths on purpose (their success needs a real install / restart)
    allowed = {"POST ^/api/app-update/install$", "POST ^/api/backups/restore$", "GET ^/api/guides/check$",
               "POST ^/api/guides/link$", "POST ^/api/secrets$", "POST ^/api/import/savedvariables$",
               "POST ^/api/advisor/chat$",
               "GET ^/api/advisor/stream$",       # needs a job a POST started: test_api_advisor covers it
               # success needs a recorded farming session / a real house with evidence: covered by
               # test_gph_attribution*.py and test_house_merge.py at the service level
               "GET ^/api/farming/realised$", "POST ^/api/houses/confirm$",
               # success needs Forever AH turned on and its network answer: test_forever_ah.py covers the fetch
               "POST ^/api/foreverah/item/fetch$"}
    assert not [r for r in no_success if r not in allowed], no_success


def test_handler_errors_roll_back_and_leave_no_write_open(env):
    """A handler that fails half way must not leave its write in the database or the lock held."""
    app = env["app"]
    before = _one(env, "SELECT COUNT(*) n FROM price_alert")["n"]
    status, _ = call(app, "POST", "/api/alerts", {}, {"market_id": HORDE, "item_key": "9", "direction": "below",
                                                       "threshold": "0"})
    assert status == 400
    assert _one(env, "SELECT COUNT(*) n FROM price_alert")["n"] == before
    assert not repo_of(env).conn.in_transaction
    other = SQLiteRepository(env["db"])                 # another connection can write at once
    try:
        other.conn.execute("PRAGMA busy_timeout = 100")
        other.set_setting("routes.probe", 1)
        other.commit()
    finally:
        other.close()


def test_pages_work_on_an_old_layout_database(sample, tmp_path, monkeypatch):
    """Every read page on a database whose observation table predates the narrow dedup index (GI-019,
    TST-005): the layout the user's real database had when DB-001/DB-002 went undetected."""
    db = str(tmp_path / "old.db")
    shutil.copy(sample, db)
    rows = to_old_layout(db)
    assert rows > 1000
    for k, w in {"hub_worker": FakeWorker(), "datafile_worker": FakeWorker(), "everloot_worker": FakeWorker(),
                 "update_checker": FakeWorker(), "remote": FakeRemote()}.items():
        monkeypatch.setattr(App, k, w)
    from goldintel.db import repository as R
    monkeypatch.setattr(R, "INLINE_REBUILD_ROWS", 0)       # as for a big database: no rebuild at start
    app = App(db)
    repo = app.services().repo
    assert repo.observation_index_is_old()
    failed = {}
    for c in CASES:
        method, path, q, body, want, check = c
        if method != "GET" or want != 200 or not isinstance(path, str):
            continue
        status, result = call(app, method, path, q, body)
        if status != 200:
            failed[path] = (status, result)
    assert not failed, failed
    assert repo.one("SELECT COUNT(*) n FROM auction_observation")["n"] == rows       # nothing lost
    app.release_thread()


WEB = Path(__file__).resolve().parents[2] / "web"
HANDLER_ROUTES = {"/api/csrf"}          # answered by the HTTP handler itself (server.make_handler), not App.routes


def test_every_api_path_the_dashboard_calls_exists(sample):
    """web/app.js <-> the route table: a renamed or removed route is caught here, not by a user."""
    js = (WEB / "app.js").read_text(encoding="utf-8")
    found = set(re.findall(r"""["'`](/api/[^"'`?\s]*)""", js))
    assert len(found) > 80
    pats = [pat for _, pat, _ in App(sample).routes]
    missing = []
    for p in sorted(found):
        path = re.sub(r"\$\{[^}]*\}", "1", p)
        if path in HANDLER_ROUTES:
            continue
        if path.endswith("/"):                          # a prefix the page completes ('/api/items/' + key)
            ok = any(pat.pattern.startswith("^" + path) for pat in pats)
        else:
            ok = any(pat.match(path) for pat in pats)
        if not ok:
            missing.append(p)
    assert not missing, f"app.js calls API paths the server doesn't route: {missing}"


def test_ui_smoke_visits_every_dashboard_section():
    """tools/ui_smoke.js (Playwright, TST-007) visits every section of the dashboard. The sidebar is built by
    web/app.js from NAV (19 entries; each entry's tabs are routes), so the sections are the routes app.js
    registers, plus the old addresses that now open the Trading Desk."""
    js = (WEB / "app.js").read_text(encoding="utf-8")
    registered = set(re.findall(r'^route\("([a-z]+)"', js, re.M)) - {"item"}       # an item's page needs a key (ITEM)
    nav_block = re.search(r"const NAV = \[(.*?)\n\];", js, re.S).group(1)
    nav = set(re.findall(r'\["([a-z]+)"', nav_block)) - {"item"}                   # every tab's route (item: `also`)
    aliases = set(re.findall(r"(\w+): \"desk\"", re.search(r"const ROUTE_ALIAS = \{(.*?)\};", js).group(1)))
    assert len(re.findall(r"\{ label: ", nav_block)) == 19, "the sidebar has 19 entries"
    assert nav == registered, f"routes without a sidebar entry or tab: {sorted(registered ^ nav)}"
    assert aliases == {"overview", "opportunities"}
    # index.html carries no page list of its own any more: only the brand, the bell and the gear link somewhere
    html_links = set(re.findall(r'href="#/([a-z]+)"', (WEB / "index.html").read_text(encoding="utf-8")))
    assert html_links <= nav, f"index.html links to unknown sections: {sorted(html_links - nav)}"
    smoke = (Path(__file__).resolve().parents[2] / "tools" / "ui_smoke.js").read_text(encoding="utf-8")
    block = re.search(r"const ROUTES = \[(.*?)\];", smoke, re.S).group(1)
    routes = set(re.findall(r"'([a-z]+)'", block))
    sections = nav | aliases
    assert len(sections) >= 30 and not sections - routes, f"sections ui_smoke.js doesn't visit: {sorted(sections - routes)}"
