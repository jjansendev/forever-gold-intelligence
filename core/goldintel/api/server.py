"""Local HTTP API + static dashboard, standard library only.

Security
- Binds to 127.0.0.1 by default. Binding elsewhere REQUIRES GOLDINTEL_API_TOKEN; requests must
  then send 'Authorization: Bearer <token>'.
- Locally, /api/* needs the per-install secret (local-auth.key beside the database) as a Bearer header,
  or the session cookie a one-time sign-in link sets (api/localauth.py, GB-042). /healthz and the
  static files stay open.
- Request bodies are size-capped; JSON is validated; SQL is parameterised in the services.
- Static files are served only from the web directory (no path traversal).
- Errors are logged without request bodies or headers (no credential leakage).
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import logging
import math
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .. import supervisor
from ..advisor.advisor import PROFILES, Advisor
from ..advisor.providers import provider_from_settings, provider_status
from ..companion.importer import import_export
from ..db import health as _dbhealth
from ..db.repository import SQLiteRepository, now_ms
from ..flipping.engine import STRATEGIES, CapitalRules
from ..ingest.service import IngestService
from ..ledger import ledger
from ..money import parse_money
from . import httpguard
from .inputs import ApiError, as_bool, as_float, as_int, as_money, as_str, bad, choice, SQLITE_MAX  # noqa: F401 - ApiError re-exported
from ..services import Services
from ..userwrite import WriteBusy, set_settings as set_settings_atomic, user_write
from ..version import addon_version, app_version, server_header
from ..writer import WRITER, UserLock
from .. import workers as _workers
from ..workers import sync as _sync
from ..update import runner as _runner

log = logging.getLogger("goldintel.api")
_ID_IN_PATH = re.compile(r"/\d+(?=/|$)")


_VERSION_STATE_KEYS = ("phase", "kind", "trigger", "mode", "started_at", "updated_at", "phase_started_at", "server_now",
                       "step", "percent", "bytes", "total", "version", "to", "behind", "error", "failed_phase",
                       "stalled_phase", "stalled_for_s", "seen", "active")


def _update_state() -> dict:
    """What the updater does now (update/progress.py), trimmed for the 5-second /api/version poll."""
    from ..update.progress import STATE
    snap = STATE.snapshot()
    return {k: snap[k] for k in _VERSION_STATE_KEYS if k in snap}
MAX_BODY = 128 * 1024 * 1024
HANDLER_TIMEOUT_S = 30
MAX_CONNECTIONS = 64
WEB_DIR = Path(os.environ.get("GOLDINTEL_WEB_DIR") or Path(__file__).resolve().parents[3] / "web")

# Static files of the dashboard (web/): read once per change of the file, with a validator and a gzip copy for
# text (the remote view over Wi-Fi, and every reload). Keyed by path, refreshed when size or mtime change.
_STATIC: dict[str, tuple[int, int, bytes, str, bytes | None]] = {}
_GZIP_TYPES = (".js", ".css", ".html", ".json", ".svg", ".txt")


def _static_file(target: Path) -> tuple[bytes, str, bytes | None]:
    st = target.stat()
    hit = _STATIC.get(str(target))
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3], hit[4]
    body = target.read_bytes()
    etag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
    gz = gzip.compress(body, 6, mtime=0) if target.suffix.lower() in _GZIP_TYPES and len(body) > 1024 else None
    if gz is not None and len(gz) >= len(body):
        gz = None
    _STATIC[str(target)] = (st.st_mtime_ns, st.st_size, body, etag, gz)
    return body, etag, gz


def _int(q: dict, k: str, default=None):
    """A query integer: ASCII digits within SQLite's range, else 400 naming `k` (GB-114)."""
    return as_int(q.get(k), k, default=default)


def _id_set(v) -> set[int]:
    """Comma-separated ids; anything else in the list is ignored (int('²') raised, GB-114)."""
    return {int(x) for x in (v or "").split(",") if x.strip().isascii() and x.strip().isdigit() and len(x.strip()) <= 12}


def _money_or_none(v):
    try:
        return parse_money(v) if v else None
    except ValueError:
        raise ApiError(400, "bankroll: enter an amount like 250g") from None


def _float(q: dict, k: str, default=None):
    v = q.get(k)
    if v in (None, ""):
        return default
    f = as_float(v, k)
    if not 0 <= f <= 10:
        raise ApiError(400, f"{k} out of range", k)
    return f


def _item_key(q: dict, field: str = "item") -> str:
    k = str(q.get("item") or "")
    m = re.match(r"^([0-9]{1,19})(?:\|[\w:.;=,-]+)?$", k, re.ASCII)
    if not m or int(m.group(1)) > SQLITE_MAX:
        raise ApiError(400, f"{field} must be an item id", field)
    return k



def _stand_ins():
    from ..services.prebuilt import stand_ins
    return stand_ins()


def _shown(fn):
    """Run a display-only page build that may use stale stand-ins of kept calls (services/prebuilt.stand_ins)."""
    from ..services.prebuilt import stand_ins
    with stand_ins():
        return fn()

class App:
    """Routes -> handlers. One SQLite connection per request thread."""

    def __init__(self, db_path: str, clock=now_ms) -> None:
        self.db_path, self.clock = db_path, clock
        self.local = threading.local()
        # POST handlers hold this: it also takes a USER turn in the writer queue (writer.py), so your
        # saves go ahead of background writers, which hand their turn over between slices (GI-017)
        self.write_lock = UserLock("api")
        self._cache: "collections.OrderedDict" = collections.OrderedDict()   # LRU, bounded by bytes (GI-051)
        self._cache_sizes: dict = {}
        self._recent: "collections.OrderedDict" = collections.OrderedDict()
        self._recent_at: dict = {}                       # key -> when the dashboard last asked (GB-049)
        self._inflight: dict = {}
        self._refreshing: set = set()
        self._lock = threading.RLock()                 # re-entrant: _store calls _touch under it (GB-110)
        self.warmer = None
        self.routes: list[tuple[str, re.Pattern, callable]] = []
        r = self.route
        r("GET", r"/api/status", self.status)
        r("GET", r"/api/version", self.version)
        r("GET", r"/api/markets", lambda s, q, b: s.markets())
        r("GET", r"/api/overview", lambda s, q, b: self.overview_budgeted(s, self.market(s, q)))
        r("GET", r"/api/items", lambda s, q, b: s.search_items(self.market(s, q, True), q.get("q", ""), self._limit(q),
                                                             max(0, _int(q, "offset", 0) or 0)))
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)", self.item_detail)
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/signals", self.item_signals)
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/hours", self.item_hours)
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/hourly", self.item_hourly)
        r("GET", r"/api/item-tip/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)", self.item_tip)
        r("GET", r"/api/hours", self.house_hours)
        r("GET", r"/api/signals/shortage", lambda s, q, b: s.signals_shortage(self.market(s, q, True)))
        r("GET", r"/api/signals/flow", self.signals_flow)
        r("GET", r"/api/signals/dips", lambda s, q, b: s.signals_dips(self.market(s, q, True), q.get("declining") == "1"))
        r("GET", r"/api/signals/demand-jumps", lambda s, q, b: s.signals_demand_jumps(self.market(s, q, True)))
        r("GET", r"/api/signals/gaps", lambda s, q, b: s.signals_gaps(self.market(s, q, True),
                                                                     max(0, _int(q, "min_profit", 0) or 0)))
        r("GET", r"/api/flips", self.flips)
        r("GET", r"/api/opportunities", self.opportunities)
        r("GET", r"/api/opportunities/best", self.opportunities_best)
        r("GET", r"/api/pipeline/health", self.pipeline_health)
        r("GET", r"/api/data/health", self.data_health)
        r("GET", r"/api/undercut/validation", self.undercut_validation)
        r("GET", r"/api/farming/realised", self.farming_realised)
        r("GET", r"/api/houses", self.houses_list)
        r("POST", r"/api/houses/confirm", self.houses_confirm)
        r("POST", r"/api/houses/undo", self.houses_undo)
        r("GET", r"/api/track-record", self.track_record)
        r("GET", r"/api/confidence-calibration", lambda s, q, b: __import__("goldintel.services.calibration", fromlist=["summary"]).summary(
            s, self.market(s, q, True), s.clock(), max(1, min(30, _int(q, "days", 7) or 7))))
        r("GET", r"/api/patterns", self.weekly_patterns)
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/weekly", self.item_weekly)
        r("GET", r"/api/missed-deals", self.missed_deals)
        r("GET", r"/api/alts", self.alt_opportunities)
        r("GET", r"/api/session-plan", self.session_plan)
        r("GET", r"/api/craft-plan", self.craft_plan)
        r("POST", r"/api/craft-plan", self.craft_plan_save)
        r("POST", r"/api/craft-plan/clear", self.craft_plan_clear)
        r("GET", r"/api/craft-tracker", lambda s, q, b: __import__("goldintel.crafting.tracker", fromlist=["track"]).track(s, _int(q, "days", 60)))
        r("GET", r"/api/flip-tracker", lambda s, q, b: __import__("goldintel.flipping.tracker", fromlist=["track"]).track(s, _int(q, "days", 60)))
        r("GET", r"/api/disenchant-tracker", lambda s, q, b: __import__("goldintel.disenchanting.tracker", fromlist=["track"]).track(
            s, _int(q, "days", 60), character=(str(q.get("character") or "")[:64] or None), basis=(q.get("basis") or None)))
        r("GET", r"/api/item-names", lambda s, q, b: s.item_names(q.get("q", ""), q.get("market") or None))
        r("GET", r"/api/sniper-settings", lambda s, q, b: __import__("goldintel.posting", fromlist=["x"]).sniper_load(s.repo))
        r("POST", r"/api/sniper-settings", self.set_sniper)
        r("GET", r"/api/posting-rules", self.get_post_rules)
        r("POST", r"/api/posting-rules", self.set_post_rules)
        r("GET", r"/api/events", lambda s, q, b: s.content_events())
        r("POST", r"/api/events", self.add_event)
        r("POST", r"/api/events/(?P<eid>\d+)/delete", self.del_event)
        r("GET", r"/api/events/(?P<eid>\d+)/plan", self.event_plan)
        r("GET", r"/api/events/(?P<eid>\d+)/playbook", self.event_playbook)
        r("GET", r"/api/event-schedule", self.event_schedule)
        r("GET", r"/api/swing", lambda s, q, b: s.swing(self.market(s, q, True), _int(q, "horizon", 3)))
        r("GET", r"/api/cross-ah", lambda s, q, b: s.cross_ah(self.market(s, q, True), _float(q, "min_roi"),
                                                            capital=_int(q, "capital"), max_share=_float(q, "max_share"),
                                                            plan_filter={"dir": q.get("dir"), "min_profit": _int(q, "min_profit"),
                                                                         "demand": q.get("demand"), "quest": q.get("quest"),
                                                                         "from_cart": q.get("plan_from") == "cart"}))
        r("POST", r"/api/capital-plan", self.capital_plan)
        r("POST", r"/api/tracker/remove", self.tracker_remove)
        r("POST", r"/api/tracker/remove/(?P<rid>\d+)/undo", self.tracker_undo)
        r("GET", r"/api/disenchant", self.disenchant)
        r("GET", r"/api/upgrades", self.upgrades)
        r("POST", r"/api/upgrades/weights", self.upgrade_weights)
        r("GET", r"/api/my-auctions", lambda s, q, b: s.my_auctions())
        r("GET", r"/api/recipe-names", self.recipe_names)
        r("GET", r"/api/crafting/trainer-payback", self.trainer_payback)
        r("GET", r"/api/crafting", self.crafting)
        r("GET", r"/api/crafting/cooldowns", lambda s, q, b: s.cooldown_crafts(self.market(s, q, True)))
        r("GET", r"/api/crafting/catalog", self.crafting_catalog)
        r("GET", r"/api/leveling", self.leveling)
        r("POST", r"/api/recipes/(?P<rid>\d+)/bands", self.set_bands)
        r("GET", r"/api/farming", lambda s, q, b: s.farming(self.market(s, q, True)))
        r("GET", r"/api/farming/route", self.route_plan)
        r("GET", r"/api/farming/route/active", lambda s, q, b: {"active": s.active_route()})
        r("POST", r"/api/farming/route/active", self.route_active)
        r("GET", r"/api/world", self.world)
        r("GET", r"/api/everloot", lambda s, q, b: {"sync": s.repo.get_setting("everloot_sync"),
                                                    "drops": s.repo.get_setting("everloot_drops"),
                                                    "enabled": App.everloot_worker is not None,
                                                    "has_key": bool(os.environ.get("EVERLOOT_API_KEY")),
                                                    "attribution": s.repo.get_setting("attribution.everloot")})
        r("POST", r"/api/everloot/sync", self.trigger_everloot)
        r("GET", r"/api/hub", self.hub_status)
        r("GET", r"/api/shared-sales", self.shared_sales_status)
        r("GET", r"/api/shared-sales/preview", self.shared_sales_preview)
        r("GET", r"/api/shared-sales/items", self.shared_sales_items)
        r("GET", r"/api/external-sales/status", self.external_sales_status)
        r("GET", r"/api/umbral/market", self.umbral_market_list)
        r("GET", r"/api/umbral/item", self.umbral_item)
        r("GET", r"/api/foreverah/status", self.foreverah_status)
        r("POST", r"/api/foreverah/settings", self.foreverah_settings)
        r("GET", r"/api/foreverah/item", self.foreverah_item)
        r("POST", r"/api/foreverah/item/fetch", self.foreverah_item_fetch)
        r("GET", r"/api/foreverah/movers", self.foreverah_movers)
        r("GET", r"/api/foreverah/deals", self.foreverah_deals)
        r("GET", r"/api/external-sales/item/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)", self.external_sales_item)
        r("GET", r"/api/external-sales/check", self.external_sales_check)
        r("GET", r"/api/demand/fused", self.demand_fused)
        r("GET", r"/api/calibration", lambda s, q, b: s.calibration())
        r("POST", r"/api/calibration/refresh", lambda s, q, b: s.refresh_calibration())
        r("GET", r"/api/item-sales", lambda s, q, b: s.item_sales(self.market(s, q, True), _item_key(q), _int(q, "days", 30) or 30))
        r("GET", r"/api/own-sync", self.own_sync_status)
        r("POST", r"/api/own-sync", self.own_sync_update)
        r("POST", r"/api/autowatch/retry", self.autowatch_retry)
        r("GET", r"/api/sales", lambda s, q, b: s.sales(_int(q, "days") or 30))
        r("GET", r"/api/addon-data", lambda s, q, b: s.repo.get_setting("addon_data") or {"state": "not_written"})
        r("POST", r"/api/addon-data", self.addon_data_now)
        r("POST", r"/api/shopping-list/save", self.save_shopping_list)
        r("GET", r"/api/shopping-saved", self.saved_shopping_list)
        r("GET", r"/api/app-update", self.app_update)
        r("POST", r"/api/app-update/check", self.app_update_check)
        r("POST", r"/api/app-update/install", self.app_update_install)
        r("POST", r"/api/app-update/seen", self.app_update_seen)
        r("POST", r"/api/app-update/auto", self.app_update_auto)
        r("POST", r"/api/app-update/channel", self.app_update_channel)
        r("GET", r"/api/backups", self.backups)
        r("POST", r"/api/backups/create", self.backups_create)
        r("POST", r"/api/backups/restore", self.backups_restore)
        r("POST", r"/api/backups/keep", self.backups_keep)
        r("GET", r"/api/perf", self.perf)
        r("GET", r"/api/profile", self.profile)
        r("POST", r"/api/hub", self.hub_update)
        r("POST", r"/api/shared-sales", self.shared_sales_update)
        r("GET", r"/api/shuffles", lambda s, q, b: s.shuffles(
            self.market(s, q, True), character_id=_int(q, "character"), depth=_int(q, "depth", 3) or 3,
            min_roi=(_float(q, "min_roi") if q.get("min_roi") else 0.05), disenchant=q.get("disenchant", "1") != "0"))
        r("GET", r"/api/deals", self.deals)
        r("POST", r"/api/deals/seen", self.deals_seen)
        r("GET", r"/api/alert-settings", lambda s, q, b: {**__import__("goldintel.alerts", fromlist=["settings"]).settings(s.repo),
                                                         "discord_configured": bool(os.environ.get("DISCORD_WEBHOOK_URL"))})
        r("POST", r"/api/alert-settings", self.save_alert_settings)
        r("POST", r"/api/deals/test", self.test_notify)
        r("GET", r"/api/briefing", self.briefing)
        r("GET", r"/api/remote", lambda s, q, b: App.remote.status(s.repo) if App.remote else {"enabled": False})
        r("POST", r"/api/remote", self.remote_toggle)
        r("GET", r"/api/privacy", self.privacy_status)
        r("POST", r"/api/privacy/purge-names", self.privacy_purge_names)
        r("GET", r"/api/inventory-health", self.inventory_health)
        r("GET", r"/api/my-items", lambda s, q, b: s.my_items(self.market(s, q, False) if q.get("market") else s.default_market()))
        r("GET", r"/api/scorecard", lambda s, q, b: s.scorecard(self.market(s, q, True), _int(q, "days", 7) or 7))
        r("GET", r"/api/scorecard/rules", lambda s, q, b: s.scorecard_rules(self.market(s, q, True),
                                                                           max(1, min(30, _int(q, "days", 7) or 7))))
        r("GET", r"/api/capital-rank", self.capital_rank)
        r("POST", r"/api/capital-rank/crafts", self.capital_rank_crafts)
        r("GET", r"/api/vendor-flips", lambda s, q, b: s.vendor_flips_both(self.market(s, q, True)))
        r("GET", r"/api/shopping-list", self.shopping)
        r("GET", r"/api/cart", lambda s, q, b: cart_view(s.repo))
        r("POST", r"/api/cart", self.save_cart)
        r("POST", r"/api/cart/recheck", self.recheck_cart)
        r("GET", r"/api/cart/allocation", self.cart_allocation)
        r("GET", r"/api/guides", lambda s, q, b: s.guides(
            self.market(s, q, False) if q.get("market") else s.default_market(), category=q.get("category") or None,
            state=q.get("state") or None, level=_int(q, "level"), q=q.get("q", "")[:100],
            include_hidden=q.get("hidden") == "1"))
        r("GET", r"/api/guides/check", self.guide_check)
        r("POST", r"/api/guides/state", self.guide_state)
        r("POST", r"/api/guides/link", self.guide_link)
        r("POST", r"/api/guides/follow", self.guide_follow)
        r("POST", r"/api/guides/refresh", self.guide_refresh)
        r("GET", r"/api/secrets", lambda s, q, b: __import__("goldintel.secrets_store", fromlist=["status"]).status())
        r("POST", r"/api/secrets", self.save_secret)
        r("GET", r"/api/ledger",lambda s, q, b: s.ledger(_int(q, "days", 30), _int(q, "character")))
        r("POST", r"/api/ledger/manual", self.manual_tx)
        r("POST", r"/api/ledger/manual/(?P<tid>\d+)/delete", self.delete_manual_tx)
        r("GET", r"/api/characters", lambda s, q, b: s.characters())
        r("GET", r"/api/characters/worth", self.characters_worth)
        r("GET", r"/api/portfolio", lambda s, q, b: s.portfolio())
        r("POST", r"/api/portfolio", self.add_position)
        r("POST", r"/api/portfolio/(?P<pid>\d+)/close", self.close_position)
        r("POST", r"/api/portfolio/(?P<pid>\d+)/delete", self.delete_position)
        r("GET", r"/api/watchlist", self.watchlist)
        r("POST", r"/api/watchlist", self.add_watch)
        r("POST", r"/api/watchlist/delete", self.del_watch)
        r("GET", r"/api/alerts", lambda s, q, b: s.price_alerts())
        r("POST", r"/api/alerts", self.add_alert)
        r("GET", r"/api/margin-alerts", self.margin_alerts)
        r("GET", r"/api/embed/item", self.embed_item)
        r("POST", r"/api/margin-alerts", self.add_margin_alert)
        r("POST", r"/api/margin-alerts/delete", self.del_margin_alert)
        r("POST", r"/api/alerts/(?P<aid>\d+)/delete", self.del_alert)
        r("GET", r"/api/settings", self.get_settings)
        r("GET", r"/api/db-compact", self.db_compact_status)
        r("POST", r"/api/db-compact", self.db_compact_start)
        r("POST", r"/api/settings", self.set_settings)
        r("POST", r"/api/import/savedvariables", self.import_sv)
        r("POST", r"/api/import/observations", self.import_obs)
        r("POST", r"/api/advisor/chat", self.chat)
        r("POST", r"/api/backfill/ahfyi", self.trigger_backfill)
        r("GET", r"/api/advisor/status", lambda s, q, b: provider_status(s.repo))
        r("GET", r"/api/advisor/history", lambda s, q, b: Advisor(s).history(q.get("conversation_id", "")))
        r("GET", r"/api/advisor/stream", self.advisor_stream)
        r("GET", r"/api/advisor/preferences", self.advisor_prefs)
        r("POST", r"/api/advisor/preferences", self.set_advisor_prefs)
        r("GET", r"/api/advisor/metrics", self.advisor_metrics)
        r("GET", r"/api/meta", lambda s, q, b: {"strategies": {k: v.__dict__ for k, v in STRATEGIES.items()},
                                                 "profiles": list(PROFILES)})
        # ── database health (D6, db/health.py; JSON shape in docs/API.md) ─────────────────────────────
        r("GET", r"/api/db/health", self.db_health)
        r("POST", r"/api/db/health", self.db_health_do)

    ITEMS_MAX = 500

    @classmethod
    def _limit(cls, q: dict, default: int = 100) -> int:
        """`limit` clamped to 1..ITEMS_MAX (limit=-1 meant "everything": 18.6 s and 29 MB, GI-077)."""
        n = _int(q, "limit", default)
        return max(1, min(cls.ITEMS_MAX, default if n is None else n))

    def route(self, method: str, pattern: str, fn) -> None:
        self.routes.append((method, re.compile(f"^{pattern}$"), fn))

    REQUEST_CACHE_KB = 16384            # page cache of a request connection (the default 64 MB is per connection)

    # The Trading Desk's Overview must answer inside the browser's 120 s even while the app catches up on hours of
    # scans (0.26.0: after a night off, imports held the database 50-160 s each and the Desk never loaded). The
    # build runs on its own thread; a request waits OVERVIEW_BUDGET_S for it, then answers with the last finished
    # Overview of that house, marked overview_stale with its age, or {status: building} if there is none yet.
    OVERVIEW_BUDGET_S = 25.0
    OVERVIEW_LAST_MAX_S = 48 * 3600          # an older last Overview is not shown: "building" instead

    def overview_budgeted(self, s: Services, market_id: str | None) -> dict:
        reg = self.__dict__.setdefault("_ov_builds", {})
        lock = self.__dict__.setdefault("_ov_lock", threading.Lock())
        with lock:
            ent = reg.setdefault(market_id, {"thread": None, "result": None, "error": None, "last": None})
            t = ent["thread"]
            if t is not None and not t.is_alive() and (ent.get("result") is not None or ent.get("error") is not None):
                done = self._ov_collect(ent)             # a build finished since the last request: serve it
                if done is not None:
                    return done
            if t is None or not t.is_alive():
                ent["result"] = ent["error"] = None
                t = ent["thread"] = threading.Thread(target=self._ov_build, args=(ent, market_id),
                                                     name=f"goldintel-overview-{market_id}", daemon=True)
                t.start()
        t.join(self.OVERVIEW_BUDGET_S)
        if t.is_alive():
            self._ov_report_stuck(ent, t, market_id)
        with lock:
            if not t.is_alive():
                out = self._ov_collect(ent)
                if out is not None:
                    return out
            last = ent["last"]
        now = int(self.clock())
        if last and 0 <= now - last[0] <= self.OVERVIEW_LAST_MAX_S * 1000:
            out = dict(last[1])
            age = max(0, now - last[0]) // 1000
            out["overview_stale"] = {"built_at": last[0], "age_s": age, "rebuilding": True,
                                     "note": "the app is busy catching up on new data: this is the Desk as of "
                                             "its last finished build, and a new one is on its way"}
            return out
        return {"status": "building", "market_id": market_id, "retry_s": 15,
                "note": "the app is busy catching up on new data and is building the Desk: it updates by itself"}

    OVERVIEW_STACK_AFTER_S = 120.0       # a build running longer: log where it is (once a minute at most)

    def _ov_report_stuck(self, ent: dict, t: threading.Thread, market_id: str | None) -> None:
        """Diagnostics (0.26.0: on one large database the Desk build never finished, with nothing in the log). Logs
        how long the build has run and, past OVERVIEW_STACK_AFTER_S, the stack it is in, at most once a minute."""
        import sys
        import traceback
        started = ent.get("started") or time.monotonic()
        ran = time.monotonic() - started
        if ran < self.OVERVIEW_STACK_AFTER_S or time.monotonic() - (ent.get("stack_logged") or 0) < 60:
            return
        ent["stack_logged"] = time.monotonic()
        frame = sys._current_frames().get(t.ident or -1)
        where = "".join(traceback.format_stack(frame)[-14:]) if frame is not None else "(no frame)"
        log.warning("Desk build for %s still running after %.0f s; it is at:\n%s", market_id, ran, where)

    def _ov_build(self, ent: dict, market_id: str | None) -> None:
        ent["started"] = time.monotonic()
        try:
            from ..services import prebuilt
            s = self.services()
            prebuilt.LOCAL.stood_in = None
            with _stand_ins():
                out = s.overview(market_id)
            oldest = getattr(prebuilt.LOCAL, "stood_in", None)
            prebuilt.LOCAL.stood_in = None
            if oldest is not None and isinstance(out, dict):
                # some of it is an earlier build standing in (services/prebuilt.stand_ins): say as of when
                out = {**out, "overview_stale": {
                    "built_at": oldest, "age_s": max(0, int(self.clock()) - oldest) // 1000, "rebuilding": True,
                    "note": "the app is catching up on new data, so parts of the Desk are from an earlier build"}}
            ent["result"] = (int(self.clock()), out)
            log.info("Desk build for %s took %.1f s", market_id, time.monotonic() - ent["started"])
        except Exception as e:  # noqa: BLE001 - reported to the next request
            log.warning("overview build for %s failed: %s", market_id, e)
            ent["error"] = e
        finally:
            self.release_thread()

    @staticmethod
    def _ov_collect(ent: dict) -> dict | None:
        """The finished build's Overview (kept as `last`), or None; a failed build re-raises to the request."""
        if ent.get("result") is not None:
            ent["last"] = ent["result"]
            ent["result"] = None
            return ent["last"][1]
        err, ent["error"] = ent.get("error"), None
        if err is not None:
            raise err
        return None

    def services(self) -> Services:
        svc = getattr(self.local, "svc", None)
        if svc is None:
            repo = SQLiteRepository(self.db_path)
            if self.db_path != ":memory:" and not getattr(self.local, "keep_conn", False):
                try:
                    repo.conn.execute(f"PRAGMA cache_size = -{self.REQUEST_CACHE_KB}")
                except Exception as exc:  # noqa: BLE001
                    log.warning("couldn't set the request cache size: %s", exc)
            svc = self.local.svc = Services(repo, self.clock)
        return svc

    def release_thread(self) -> None:
        """Close this thread's connection (GI-051): HTTP request threads are one-shot, and their
        connections used to stay open until garbage collection (77 open fds, 1.27 GB idle)."""
        svc = self.local.__dict__.pop("svc", None)
        repo = getattr(svc, "repo", None)
        conn = getattr(repo, "conn", None)
        if conn is None:
            return
        try:
            if conn.in_transaction:
                conn.rollback()
            repo.close()
        except Exception as e:  # noqa: BLE001
            log.debug("closing a request connection: %s", e)

    FLOW_FLAGS = ("supply building", "dump", "draining")

    def signals_flow(self, s: Services, q: dict, b: bytes):
        flag = q.get("flag") or None
        if flag and flag not in self.FLOW_FLAGS:
            raise ApiError(400, "flag must be one of: " + ", ".join(self.FLOW_FLAGS))
        days = _int(q, "days", 3) or 3
        if not 1 <= days <= 14:
            raise ApiError(400, "days out of range")
        return s.signals_flow(self.market(s, q, True), flag, days)

    # Hour of day (market/hours.py): tz = the browser's IANA zone, tzoffset = its offset in minutes east of UTC
    @staticmethod
    def _hours_args(q: dict) -> dict:
        tz = q.get("tz") or None
        if tz and not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", tz):
            raise ApiError(400, "bad tz")
        days = _int(q, "days", 30) or 30
        if not 7 <= days <= 30:
            raise ApiError(400, "days out of range (7-30)")
        return {"tz_name": tz, "tz_offset": _int(q, "tzoffset"), "days": days}

    def _tz_args(self, q: dict) -> dict:
        """The browser's zone only (the weekly patterns choose their own span with `weeks`)."""
        a = self._hours_args({k: v for k, v in q.items() if k != "days"})
        return {"tz_name": a["tz_name"], "tz_offset": a["tz_offset"]}

    def item_tip(self, s: Services, q: dict, b, key: str) -> dict:
        """The dashboard's hover card for one item (services/itemtip.py): light, kept for a minute or two."""
        from ..services.itemtip import item_tip
        return item_tip(s, self.market(s, q, True) or "", key)

    def item_hours(self, s: Services, q: dict, b, key: str) -> dict:
        from ..market.hours import item_profile
        m = self.market(s, q, True)
        return self._hours_trust(s, m, item_profile(s.repo, m, key, s.clock(), **self._hours_args(q)))

    def item_hourly(self, s: Services, q: dict, b, key: str) -> dict:
        """Hourly market values of one item for the candle chart (market/hours.item_hourly): read-only."""
        from ..market.hours import KEEP_DAYS, item_hourly
        from ..trust_rows import snapshot_trust
        days = _int(q, "days", 7) or 7
        if not 1 <= days <= KEEP_DAYS:
            raise ApiError(400, f"days out of range (1-{KEEP_DAYS})")
        m = self.market(s, q, True) or ""
        out = item_hourly(s.repo, m, key, s.clock(), days=days)
        # measured values, not an estimate; confidence follows how many of the window's hours have a snapshot
        cover = out["hours"] / out["hours_possible"]
        out["trust"] = snapshot_trust(round(min(0.9, 0.3 + 0.6 * cover), 2) if out["hours"] else 0.0,
                                      s.newest_snapshot_at(m), s.clock(), provisional=not out["hours"], estimate=False)
        return out

    def house_hours(self, s: Services, q: dict, b) -> dict:
        from ..market.hours import house_profile
        m = self.market(s, q, True)
        return self._hours_trust(s, m, house_profile(s.repo, m, s.clock(), **self._hours_args(q)))

    HOURS_CONF = {"high": 0.8, "medium": 0.55, "low": 0.3}

    @classmethod
    def _hours_trust(cls, s: Services, market_id: str, out: dict) -> dict:
        """Trust fields of an hour-of-day profile (P3-03): the price pattern's confidence (no reliable
        pattern: 0.2), the age of the newest Blizzard snapshot of the house, an estimate."""
        from ..trust_rows import snapshot_trust
        if not out:
            return out
        p = out.get("price") or {}
        conf = cls.HOURS_CONF.get(p.get("confidence"), 0.2 if out.get("days") else 0.0)
        out["trust"] = snapshot_trust(conf, s.newest_snapshot_at(market_id), s.clock(),
                                      provisional=not out.get("available"), estimate=True)
        return out

    def market(self, s: Services, q: dict, required: bool = False) -> str | None:
        m = q.get("market") or s.default_market()
        if m and s.repo.get_market(m) is None:
            raise ApiError(404, f"unknown market {m}")
        if required and not m:
            raise ApiError(409, "no market data yet: import a scan or run a sync first")
        return m

    # Heavy read-only pages are cached until the data changes (new batch, rollup or game data) or for
    # CACHE_TTL_S at most, so switching between sections is instant. Any POST clears the cache.
    CACHEABLE = re.compile(r"^/api/(overview|opportunities|items|flips|cross-ah|crafting|leveling|farming|world|shuffles|ledger|"
                           r"characters|portfolio|vendor-flips|swing|flip-tracker|craft-tracker|events/\d+/(plan|playbook)|event-schedule|shopping-list|hours|my-items|scorecard|briefing|sales|signals)(/|$)")
    CACHE_TTL_S = 300
    _cache_epoch = 0
    NO_INVALIDATE = frozenset({"/api/shopping-list/save", "/api/cart", "/api/deals/seen", "/api/addon-data",
                               "/api/app-update/check", "/api/app-update/seen", "/api/app-update/install",
                               "/api/app-update/auto", "/api/craft-plan", "/api/craft-plan/clear",
                               "/api/cart/recheck", "/api/app-update/channel", "/api/backups/create",
                               "/api/backups/keep", "/api/db/health"})   # change no page data          # bumped by background jobs that change results without a new batch

    def _fingerprint(self, s) -> str:
        r = s.page_fingerprint()
        return "|".join(str(r[k]) for k in ("b", "p", "t", "f", "r", "g", "k", "tr", "xs")) + f"|{App._cache_epoch}"

    _active = 0                         # dashboard requests in progress (the warmer yields to them, GI-052)
    _waiting = 0                        # ... of which waiting for a page someone else is building
    _active_lock = threading.Lock()
    _idle_since = 0.0

    @classmethod
    def busy(cls) -> bool:
        """A dashboard request is running (not just waiting for a build the warmer may be doing)."""
        return cls._active - cls._waiting > 0

    @classmethod
    def quiet_for(cls) -> float:
        """Seconds since the last dashboard request ended (0 while one is running)."""
        return 0.0 if cls.busy() else time.monotonic() - cls._idle_since

    def dispatch(self, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                 seen_at: float | None = None):
        # the slow-query log counts statements by page (db/health.py); ids folded: one label per route
        label = f"{'warm ' if warming else ''}{method} {_ID_IN_PATH.sub('/{id}', path)}"
        if not warming:
            with App._active_lock:
                App._active += 1
            try:
                with _dbhealth.where(label):
                    return self._dispatch_tx(method, path, query, body, warming=warming, seen_at=seen_at)
            finally:
                with App._active_lock:
                    App._active -= 1
                    App._idle_since = time.monotonic()
        with _dbhealth.where(label):
            return self._dispatch_tx(method, path, query, body, warming=warming, seen_at=seen_at)

    def _dispatch_tx(self, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                     seen_at: float | None = None):
        s = self.services()
        try:
            return self._dispatch(s, method, path, query, body, warming=warming, seen_at=seen_at)
        except BaseException:
            # a handler that failed must not have half its writes committed below (GI-011)
            conn = getattr(s.repo, "conn", None)
            if conn is not None and conn.in_transaction:
                log.warning("%s %s failed with a write open; rolling it back", method, path)
                try:
                    conn.rollback()
                except Exception as exc:  # noqa: BLE001
                    log.warning("rollback after a failed handler: %s", exc)
            raise
        finally:
            # A request must never leave a write open: SQLite keeps the whole database locked for
            # every other writer (imports, syncs, the cart) until it's committed.
            conn = getattr(s.repo, "conn", None)
            if conn is not None and conn.in_transaction:
                log.warning("%s %s left a transaction open; committing it", method, path)
                try:
                    conn.commit()
                except Exception as e:  # noqa: BLE001
                    log.error("commit after %s %s failed: %s", method, path, e)
                    try:
                        conn.rollback()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("rollback after a failed commit: %s", exc)

    def compute_get(self, path: str, query: dict):
        """A GET route's result computed directly, without the response cache (the warm process)."""
        s = self.services()
        for m, pat, fn in self.routes:
            mt = pat.match(path) if m == "GET" else None
            if mt:
                return fn(s, query, b"", **mt.groupdict())
        raise ApiError(404, "not found")

    def release_open_write(self) -> None:
        """Commit what a read route left open (as dispatch does), so nothing holds SQLite's lock."""
        conn = getattr(getattr(getattr(self.local, "svc", None), "repo", None), "conn", None)
        if conn is not None and conn.in_transaction:
            try:
                conn.commit()
            except Exception:  # noqa: BLE001
                conn.rollback()

    warm_process = None                 # api/warmproc.WarmProcess when pages are pre-built in a child

    def _invalidate(self) -> None:
        with self._lock:                                 # GB-110: never mutate the LRU outside its lock
            self._cache.clear()
        from ..services import bump_settings_epoch
        bump_settings_epoch()
        if self.warmer:
            self.warmer.poke()                           # rebuild what the dashboard just showed

    def _dispatch(self, s, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                  seen_at: float | None = None):
        if method != "GET" and path not in self.NO_INVALIDATE:
            # Invalidate after the write, not before: a page built while the write runs must not be
            # cached as current for 5 minutes (GI-050). Also on failure (it may have written part).
            try:
                return self._route(s, method, path, query, body, warming=warming, seen_at=seen_at)
            finally:
                self._invalidate()
        return self._route(s, method, path, query, body, warming=warming, seen_at=seen_at)

    def _route(self, s, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
               seen_at: float | None = None):
        for m, pat, fn in self.routes:
            if m != method:
                continue
            mt = pat.match(path)
            if mt:
                for k, v in mt.groupdict().items():      # ids in the path: SQLite can't bind > 2^63 (GB-114)
                    n = re.match(r"\d+", v or "")
                    if n and (len(n.group()) > 19 or int(n.group()) > SQLITE_MAX):
                        raise ApiError(400, f"{k} is out of range", k)
                if method == "GET" and self.CACHEABLE.match(path) and query.get("ai") != "1":
                    return self._cached(s, path, query, lambda: fn(s, query, body, **mt.groupdict()), warming, seen_at)
                return fn(s, query, body, **mt.groupdict())
        raise ApiError(404, "not found")

    # Serve-then-refresh: a page whose cached copy is out of date comes back at once and is rebuilt in
    # the background, as long as that copy is still at least as new as what the dashboard is showing
    # (`seen_at`: when you last loaded or clicked "New prices — refresh"). Switching tabs never waits
    # for a rebuild just because new data arrived; the refresh button still gets you the new numbers.
    STALE_MAX_S = 1800

    WAIT_MAX_S = 900                    # a waiter gives up (503) rather than build the same page twice
    WAIT_POLL_S = 30.0
    CACHE_MAX_ENTRIES = 300
    CACHE_MAX_BYTES = 96 * 1024 * 1024  # estimated JSON size of everything cached (GI-051)
    CACHE_ITEM_MAX_BYTES = 12 * 1024 * 1024

    def _cached(self, s, path: str, query: dict, compute, warming: bool, seen_at: float | None = None):
        """One build per key at a time (GI-050): concurrent requests wait for the build in progress
        (however long it takes, up to WAIT_MAX_S) instead of starting their own after 2 x 60 s, and
        only the builder removes its in-flight marker. A copy at least as new as what the dashboard
        shows is served at once while a rebuild runs (stale-while-wait)."""
        key = (path, tuple(sorted(query.items())))
        if not warming:
            with self._lock:                              # the warmer recomputes these after new data
                self._recent[key] = (path, dict(query))
                self._recent.move_to_end(key)
                self._recent_at[key] = time.monotonic()
                while len(self._recent) > 30:
                    old, _ = self._recent.popitem(last=False)
                    self._recent_at.pop(old, None)
        fp = self._fingerprint(s)
        give_up = time.monotonic() + self.WAIT_MAX_S
        self.local.built_at = time.time()
        while True:
            hit = self._cache.get(key)
            now = time.monotonic()
            if hit and hit[0] == fp and now - hit[1] < self.CACHE_TTL_S:
                self._touch(key)
                return self._served(hit, warming)
            if hit and not warming and now - hit[1] < self.STALE_MAX_S and (
                    hit[0] == fp or (seen_at is not None and hit[3] >= seen_at)):
                self._refresh_later(key, path, query)
                return self._served(hit, warming)
            with self._lock:
                ev = self._inflight.get(key)
                mine = ev is None
                if mine:
                    ev = self._inflight[key] = threading.Event()
                    ev.error = ev.result = None
            if mine:
                break
            left = give_up - time.monotonic()
            if left <= 0:
                raise ApiError(503, "this page is still being built (it takes long on a big database); try again shortly")
            if not warming:
                with App._active_lock:
                    App._waiting += 1
            try:
                done = ev.wait(min(left, self.WAIT_POLL_S))
            finally:
                if not warming:
                    with App._active_lock:
                        App._waiting -= 1
            if done:
                if ev.error is not None:
                    raise ev.error                        # the build everyone waited for failed: same answer
                if ev.result is not None and getattr(ev, "fp", None) == fp:
                    return ev.result                      # e.g. too big to cache: still built only once
        try:
            out = self._store(key, fp, compute)
            ev.result, ev.fp = out, fp
            return out
        except Exception as e:
            ev.error = e
            raise
        finally:
            with self._lock:
                if self._inflight.get(key) is ev:         # only the builder removes its own marker
                    del self._inflight[key]
            ev.set()

    def _served(self, hit, warming: bool):
        """A cached page as of now (GB-039): ages moved on by the time since it was built, `stale`
        re-evaluated; the build time goes out in the X-GI-Built-At header."""
        self.local.built_at = hit[3]
        if warming:
            return hit[2]
        from .ages import shift_ages
        return shift_ages(hit[2], int(time.time() - hit[3]))

    def _touch(self, key) -> None:
        with self._lock:                                 # GB-110: _store iterates the LRU under this lock
            try:
                self._cache.move_to_end(key)
            except (KeyError, AttributeError):
                pass

    def _store(self, key, fp, compute):
        started = time.time()
        out = compute()
        size = _approx_size(out)
        # a stand-in answer (still building, or the last finished Overview while a new one builds) is never cached:
        # the next request must see the build as soon as it finishes
        if size > self.CACHE_ITEM_MAX_BYTES or (isinstance(out, dict) and (out.get("status") == "building"
                                                                          or "overview_stale" in out)):
            with self._lock:
                self._cache.pop(key, None)
            return out
        with self._lock:
            self._cache[key] = (fp, time.monotonic(), out, started)
            self._cache_sizes[key] = size
            self._touch(key)
            total = sum(self._cache_sizes.get(k, 0) for k in self._cache)
            while self._cache and (len(self._cache) > self.CACHE_MAX_ENTRIES or total > self.CACHE_MAX_BYTES):
                old = next(iter(self._cache))             # least recently used first
                if old == key:
                    break
                self._cache.pop(old, None)
                total -= self._cache_sizes.pop(old, 0)
            for k in [k for k in self._cache_sizes if k not in self._cache]:
                del self._cache_sizes[k]
        return out

    def _refresh_later(self, key, path: str, query: dict) -> None:
        """Rebuild one page on a background thread (its own database connection: they're per thread)."""
        with self._lock:
            if key in self._inflight or key in self._refreshing:
                return
            self._refreshing.add(key)

        def run() -> None:
            try:
                wp = self.warm_process
                if wp is not None:                    # built in the warm process: the server keeps its CPU
                    s = self.services()
                    self._cached(s, path, dict(query), lambda: wp.build(path, dict(query)), True)
                else:
                    self.dispatch("GET", path, dict(query), b"", warming=True)
            except Exception as e:  # noqa: BLE001 - the next visit computes it in the foreground
                log.debug("background refresh %s failed: %s", path, e)
            finally:
                with self._lock:
                    self._refreshing.discard(key)
                self.release_thread()
        threading.Thread(target=run, daemon=True, name="page-refresh").start()

    def is_warm(self, key, fp) -> bool:
        """Built from the current data. Age alone doesn't make the warmer rebuild a page (it rebuilt ~20
        pages every few minutes with nothing new): an old copy is served and refreshed on visit."""
        hit = self._cache.get(key)
        return bool(hit and hit[0] == fp and time.monotonic() - hit[1] < self.STALE_MAX_S)

    # handlers ---------------------------------------------------------------
    def status(self, s, q, b):
        st = s.status(full=q.get("full") != "0")
        st["autowatch"] = s.repo.get_setting("autowatch")
        st["workers"] = supervisor.status()          # heartbeat, last error, state per background worker
        st["workers_down"] = supervisor.problems()
        st["writer"] = WRITER.status()               # who writes now, who waits, paused for Compact
        if App.db_path and App.db_path != ":memory:":
            from .. import backup as _bk
            st["pre_migrate_skipped"] = _bk.pre_migrate_skipped(App.db_path)   # GB-093: sticky until a good backup
        st["warm_process"] = self.warm_process.status() if self.warm_process else None
        # the scheduled Blizzard sync (GOLDINTEL_SYNC_MINUTES): its last result or error, shown on Settings (GB-124)
        st["last_scheduled_sync"] = s.repo.get_setting("last_scheduled_sync")
        # where market prices come from (sources/umbral_market.py). With "umbral" the dashboard shows the provider's
        # credit on every page and links item names to its item pages (its terms)
        from ..sources import umbral_market as _um
        from ..sources.external_read import CREDITS as _credits
        from ..sources.external_read import config as _xs_config
        on = _um.is_on(s.repo)
        st["market_source"] = {"source": _um.SOURCE if on else "blizzard",
                               "credit": dict(_credits["umbral"]) if on else None,
                               "item_url": "https://umbralmarket.com/forever/item/{id}" if on else None,
                               "depth_note": _um.DEPTH_NOTE if on else None,
                               # Umbral's lists are downloaded (as the price source, or beside your own prices)
                               "lists": bool(on or _xs_config(s.repo)["umbral"])}
        from ..sources import forever_ah as _fa
        st["foreverah"] = {"on": _fa.active(s.repo), "credit": dict(_fa.CREDIT)}
        if _fa.mode_on(s.repo):
            # Forever AH is the price source: its credit on every page; item names stay Gold Intel's own pages
            st["market_source"] = {"source": _fa.MODE, "credit": dict(_fa.CREDIT), "item_url": None,
                                   "depth_note": _fa.DEPTH_NOTE, "lists": bool(_xs_config(s.repo)["umbral"]),
                                   "delivery": _fa.delivery(s.repo, s.clock())}
        return st

    def version(self, s, q, b):
        """Cheap fingerprints the dashboard polls. `game` changes when your own addon data arrives;
        `market` when prices change (scans, Blizzard sync, auctionhouse.fyi backfill)."""
        r = s.version_counters()
        aw = s.repo.get_setting("autowatch") or {}
        bf = s.repo.get_setting("ahfyi_backfill") or {}
        game = "-".join(str(r[k]) for k in ("t", "f", "c", "r", "g", "a"))
        market = f"{r['b']}-{r['p']}"
        return {"version": f"{game}|{market}", "game": game, "market": market,
                "last_import": aw.get("imported_at"), "watch_state": aw.get("state"),
                "backfill": {"state": bf.get("state"), "done": bf.get("done"), "total": bf.get("total")},
                "workers_down": supervisor.problems(),
                "writer_paused": WRITER.paused(),
                "boot": App.BOOT,          # changes when the app restarts (e.g. after an update): the page reloads
                "app_update_state": _update_state(),   # the header's update wheel (update/progress.py)
                "app_version": app_version(), "addon_version": addon_version()}   # one source: the TOC (GI-083)          # changes when the app restarts (e.g. after an update): the page reloads

    def farming_realised(self, s, q, b):
        """The audit of one farming session's realised income (farming/attribution.py): every attributed sale with
        its source mail, the rule that matched it, and the theoretical / realised / projected figures kept apart."""
        sid = _int(q, "session")
        if sid is None:
            raise ApiError(400, "session is required")
        try:
            out = s.farming_realised(self.market(s, q, False), sid)
        except (ValueError, KeyError, LookupError) as e:
            raise ApiError(404, str(e) or "unknown session") from None
        if out is None:
            raise ApiError(404, "unknown session")
        return out

    def houses_list(self, s, q, b):
        """Blizzard houses and the evidence for mapping each to one of your markets (sources/house_match.py):
        best and runner-up candidate, status, what evidence is still missing, and the audit trail."""
        from ..sources import house_match as hm
        return {"rule_version": hm.RULE_VERSION, "rules": hm.RULES, "houses": hm.houses(s.repo),
                "audit": hm.audit_trail(s.repo, limit=100)}

    def _house_change(self, s, b, fn_name: str, need_market: bool):
        from ..sources import house_match as hm
        d = _json(b) if b else {}
        if not isinstance(d, dict) or not d.get("house") or (need_market and not d.get("market")):
            raise ApiError(400, "house and market are required" if need_market else "house is required")
        args = [str(d["house"])] + ([str(d["market"])] if need_market else [])
        fn = getattr(hm, fn_name)
        try:
            if d.get("yes") is True:                 # the change itself: one writer at a time
                with self.write_lock:
                    return fn(s.repo, *args, yes=True)
            return fn(s.repo, *args)                 # the plan only: nothing is written
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def houses_confirm(self, s, q, b):
        """Confirm a house -> market mapping by hand. Without "yes": true the answer is the plan (what would move);
        with it the merge runs in one transaction, is recorded in the audit trail and can be undone."""
        return self._house_change(s, b, "confirm", True)

    def houses_undo(self, s, q, b):
        """Undo a house mapping (restores the rows backed up at the merge). Without "yes": true: the plan only."""
        return self._house_change(s, b, "undo", False)

    def pipeline_health(self, s, q, b):
        """Shared data pipeline health (sources/pipeline_health.py): last successful fetch, snapshot coverage,
        missing houses or scopes, manifest and import state, history gaps, integrity failures and recovery.
        Read-only. Anything that cannot be checked is reported as unknown, never as healthy."""
        from ..sources.pipeline_health import health
        return health(s.repo, s.clock())

    def data_health(self, s, q, b):
        """Per-house data health (services/data_health.py; docs/DATA_HEALTH.md): scan age and cadence over 7 days,
        gaps, source disagreements, price jumps, import failures, addon import age, and how each affects the
        recommendations. Read-only; unknown is never reported as healthy."""
        from ..services.data_health import data_health
        return data_health(s.repo, s.clock())

    def undercut_validation(self, s, q, b):
        """The undercut model checked against your realised postings (market/undercut_validation.py;
        docs/UNDERCUT_VALIDATION.md). Read-only; the model stays off whatever it says."""
        from ..market.undercut_validation import validate
        return validate(s.repo, s.clock(), self.market(s, q, True) if q.get("market") else None)

    OPP_PREFS = ("rank", "objective", "risk", "capital", "eligible", "max_trade_share", "max_days", "min_conf", "layer")

    def _opp_prefs(self, q) -> dict:
        """The opportunity layer's query parameters (docs/OPPORTUNITY_LAYER.md); absent = the saved preference."""
        from ..opportunity import score
        out = {"objective": choice(q.get("objective"), "objective", score.OBJECTIVES),
               "risk": choice(q.get("risk"), "risk", tuple(score.RISK)),
               "capital": as_money(q.get("capital"), "capital"),
               "max_trade_share": as_float(q.get("max_trade_share"), "max_trade_share", lo=0.0001, hi=1),
               "max_days": as_float(q.get("max_days"), "max_days", lo=0.01, hi=365),
               "min_conf": as_float(q.get("min_conf"), "min_conf", lo=0, hi=1)}
        return {k: v for k, v in out.items() if v is not None}

    def opportunities_best(self, s, q, b):
        """The best actions now (services/opportunities.best_actions): the top eligible rows by the risk-adjusted
        score, each with its score breakdown, stop conditions and reason. Estimates, never guarantees."""
        from ..services import opportunities as opp
        n = _int(q, "n", 5) or 5
        if not 1 <= n <= 50:
            raise ApiError(400, "n out of range (1-50)")
        try:
            return opp.best_actions(s, self.market(s, q, True), n, **self._opp_prefs(q))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def opportunities(self, s, q, b):
        """The Opportunities board (services/opportunities.py). The stored build is served when it was made from
        the current data and is under an hour old (right after a restart: no rebuild wait); otherwise it is built
        and stored. Every row carries conf_effective / conf_basis / stale (opportunities.freshen). With any
        opportunity-layer parameter (rank, objective, risk, capital, eligible, max_trade_share, max_days, min_conf,
        layer=1) the layer (score, eligibility, stop conditions) runs on that same build. `build_id` is the one
        /api/opportunities/best carries for the same build."""
        from ..services import opportunities as opp
        m = self.market(s, q, True)
        now = s.clock()
        if any(q.get(k) not in (None, "") for k in self.OPP_PREFS):
            try:      # the layer on the board's own build (same build_id as the plain board and Best actions)
                board = opp.layered_board(s, m, rank=choice(q.get("rank"), "rank", ("gpd", "score"), default="gpd"),
                                          eligible_only=q.get("eligible") == "1", now=now, **self._opp_prefs(q))
            except ValueError as e:
                raise ApiError(400, str(e)) from None
            return opp.annotate_pooled(s.repo, board, now)
        if q.get("fresh") == "1":
            board = opp.board_for(s, m, now, force=True)        # built anew and stored (Best actions follows it)
        else:
            # the stored build while it is current (built from this data, under an hour old), else built and stored;
            # every row carries conf_effective (services/opportunities.freshen): one confidence on every surface
            board = opp.board_for(s, m, now)
        return opp.annotate_pooled(s.repo, board, now)

    def track_record(self, s, q, b):
        """Predicted against actual per strategy (services/track_record.py)."""
        from ..services import track_record
        out = track_record.summary(s.repo, s.clock())
        names = s.names([str(r["item_id"]) for r in out["recent"]] + [str(r["item_id"]) for r in out["items"]])
        for r in out["recent"] + out["items"]:
            r["name"] = names.get(str(r["item_id"]))
        return out

    def flips(self, s, q, b):
        st = q.get("strategy", "balanced")
        if st not in STRATEGIES:
            raise ApiError(400, "unknown strategy")
        short = None
        if q.get("short") in ("0", "1"):
            short = q["short"] == "1"       # (viewing never saves it: the page saves it when you tick the box)
        return _shown(lambda: s.flips(self.market(s, q, True), st, short_history=short))

    def capital_plan(self, s, q, b):
        d = _json(b)
        rules = CapitalRules(bankroll=as_money(d.get("bankroll"), "bankroll", required=True), reserve=as_money(d.get("reserve"), "reserve", default=0),
                             max_total=as_money(d.get("max_total") or None, "max_total"),
                             max_per_item=as_money(d.get("max_per_item") or None, "max_per_item"),
                             max_per_item_pct=as_float(d.get("max_per_item_pct"), "max_per_item_pct", default=0.25),
                             min_profit=as_money(d.get("min_profit"), "min_profit", default=0),
                             min_roi=as_float(d.get("min_roi"), "min_roi", default=0.0),
                             risk_tolerance=choice(d.get("risk_tolerance"), "risk_tolerance", ("low", "medium", "high"),
                                                   default="medium"))
        if not 0 < rules.max_per_item_pct <= 1:
            raise ApiError(400, "invalid max_per_item_pct or risk_tolerance", "max_per_item_pct")
        # an unknown strategy reached STRATEGIES[...] (KeyError -> 500) (SVC-010 / GB-114)
        strategy = choice(d.get("strategy"), "strategy", tuple(STRATEGIES), default="balanced")
        # rows from rules the Scorecard demoted only when asked (the Flipping page's "show them"; TAB-APPB-003)
        return s.capital_plan(self.market(s, q, True), strategy, rules, include_demoted=d.get("include_demoted") is True)

    def capital_rank(self, s, q, b):
        src = q.get("source", "flips")
        st = q.get("strategy", "balanced")
        if src not in ("flips", "cross") or st not in STRATEGIES:
            raise ApiError(400, "source must be flips|cross and strategy a known strategy")
        try:
            bank = parse_money(q["bankroll"]) if q.get("bankroll") else None
        except ValueError:
            raise ApiError(400, "bankroll: enter an amount like 250g") from None
        ip, gp = _float(q, "item_pct"), _float(q, "group_pct")
        if any(v is not None and not 0 < v <= 1 for v in (ip, gp)):
            raise ApiError(400, "item_pct and group_pct must be between 0 and 1")
        return s.capital_rank(self.market(s, q, True), src, strategy=st, bankroll=bank, max_item_pct=ip,
                              max_group_pct=gp, include_demoted=q.get("demoted") == "1",
                              include_check=q.get("check") == "1")

    def capital_rank_crafts(self, s, q, b):
        """Profit per gold per day and quarter-Kelly sizes for the crafts of a budget plan you have
        on screen (body: {crafts: [...], bankroll?}); nothing is re-priced."""
        from ..flipping import capital
        d = _json(b) or {}
        try:
            crafts = [{"recipe_id": as_int(c["recipe_id"], "recipe_id", required=True), "name": str(c.get("name") or "")[:80],
                       "crafts": as_int(c["crafts"], "crafts", required=True), "cost": as_int(c["cost"], "cost", required=True),
                       "profit": as_int(c["profit"], "profit", required=True), "output_item": as_int(c.get("output_item"), "output_item"),
                       "days_to_sell": as_float(c.get("days_to_sell"), "days_to_sell", lo=0)}
                      for c in d.get("crafts") or []][:200]
            bank = as_money(d.get("bankroll") or None, "bankroll")
        except (KeyError, TypeError, AttributeError) as e:
            raise ApiError(400, f"bad crafts: {e}") from None
        return capital.rank(s, capital.rows_from_crafts([c for c in crafts if c["crafts"] > 0]), "crafts",
                            bankroll_override=bank)

    def crafting_catalog(self, s, q, b):
        """Whole-catalogue craft scan (crafting/catalog_scan.py), paged: limit 1..500 (default 50), offset."""
        limit, offset = _int(q, "limit", 50), _int(q, "offset", 0)
        if limit is None or not 1 <= limit <= 500:
            raise ApiError(400, "limit must be 1..500")
        if offset is None or offset < 0:
            raise ApiError(400, "offset must be 0 or more")
        return s.catalog_scan(self.market(s, q, True), limit=limit, offset=offset,
                              profession=(str(q.get("profession") or "")[:40] or None))

    def crafting(self, s, q, b):
        method = q.get("method", "current")
        if method not in ("current", "historical", "user"):
            raise ApiError(400, "method must be current|historical|user")
        costs = {int(k): int(v) for k, v in (s.repo.get_setting("user_costs", {}) or {}).items()}
        share = q.get("max_share")
        out = s.crafting(self.market(s, q, True), character_id=_int(q, "character"), method=method,
                          capital=_int(q, "capital"), user_costs=costs, budget=_int(q, "budget"),
                          sell_days=max(1, min(14, _int(q, "sell_days", 3))),
                          max_share=min(1.0, max(0.05, as_float(share, "max_share"))) if share else 0.5,
                          use_held=q.get("use_held", "1") != "0", plan_profession=q.get("profession") or None,
                          include_unverified=q.get("unverified") == "1",
                          include_unlisted=q.get("unlisted") == "1",
                          catalog=q.get("catalog", "1") != "0",       # recipes you haven't captured, flagged
                          exclude=_id_set(q.get("exclude")), prefer=_id_set(q.get("prefer")),
                          max_crafts=(_int(q, "max_crafts") or None))
        # the result is shared (services memo, GI-107): this page changes only its own shallow copies
        out = {**out}
        if q.get("rank") == "capital" and out.get("budget_plan"):
            # profit per gold per day and quarter-Kelly sizes for the planned crafts (flipping/capital.py)
            from ..flipping import capital
            out["budget_plan"] = {**out["budget_plan"], "capital_time": capital.rank(
                s, capital.rows_from_crafts(out["budget_plan"]["crafts"]), "crafts",
                bankroll_override=_money_or_none(q.get("bankroll")))}
        # the page shows the lists, not every recipe in full (that was ~8 MB): "all" stays server-side
        out.pop("all", None)
        out["event_flags"] = _event_flags(s)
        if isinstance(out.get("unprofitable"), list):
            out["unprofitable"] = out["unprofitable"][:150]
        return out

    def craft_plan(self, s, q, b):
        """The crafting plan you saved, with progress: crafts made since (addon craft log) and
        materials bought for it (cart)."""
        p = s.repo.get_setting("craft_plan")
        if not p:
            return {"plan": None}
        made = s.crafts_made_since(p["saved_at"])
        bought = s.repo.get_setting("cart.bought") or {}
        cart = {c["k"]: c for c in s.repo.get_setting("cart") or []}
        for c in p["crafts"]:
            c["made"] = min(c["crafts"], made.get(c["recipe_id"], 0))
        for m in p["shopping"]:
            m["bought"] = sum(int(bought.get(k) or 0) for k in m.get("cart_keys", []) if k in cart)
            m["in_cart"] = any(k in cart for k in m.get("cart_keys", []))
        return {"plan": p}

    def craft_plan_save(self, s, q, b):
        body = _json(b) or {}
        p = body.get("plan") or {}
        if not isinstance(p, dict):
            raise bad("plan", "plan must be an object")
        try:
            crafts = [{"recipe_id": int(c["recipe_id"]), "name": str(c["name"])[:80], "profession": c.get("profession"),
                       "crafts": int(c["crafts"]), "units": float(c.get("units") or 0), "output_item": c.get("output_item"),
                       "output_name": str(c.get("output_name") or "")[:80], "crafter": c.get("crafter"),
                       "crafters": [str(x)[:40] for x in (c.get("crafters") or [])][:8],
                       "cost": int(c.get("cost") or 0), "profit": int(c.get("profit") or 0)} for c in p.get("crafts", [])][:60]
            shopping = [{"item_id": int(m["item_id"]), "name": str(m.get("name") or "")[:80], "need": int(m["need"]),
                         "have": int(m.get("have") or 0), "buy": int(m["buy"]), "pay_up_to": m.get("pay_up_to"),
                         "source": m.get("source"), "est_cost": m.get("est_cost"),
                         "for": [{"recipe": str(f["recipe"])[:80], "crafts": int(f["crafts"]), "qty": int(f.get("qty") or 0)}
                                 for f in m.get("for", [])][:10],
                         "cart_keys": [str(k)[:24] for k in m.get("cart_keys", [])][:10],
                         "send_to": [str(x)[:40] for x in (m.get("send_to") or [])][:6],
                         "held_by": {str(k)[:40]: int(v) for k, v in (m.get("held_by") or {}).items()}} for m in p.get("shopping", [])][:120]
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
            raise ApiError(400, f"bad plan: {e}") from None
        try:
            plan = {"saved_at": now_ms(), "market_id": p.get("market_id"), "budget": int(p.get("budget") or 0),
                    "spend": int(p.get("spend") or 0), "profit": int(p.get("profit") or 0),
                    "crafts": crafts, "shopping": shopping}
        except (TypeError, ValueError) as e:
            raise ApiError(400, f"bad plan: {e}") from None
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"craft_plan": plan}), "craft plan")
        return self.craft_plan(s, q, b)

    def craft_plan_clear(self, s, q, b):
        s.repo.set_setting("craft_plan", None)
        s.repo.commit()
        return {"plan": None}

    def disenchant(self, s, q, b):
        try:
            roi = float(q.get("min_roi") or 0.10)
        except ValueError:
            raise ApiError(400, "min_roi must be a number") from None
        return s.disenchant_finder(self.market(s, q, True), min_roi=max(0.0, min(5.0, roi)))

    def upgrades(self, s, q, b):
        """Upgrades for you: AH items that beat what a character wears (gear/upgrades.py)."""
        from ..gear.upgrades import upgrades
        cid = _int(q, "character_id")
        m = q.get("market") or None
        if m and s.repo.get_market(m) is None:
            raise ApiError(404, f"unknown market {m}")
        slot = q.get("slot") or None
        from ..gear.rules import FILTER_SLOTS
        if slot and slot not in FILTER_SLOTS:
            raise ApiError(400, "slot must be one of: " + ", ".join(FILTER_SLOTS))
        out = upgrades(s, cid, m, neutral=q.get("neutral") == "1", slot=slot,
                       max_price=_int(q, "max_price"), discount_only=q.get("discount_only") == "1",
                       level_ahead=max(0, min(3, _int(q, "level_ahead", 0) or 0)))
        _buy_trust(s, (out or {}).get("rows") or [])
        _buy_trust(s, (out or {}).get("vary") or [])
        return out

    def upgrade_weights(self, s, q, b):
        """Save your stat weights for a class and spec ({class, spec, weights}); weights null = back to the defaults."""
        from ..gear.upgrades import save_weights
        d = _json(b)
        w = d.get("weights")
        if w is not None and not isinstance(w, dict):
            raise ApiError(400, "weights must be an object of stat -> number, or null")
        try:
            return save_weights(s.repo, str(d.get("class") or "").upper(), str(d.get("spec") or ""), w)
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def tracker_remove(self, s, q, b):
        """Take bought/crafted units off the Flip or Craft Tracker: used, disenchanted, given away..."""
        from ..flipping.tracker import REASONS
        d = _json(b)
        tracker = choice(d.get("tracker"), "tracker", ("flip", "craft"))
        reason = choice(d.get("reason"), "reason", tuple(REASONS))
        if tracker is None or reason is None:
            raise ApiError(400, f"tracker must be flip or craft, reason one of {', '.join(REASONS)}")
        item, qty = as_int(d.get("item_id"), "item_id"), as_int(d.get("quantity"), "quantity")
        if item is None or qty is None:
            raise ApiError(400, "item_id and quantity are required")
        if qty <= 0:
            raise ApiError(400, "quantity must be at least 1", "quantity")
        value = as_money(d.get("value"), "value")       # "got back" text the parser can't read was a 500
        note = str(d.get("note") or "")[:200] or None
        with self.write_lock:
            rid = s.add_tracker_removal(tracker, item, qty, reason, value, note, s.clock())
            s.repo.commit()
        return {"ok": True, "removal_id": rid}

    def tracker_undo(self, s, q, b, rid):
        with self.write_lock:
            n = s.undo_tracker_removal(int(rid))
            s.repo.commit()
        if not n:
            raise ApiError(404, "no such removal")
        return {"ok": True}

    def trainer_payback(self, s, q, b):
        """Trainer recipes you don't know yet: profit here and crafts to pay back the training fee (read-only)."""
        prof = str(q.get("profession") or "")[:40] or None
        return s.trainer_payback(self.market(s, q, True), prof)

    def recipe_names(self, s, q, b):
        """Recipe picker (Shopping List): id, name, profession of your characters' recipes. The page used
        the whole crafting evaluation (8 MB, up to a minute) just for this list."""
        return s.recipe_names()

    def leveling(self, s, q, b):
        try:
            cur = q.get("current")
            return s.leveling(self.market(s, q, True), _int(q, "character") or None, q.get("profession", ""),
                              _int(q, "target", 150), current=int(cur) if cur and cur.isdigit() else None,
                              known_only=q.get("known_only") == "1",
                              credit=q.get("credit") if q.get("credit") in ("none", "vendor", "ah", "de", "best") else "vendor",
                              exclude={int(x) for x in (q.get("exclude") or "").split(",") if x.strip().isdigit()},
                              objective=q.get("objective") if q.get("objective") in ("gold", "crafts", "balanced") else "gold")
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def set_bands(self, s, q, b, rid):
        """Your own skill colours for a recipe (when the game shows different ones): used by the planner
        instead of the database's, and filled into your recipe if a character knows it."""
        d = _json(b)
        rid_i = int(rid)
        # an unknown recipe id was accepted ({"ok": true}) and stored (TAB-APPC-015)
        if not s.recipe_exists(rid_i):
            raise ApiError(404, f"no recipe {rid_i} in the recipe database or your characters' recipes")
        if all(d.get(k) in (None, "") for k in ("orange", "yellow", "green", "grey")):
            # every field empty: your override goes, the recipe database's colours come back
            restored = self._user_write(s, lambda: s.clear_recipe_bands(rid_i), "skill colours")
            return {"ok": True, "reset": True, "bands": restored}
        for k in ("orange", "yellow", "green", "grey"):        # a missing or text field was a 500 (GB-114)
            if d.get(k) in (None, ""):
                raise bad(k, f"{k} is required (the skill where the recipe turns {k})")
        vals = [as_int(d[k], k, lo=0, hi=1000) for k in ("orange", "yellow", "green", "grey")]
        if not vals[0] <= vals[1] <= vals[2] <= vals[3]:
            raise ApiError(400, "bands must satisfy orange <= yellow <= green <= grey")
        # GB-098: the override and the recipe in ONE transaction
        self._user_write(s, lambda: s.set_recipe_bands(rid_i, vals), "skill colours")
        return {"ok": True, "bands": vals}

    def world(self, s, q, b):
        """Maps that have positions, and what can be farmed on each with its materials."""
        return s.world(_int(q, "map_id"), self.market(s, q, False) if q.get("market") else s.default_market(),
                       level_min=_int(q, "level_min"), level_max=_int(q, "level_max"),
                       include_unknown_level=q.get("unknown_level", "1") != "0", drops_only=q.get("drops_only") == "1")

    def route_active(self, s, q, b):
        b = _json(b) or {}
        if b.get("clear"):
            s.set_active_route(None)
        else:
            refs = []
            for part in b.get("refs") or []:
                kind, _, ref = str(part).partition(":")
                if kind in ("npc", "object", "node") and ref.isdigit():
                    refs.append((kind, int(ref)))
            if _int(b, "map_id") is None or not refs:
                raise ApiError(400, "map_id and refs are required")

            def f(k):
                try:
                    return float(b[k]) if b.get(k) not in (None, "") else None
                except (TypeError, ValueError):
                    return None
            try:
                s.set_active_route({"map_id": int(b["map_id"]), "refs": refs, "name": b.get("name"),
                                    "w": f("w"), "h": f("h"), "speed": f("speed")})
            except ValueError as e:
                raise ApiError(400, str(e)) from None
        if App.datafile_worker:
            App.datafile_worker.trigger()
        return {"active": s.active_route()}

    def route_plan(self, s, q, b):
        map_id = _int(q, "map_id")
        refs = []
        for part in q.get("refs", "").split(","):
            kind, _, ref = part.partition(":")
            if kind in ("npc", "object", "node") and ref.isdigit():
                refs.append((kind, int(ref)))
        if map_id is None or not refs:
            raise ApiError(400, "map_id and refs are required")

        def num(k):
            v = q.get(k)
            if v in (None, ""):
                return None
            try:
                f = float(v)
            except ValueError:
                raise ApiError(400, f"{k} must be a number") from None
            if not 0 < f < 1_000_000:
                raise ApiError(400, f"{k} out of range")
            return f
        return s.farm_route(self.market(s, q, False) if q.get("market") else s.default_market(), map_id, refs,
                            w=num("w"), h=num("h"), speed=num("speed"), gather_s=num("gather_s"), kill_s=num("kill_s"))

    def manual_tx(self, s, q, b):
        d = _json(b)
        try:
            amount = as_money(d.get("amount"), "amount", allow_negative=True, required=True)
            category = as_str(d.get("category"), "category", default="adjustment", max_len=40)
            amount = ledger.manual_amount(category, amount)      # the sign follows the category (TAB-APPC-006)
            tx = ledger.TxIn(_int(d, "character_id"), as_int(d.get("occurred_at") or None, "occurred_at", default=self.clock()),
                             amount, category, "manual",
                             as_str(d.get("ref") or None, "ref", max_len=200) or f"manual:{now_ms()}", 1.0,
                             _int(d, "item_id"), _int(d, "quantity"))
            if tx.character_id is not None and not s.character_exists(tx.character_id):
                raise bad("character_id", "unknown character")
            with self.write_lock:
                res = ledger.record(s.repo, tx)
                s.repo.commit()
        except (KeyError, ValueError) as e:
            raise ApiError(400, str(e)) from None
        return {"result": res, "amount": amount}

    def delete_manual_tx(self, s, q, b, tid):
        """Remove a manual ledger entry made by mistake (TAB-APPC-006). Imported rows can't be removed here."""
        if not self._user_write(s, lambda: ledger.delete_manual(s.repo, int(tid)), "ledger entry removal"):
            raise ApiError(404, "no manual ledger entry with that id")
        return {"ok": True}

    def add_position(self, s, q, b):
        d = _json(b)
        try:
            vals = (_int(d, "character_id"), as_str(d["market_id"], "market_id"), str(d["item_key"]),
                    as_int(d["quantity"], "quantity"), as_money(d["unit_cost"], "unit_cost"),
                    as_int(d.get("acquired_at") or None, "acquired_at", default=self.clock()), "manual")
            if vals[4] is None:
                raise bad("unit_cost", "unit_cost is required")
            if vals[3] is None:
                raise bad("quantity", "quantity is required")
        except (KeyError, ValueError) as e:
            raise ApiError(400, f"invalid position: {e}") from None
        if s.repo.get_market(vals[1]) is None or vals[3] <= 0:
            raise ApiError(400, "unknown market or bad quantity")
        with self.write_lock:
            s.add_position(vals)
            s.repo.commit()
        return {"ok": True}

    CLOSE_STATUS = ("sold", "written_off")

    def close_position(self, s, q, b, pid):
        """Close (part of) an open position: sold at a unit price, or written off (realised result
        recorded on the closed row). unit_sale is what you got per unit; with sold_via "ah" it's the
        AH price and the house's AH cut comes off (rounded down per unit: never more than you got).
        A partial close splits the position: the closed units become their own row."""
        d = _json(b)
        pos = s.position(int(pid))
        if pos is None:
            raise ApiError(404, "no such position")
        if pos["status"] != "open":
            raise ApiError(409, "that position is already closed")
        status = d.get("status") or "sold"
        if status not in self.CLOSE_STATUS:
            raise ApiError(400, "status must be sold or written_off")
        qty = d.get("quantity")
        try:
            qty = pos["quantity"] if qty in (None, "") else int(qty)
        except (TypeError, ValueError):
            raise ApiError(400, "quantity must be a whole number") from None
        if not 1 <= qty <= pos["quantity"]:
            raise ApiError(400, f"quantity must be 1-{pos['quantity']}")
        unit = 0
        if status == "sold":
            try:
                raw = d["unit_sale"]
                unit = int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else parse_money(str(raw))
            except (KeyError, ValueError, TypeError):
                raise ApiError(400, "unit_sale: the price you sold at per unit, e.g. 1g 20s", "unit_sale") from None
            if unit > SQLITE_MAX:
                raise ApiError(400, "unit_sale is out of range", "unit_sale")
            if unit < 0:
                raise ApiError(400, "unit_sale can't be negative")
            via = d.get("sold_via") or "ah"
            if via not in ("ah", "net"):
                raise ApiError(400, "sold_via must be ah (AH price, cut taken off) or net (what you received)")
            if via == "ah" and unit:
                from ..fees import ah_cut
                from ..config import FEES
                unit -= ah_cut(unit, s.house_type(pos["market_id"]), FEES)[0]
        closed_at = _int(d, "closed_at") or self.clock()
        if closed_at < pos["acquired_at"]:
            raise ApiError(400, "closed_at is before the position was acquired")

        closed_id = self._user_write(s, lambda: s.close_position(pos, qty, status, closed_at, unit), "position close")
        return {"ok": True, "position_id": closed_id, "unit_sale": unit,
                "realized": (unit - pos["unit_cost"]) * qty}

    def delete_position(self, s, q, b, pid):
        """Remove a position entered by mistake (open or closed). Closing is for real sales."""
        if s.position(int(pid)) is None:
            raise ApiError(404, "no such position")
        self._user_write(s, lambda: s.delete_position(int(pid)), "position removal")
        return {"ok": True}

    def watchlist(self, s, q, b):
        out = []
        for w in s.watchlist_rows():
            pv = s.h.live_price(w["market_id"], w["item_key"], self.clock())
            out.append({**w, "value": pv.value, "live": pv.is_live, "observed_at": pv.observed_at,
                        "name": s.names([w["item_key"]]).get(w["item_key"])})
        return out

    def add_watch(self, s, q, b):
        d = _json(b)
        if s.repo.get_market(str(d.get("market_id") or "")) is None:
            raise ApiError(400, "unknown market")
        key = _item_key({"item": str(d.get("item_key") or "").strip()}, "item_key")   # "garbage!!" was accepted
        if len(key) > 64:
            raise ApiError(400, "item_key is required", "item_key")
        with self.write_lock:
            s.add_watch(d["market_id"], key, self.clock())
            s.repo.commit()
        self._game_file_soon()
        return {"ok": True}

    @staticmethod
    def _game_file_soon():
        """A setting or list the game uses changed: rebuild the data file on the writer's next cycle (TAB-PAR-002)."""
        if App.datafile_worker:
            App.datafile_worker.trigger()

    def del_watch(self, s, q, b):
        """Stop watching an item at one market (GI-096: there was no way to remove one)."""
        d = _json(b)
        mk, key = str(d.get("market_id") or ""), str(d.get("item_key") or "")
        if not mk or not key:
            raise ApiError(400, "market_id and item_key are required")
        n = self._user_write(s, lambda: s.delete_watch(mk, key), "watchlist change")
        if not n:
            raise ApiError(404, "that item isn't on your watchlist")
        self._game_file_soon()
        return {"ok": True}

    def add_alert(self, s, q, b):
        d = _json(b)
        try:
            direction = d.get("direction")
            if direction in ("below", "above"):
                thr = parse_money(d["threshold"])
            elif direction == "pct_under_median":
                pv = float(str(d["threshold"]).strip().rstrip("%").strip())   # "12.5%" isn't a raw int() error
                if not math.isfinite(pv) or not 1 <= pv <= 95:
                    raise ValueError("percent under the median must be 1-95")
                thr = round(pv)
                if not 1 <= thr <= 95:
                    raise ValueError("percent under the median must be 1-95")
            elif direction == "supply_below":
                t = str(d["threshold"]).strip()
                if not t.isdigit():
                    raise ValueError("number listed: enter a whole number of units, e.g. 5")
                thr = int(t)
            else:
                raise ValueError("direction must be below, above, pct_under_median or supply_below")
            if thr <= 0 or thr > SQLITE_MAX or s.repo.get_market(as_str(d["market_id"], "market_id")) is None:
                raise ValueError("threshold must be > 0 and the market must exist")
            key = _item_key({"item": d.get("item_key")}, "item_key")    # "" was accepted (APP-009)
        except (KeyError, ValueError, TypeError) as e:
            raise ApiError(400, str(e), getattr(e, "field", None)) from None
        with self.write_lock:
            s.add_price_alert(d["market_id"], key, direction, thr, self.clock())
            s.repo.commit()
        return {"ok": True}

    def del_alert(self, s, q, b, aid):
        with self.write_lock:
            s.delete_price_alert(int(aid))
            s.repo.commit()
        return {"ok": True}

    SETTINGS = {"ruleset": ("pvp", "normal", "rp", "rppvp"), "default_market": None, "user_costs": None,
                "capital": None, "reserve": None, "llm": None, "flip.short_history": (True, False),
                "flip_strategy": tuple(STRATEGIES),     # the Flipping page's choice: deal alerts and the briefing follow it (GB-122)
                "privacy.cloud_llm": (True, False, None),
                "markets.per_realm": (True, False),      # per-realm markets (markets.py): off until C-22
                # "Use my disenchant rates" (Settings; disenchanting/rates.py): None = on; and from how many
                # disenchants per band your rates are used alone (blended below)
                "de.my_rates": (True, False, None), "de.min_n": None,
                # the opportunity layer's preferences (docs/OPPORTUNITY_LAYER.md); None = the default
                "opp.risk": ("bold", "balanced", "cautious", None),
                "opp.objective": ("gold_per_day", "capital", "time", None),
                "opp.max_trade_share": None, "opp.max_days": None, "opp.min_conf": None,
                # confidence calibration from your own trades (services/calibration.py); None/False = off
                "opp.calibrate": (True, False, None),
                # third-party sales (sources/external_sales.py, docs/EXTERNAL_SALES.md): each source off by default;
                # demand.external None/True = use them as evidence once a source is on; tsm.realm_slug "" = region only
                "external_sales.umbral": (True, False), "external_sales.tsm": (True, False),
                "tsm.realm_slug": None, "demand.external": (True, False, None),
                # the sales-rate fusion in SHADOW mode (services/fusion_shadow.py, docs/SALES_FUSION.md): on = the
                # item page's and the item signals' demand carry a separate `fused` key; no number reads it
                "demand.fusion_shadow": (True, False, None)}
    # GB-160: default_market (read by every page without ?market=) and markets.per_realm (read by the
    # importer and the data file) have no dashboard control on purpose: the market picker remembers your
    # choice per browser, and per-realm filing waits for in-client check C-22. Both are API-only.

    def get_settings(self, s, q, b):
        return {k: s.repo.get_setting(k) for k in self.SETTINGS}

    def set_settings(self, s, q, b):
        """Validate every key first, then write them all in one transaction: an invalid key or value
        changes nothing (GI-077). A busy database is retried, not a lost edit (GI-017)."""
        d = _json(b)
        clean: dict = {}
        for k, v in d.items():
            if k not in self.SETTINGS:
                raise ApiError(400, f"unknown setting {k}")
            allowed = self.SETTINGS[k]
            if allowed and v not in allowed:
                raise ApiError(400, f"{k} must be one of {allowed}")
            if k == "default_market" and v is not None and (not isinstance(v, str) or (v and s.repo.get_market(v) is None)):
                raise ApiError(400, "unknown market")
            if k == "user_costs":
                if v is not None and not isinstance(v, dict):
                    raise ApiError(400, "user_costs must be an object {item_id: price}")
                try:
                    v = {str(int(i)): parse_money(c) for i, c in (v or {}).items()}
                except (TypeError, ValueError) as e:
                    raise ApiError(400, f"user_costs: {e}") from None
                if any(c is not None and (not isinstance(c, int) or c < 0) for c in v.values()):
                    raise ApiError(400, "user_costs: prices must be zero or more")
            if k in ("capital", "reserve") and v is not None:
                # the Flipping page's capital planner reads and saves these (GB-160); at least a sane amount
                if not isinstance(v, (int, str)) or isinstance(v, bool):
                    raise ApiError(400, f"{k} must be an amount")
                try:
                    v = v if isinstance(v, int) else parse_money(v)
                except (TypeError, ValueError) as e:
                    raise ApiError(400, f"{k}: {e}") from None
                if v is None or v < 0:
                    raise ApiError(400, f"{k} must be zero or more")
            if k in ("opp.max_trade_share", "opp.max_days", "opp.min_conf") and v is not None:
                lo, hi = {"opp.max_trade_share": (0.0001, 1), "opp.max_days": (0.01, 365), "opp.min_conf": (0, 1)}[k]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                    raise ApiError(400, f"{k} must be a number {lo}-{hi}")
            if k == "tsm.realm_slug":
                from ..sources.external_sales import valid_slug
                v = "" if v is None else (v.strip().lower() if isinstance(v, str) else v)
                if not valid_slug(v):
                    raise ApiError(400, "tsm.realm_slug must be TSM's realm slug (lower-case letters, digits and "
                                        "dashes, up to 64) or empty for the region file only")
            if k == "de.min_n" and v is not None:
                from ..disenchanting.rates import MIN_N_RANGE
                if isinstance(v, bool) or not isinstance(v, int) or not MIN_N_RANGE[0] <= v <= MIN_N_RANGE[1]:
                    raise ApiError(400, f"de.min_n must be a whole number {MIN_N_RANGE[0]}-{MIN_N_RANGE[1]}")
            if k == "llm":
                if not isinstance(v, dict) or v.get("provider") not in ("none", "ollama", "anthropic", "openai"):
                    raise ApiError(400, "llm.provider must be none|ollama|anthropic|openai")
                if any(x in v for x in ("api_key", "key", "secret")):
                    raise ApiError(400, "API keys belong in settings.env, not in the database")
                url = str(v.get("url") or "")
                if url and not re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", url):
                    raise ApiError(400, "Ollama URL must be a local http://localhost:<port> address")
                v = {"provider": v["provider"], "model": (str(v.get("model") or "").strip() or None),
                     **({"url": url} if url else {})}
            clean[k] = v
        if clean:
            self._user_write(s, lambda: set_settings_atomic(s.repo, clean), "settings change")
            if any(k.startswith("de.") for k in clean):       # disenchant rates: the cached tooltips use them
                from ..services.itemtip import _forget_all
                _forget_all()
            from ..companion.datafile import GAME_SETTINGS
            if any(k in GAME_SETTINGS for k in clean):
                self._game_file_soon()
            if any(k.startswith(("external_sales.", "tsm.")) and clean[k] for k in clean) \
                    and App.external_sales_worker is not None:
                App.external_sales_worker.trigger()      # a source turned on: download now, on the worker's thread
        return self.get_settings(s, q, b)

    def _user_write(self, s, fn, what: str):
        """A user's save: retried with backoff while the database is busy, under the API write lock
        (held per attempt only). 503 with a clear "NOT saved" message if it never gets a turn."""
        try:
            return user_write(s.repo, fn, what=what, lock=self.write_lock)
        except WriteBusy as e:
            raise ApiError(503, str(e)) from None

    def import_sv(self, s, q, b):
        if not b:
            raise ApiError(400, "empty body")
        with self.write_lock:
            try:
                rep = import_export(s.repo, b)             # one transaction: rolled back if anything fails
            except Exception as e:  # noqa: BLE001 - nothing was stored; say why
                raise ApiError(400, f"import failed: {e}") from None
        from ..companion.importer import refresh_after_import
        from ..writer import after_commit
        # the rollups after the commit: on the post-commit job thread in the app (the save returns at once
        # and the write lock isn't held for them), inline otherwise
        after_commit("rollups after import", lambda r: refresh_after_import(r, rep, s if r is s.repo else None),
                     s.repo, raise_inline=True)
        from ..alerts import evaluate_soon
        evaluate_soon(s.repo.path, "addon import")      # your scan and auctions: deals and undercuts now
        return rep.__dict__

    def db_compact_status(self, s, q, b):
        """Database size, empty space, statistics and the last compact (Settings → Compact database)."""
        import shutil
        from ..maintenance import _has_stats, db_stats
        st = db_stats(s.repo)
        free = shutil.disk_usage(Path(s.repo.path).resolve().parent).free if s.repo.path != ":memory:" else None
        return {**st, "old_index": s.repo.observation_index_is_old(), "has_stats": _has_stats(s.repo),
                "analyzed_at": s.repo.get_setting("db.analyzed_at"),
                "need_free_mb": round(st["size_mb"] * 1.2), "disk_free_mb": free // 1_000_000 if free is not None else None,
                "requested": bool(s.repo.get_setting("db.compact_requested")),
                "workers_paused": WRITER.paused() == "compact",
                "result": s.repo.get_setting("db.compact_result")}

    def db_compact_start(self, s, q, b):
        if App.maintenance_worker is None:
            # only the maintenance worker compacts (and clears the request): without it the request would
            # sit forever, "Compacting…" would never end and automatic updates would wait on it (TAB-APPA-011)
            raise ApiError(409, "maintenance is turned off (GOLDINTEL_MAINTENANCE=0): compacting runs only with it on")
        with self.write_lock:
            s.repo.set_setting("db.compact_requested", True)
            s.repo.commit()
        App.maintenance_worker.trigger()
        return self.db_compact_status(s, q, b)

    # ── database health (D6) ───────────────────────────────────────────────────────────────────────
    def db_health(self, s, q, b):
        """Settings → Database: size, free space, WAL, statistics, integrity, slow queries, plan check, archive and
        advice (db/health.report). ?full=1 adds per-table and per-index sizes (reads the whole file)."""
        return self._health_report(s, full=q.get("full") == "1")

    @staticmethod
    def _health_report(s, full: bool = False) -> dict:
        from ..db import archive
        path = s.repo.path
        on_disk = path != ":memory:" and not str(path).startswith("file:")
        return _dbhealth.report(s.repo, full=full, archive=archive.status(path) if on_disk else None)

    def db_health_do(self, s, q, b):
        """Body {"do": "checkpoint", "analyze" or "integrity"}: fold the WAL into the database (TRUNCATE), refresh
        the query statistics, or start a full integrity check in the background (result: GET's "integrity").
        Answers {"do", "result", "health": the report}."""
        what = choice((_json(b) or {}).get("do"), "do", ("checkpoint", "analyze", "integrity"))
        if what is None:
            raise bad("do", "do must be one of: checkpoint, analyze, integrity")
        out: dict = {"do": what}
        if s.repo.conn.in_transaction:
            s.repo.conn.commit()
        if what == "checkpoint":
            out["result"] = _dbhealth.checkpoint(s.repo, truncate=True)
        elif what == "analyze":
            from ..maintenance import analyze
            with self.write_lock:
                out["result"] = {"seconds": analyze(s.repo)}
                s.repo.set_setting("db.analyzed_at", int(time.time() * 1000))
        else:
            out["result"] = {"started": self._start_integrity(App.db_path or s.repo.path)}
        return {**out, "health": self._health_report(s)}

    @staticmethod
    def _start_integrity(db_path: str) -> bool:
        """The full integrity check on a connection of its own, in the background (one at a time)."""
        with App._active_lock:
            if _dbhealth.INTEGRITY_RUNNING:
                return False
            _dbhealth.INTEGRITY_RUNNING.append(1)

        def run() -> None:
            try:
                repo = SQLiteRepository(db_path)
                try:
                    with _dbhealth.where("integrity check"):
                        _dbhealth.run_integrity(repo)
                finally:
                    repo.close()
            except Exception as e:  # noqa: BLE001
                log.warning("integrity check: %s", e)
            finally:
                _dbhealth.INTEGRITY_RUNNING.clear()
        threading.Thread(target=run, name="goldintel-integrity", daemon=True).start()
        return True

    def import_obs(self, s, q, b):
        fmt = q.get("format", "csv")
        if fmt not in ("csv", "json", "blizzard_api", "ahfyi"):
            raise ApiError(400, "format must be csv|json|blizzard_api|ahfyi")
        market = self.market(s, q, True)
        source = {"csv": "csv", "json": "json", "blizzard_api": "blizzard_api", "ahfyi": "ahfyi"}[fmt]
        # a hand-made CSV/JSON file is a partial (targeted) batch unless you say it is a complete scan of the house
        # (complete=1): a few rows never become the house's full snapshot or "latest full scan" (TAB-APPA-005)
        kw: dict = {}
        if fmt in ("csv", "json"):
            full = q.get("complete") in ("1", "true")
            kw = {"complete": full, "scope": "all" if full else "item-list"}
        with self.write_lock:
            try:
                res = IngestService(s.repo, self.clock).import_bytes(source, b, market_id=market,
                                                                     observed_at=_int(q, "observed_at"), **kw)
            except ValueError as e:
                raise ApiError(400, str(e)) from None
        ids = [res.batch_id] if res.batch_id else []
        if ids:
            from ..writer import after_commit
            after_commit(f"rollups of batch {ids[0]}", lambda r: (s if r is s.repo else Services(r, self.clock)).refresh_rollups(
                batch_ids=ids), s.repo, raise_inline=True)
        return {**res.__dict__, "rejections": [r.__dict__ for r in res.rejections[:200]]}

    backfill_worker = None
    everloot_worker = None
    shared_sales_worker: Any = None
    external_sales_worker: Any = None
    hub_worker = None
    datafile_worker = None
    maintenance_worker = None
    _ai_briefings: dict = {}
    autowatcher = None
    update_checker = None
    guide_worker = None
    db_path = None
    last_request_at = 0.0          # time.time() of the last dashboard request (automatic updates wait for idle)

    remote = None

    def privacy_status(self, s, q, b):
        """What leaves this computer and the switches for it (GI-086; docs/PRIVACY.md)."""
        from ..privacy import CLOUD_LLM_DISCLOSURE, backups_with_names, cloud_llm_allowed, stored_names_count
        return {"cloud_llm_allowed": cloud_llm_allowed(s.repo),
                "cloud_llm_forced_off": os.environ.get("GOLDINTEL_NO_CLOUD_LLM") == "1",
                "disclosure": CLOUD_LLM_DISCLOSURE, "stored_player_names": stored_names_count(s.repo),
                "backups_with_names": backups_with_names(s.repo)}

    def privacy_purge_names(self, s, q, b):
        """Replace other players' names kept by older versions (auction mail) with keyed hashes (GB-109).
        {"purge_backups": true, "confirm": true} also deletes the backups made before now, which still hold
        the names."""
        from ..privacy import purge_counterparty_names
        d = _json(b) if b else {}
        purge_backups = bool(d.get("purge_backups"))
        if purge_backups and d.get("confirm") is not True:
            raise ApiError(400, "deleting backups needs confirm: true")
        n = self._user_write(s, lambda: purge_counterparty_names(s.repo, purge_backups=purge_backups),
                             "forget player names")
        return {**self.privacy_status(s, q, b), "purged": n, "backups_deleted": purge_backups}

    def remote_toggle(self, s, q, b):
        if App.remote is None:
            raise ApiError(409, "remote view isn't available in this mode")
        d = _json(b)
        try:
            with self.write_lock:
                if d.get("new_pin"):
                    return App.remote.new_pin(s.repo)
                return App.remote.enable(s.repo, bool(d.get("enabled")))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def briefing(self, s, q, b):
        out = s.briefing(self.market(s, q, True))
        if q.get("ai") != "1":
            return out
        from ..advisor.advisor import SYSTEM_PROMPT, render_amounts, tool_numbers
        from ..advisor.providers import provider_from_settings
        try:
            prov = provider_from_settings(s.repo)
        except RuntimeError as e:          # a cloud model picked without its key: the rule-based briefing stays
            return {**out, "ai_note": f"AI model unavailable ({e}); showing the rule-based briefing."}
        if prov is None:
            return {**out, "ai_note": "No AI model configured (Settings → AI model)."}
        key = (getattr(prov, "model", ""), json.dumps(out["facts"], sort_keys=True, default=str))
        hit = App._ai_briefings.get(key)
        if hit and time.monotonic() - hit[0] < 3600:        # same facts: same briefing (the model takes ~a minute)
            return {**out, **hit[1], "ai_cached": True}
        try:
            turn = prov.complete(SYSTEM_PROMPT, [{"role": "user", "content":
                "Write a short, friendly market briefing (4-6 bullet points) for a WoW: Forever gold maker from these facts "
                "only. Money values are copper.\n" + json.dumps(out["facts"], default=str)}], [])
            text, unverified = render_amounts(turn.text, tool_numbers([out["facts"]]))
            App._ai_briefings[key] = (time.monotonic(), {"ai_text": text, "ai_unverified": unverified})
            while len(App._ai_briefings) > 20:
                App._ai_briefings.pop(next(iter(App._ai_briefings)))
            return {**out, "ai_text": text, "ai_unverified": unverified}
        except Exception as e:  # noqa: BLE001 - the rule-based briefing is always there
            return {**out, "ai_note": f"AI model unavailable ({e}); showing the rule-based briefing."}

    def deals(self, s, q, b):
        # every unseen deal, not just those in the newest 200 (the badge was capped by the window, GB-116)
        out = s.deal_alerts(self.DEALS_SHOWN)
        # the dashboard polls this while open: it is the record of when you looked, for Missed deals (services/missed.py;
        # coalesced to one entry per 10 minutes, a volatile setting that no kept result depends on)
        # Never wait for the write lock here: it also waits for background writers (imports, pre-builds), and this
        # poll feeds the Trading Desk, which timed out behind them (0.26.0). The coalescing check needs no lock;
        # a busy lock just skips this visit (the next poll, a minute later, records it).
        try:
            from ..services.missed import record_visit, visit_due
            now = s.clock()
            if visit_due(s.repo, now) and self.write_lock.acquire(timeout=0.05):
                try:
                    record_visit(s.repo, now)
                finally:
                    self.write_lock.release()
        except Exception as e:  # noqa: BLE001 - a visit not recorded never breaks the alerts
            log.warning("missed deals: visit not recorded: %s", e)
        return {**out, "event_flags": _event_flags(s)}

    DEALS_SHOWN = 200

    def _block(self, q: dict) -> int:
        blk = _int(q, "block", 6) or 6
        if blk <= 0 or 24 % blk:
            raise bad("block", "block must divide 24 (1, 2, 3, 4, 6, 8, 12 or 24)")
        return blk

    def weekly_patterns(self, s, q, b):
        """Recurring day-of-week / hour-of-week price patterns at a house, after the AH cut (docs/WEEKLY_PATTERNS.md)."""
        from ..services.patterns import house_weekly_patterns
        return house_weekly_patterns(s, self.market(s, q, True), weeks=max(1, min(52, _int(q, "weeks", 12) or 12)),
                                     top=max(1, min(100, _int(q, "top", 20) or 20)), block_hours=self._block(q),
                                     **self._tz_args(q))

    def item_weekly(self, s, q, b, key):
        """One item's weekly price profile (docs/WEEKLY_PATTERNS.md)."""
        from ..services.patterns import item_weekly_profile
        return item_weekly_profile(s, self.market(s, q, True), key, weeks=max(1, min(52, _int(q, "weeks", 12) or 12)),
                                   block_hours=self._block(q), **self._tz_args(q))

    @staticmethod
    def _csv_ints(q: dict, k: str) -> list[int] | None:
        raw = (q.get(k) or "").strip()
        if not raw:
            return None
        try:
            return [int(x) for x in raw.split(",") if x.strip()]
        except ValueError:
            raise bad(k, f"{k} must be a comma-separated list of ids") from None

    def alt_opportunities(self, s, q, b):
        """Gold you hold but aren't using: mats an alt can craft, stock on the wrong house, idle stock
        (services/alts.py; docs/ALT_OPPORTUNITIES.md). Read-only."""
        from ..services.alts import KINDS, alt_opportunities
        kinds = tuple(k for k in (q.get("kinds") or "").split(",") if k) or KINDS
        if any(k not in KINDS for k in kinds):
            raise bad("kinds", "kinds must be among " + ", ".join(KINDS))
        return alt_opportunities(s, kinds=kinds, character_ids=self._csv_ints(q, "characters"),
                                 limit=max(1, min(500, _int(q, "limit", 100) or 100)))

    def session_plan(self, s, q, b):
        """An ordered checklist for one play session within your minutes and gold (services/session_plan.py;
        docs/SESSION_PLANNER.md). Read-only; you do every step yourself, one press per AH action."""
        from ..services.session_plan import session_plan
        try:
            minutes = float(q.get("minutes") or "")
        except ValueError:
            raise bad("minutes", "minutes is required (1-600)") from None
        if not 1 <= minutes <= 600:
            raise bad("minutes", "minutes must be 1-600")
        # the same validated preferences as Best actions (a bad one is a 400, never a plan quietly without them)
        prefs = {k: v for k, v in self._opp_prefs(q).items() if k != "capital"}
        gold, slots = _int(q, "gold"), _int(q, "bag_slots")
        if (gold is not None and gold < 0) or (slots is not None and slots < 0):
            raise bad("gold", "gold and bag_slots can't be negative")
        try:
            return session_plan(s, minutes=minutes, gold=gold, bag_slots=slots,
                                characters=self._csv_ints(q, "characters"), market_id=self.market(s, q, True),
                                allow_untimed=q.get("allow_untimed") in ("1", "true"), **prefs)
        except ValueError as e:
            raise bad("session-plan", str(e)) from None

    def missed_deals(self, s, q, b):
        """Deals that came and went while you weren't looking (docs/MISSED_DEALS.md). Never replays in a request."""
        from ..services.missed import missed_deals
        return missed_deals(s, self.market(s, q, True), days=max(1, min(30, _int(q, "days", 7) or 7)))

    def deals_seen(self, s, q, b):
        """Mark seen the deals the Alerts page showed (`keys`), never older ones it didn't (GB-116 /
        APP-016). Without `keys` (an older page): the newest DEALS_SHOWN, which is what it showed."""
        d = _json(b) or {}
        keys = d.get("keys")
        if keys is not None and (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)):
            raise bad("keys", "keys must be a list of deal keys")
        with self.write_lock:
            s.mark_deals_seen(keys, self.clock, self.DEALS_SHOWN)
            s.repo.commit()
        return {"ok": True}

    def save_alert_settings(self, s, q, b):
        from ..alerts import DEFAULTS, settings
        d = _json(b)
        cur = settings(s.repo)
        for k in ("enabled", "mac", "discord", "buy_signals", "vendor_flips", "price_alerts", "undercuts"):
            if k in d:
                cur[k] = as_bool(d[k], k)                 # bool("no") was True (GB-114)
        if "min_profit" in d:
            # 400 naming the field for "zz" (was a 500); "0" is a valid amount, not "use the default"
            v = as_money(d["min_profit"], "min_profit")
            cur["min_profit"] = DEFAULTS["min_profit"] if v is None else v
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"alerts": cur}), "alert settings")
        return cur

    def test_notify(self, s, q, b):
        from ..alerts import notify
        self._user_write(s, lambda: s.add_test_deal(self.clock()), "test alert")   # GB-098: under the write lock, retried
        failed: list[str] = []
        sent = notify(s.repo, [{"alert_key": "test", "title": "Test alert",
                                "detail": "Notifications from Gold Intel are working."}], failed=failed)
        return {"sent": sent, "failed": failed}

    def shopping(self, s, q, b):
        wants = []
        for part in (q.get("items") or "").split(","):
            rid, _, n = part.partition(":")
            if rid.isdigit() and n.isdigit() and 0 < int(n) <= 10000:
                wants.append((int(rid), int(n)))
        if not wants:
            raise ApiError(400, "items=recipeId:count,... is required")
        return s.shopping_list(self.market(s, q, True), wants[:50], character_id=_int(q, "character"),
                               craft_intermediates=q.get("craft", "1") != "0", use_held=q.get("held", "1") != "0")

    def guide_check(self, s, q, b):
        try:
            return s.guide_check(self.market(s, q, False) if q.get("market") else s.default_market(), q.get("id", ""))
        except ValueError as e:
            raise ApiError(404, str(e)) from None

    def guide_state(self, s, q, b):
        d = _json(b)
        gph = as_money(d.get("user_gph"), "user_gph")          # "zz" was a 500 (GB-114)
        state = choice(d.get("state"), "state", ("new", "saved", "tried", "hidden"))
        status = choice(d.get("status"), "status", ("active", "caution", "exploit_banned", "nerfed", "unreviewed"))
        notes = as_str(d.get("notes"), "notes", max_len=100_000)
        try:
            with self.write_lock:
                return s.set_guide_state(str(d.get("guide_id", "")), state=state, notes=notes,
                                         user_gph=gph, status=status)
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def guide_link(self, s, q, b):
        d = _json(b)
        try:
            with self.write_lock:
                return s.add_guide_link(str(d.get("url", "")), d.get("title"), d.get("category"))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def guide_follow(self, s, q, b):
        from ..guides.service import follow_channel
        from ..sources.http import HttpClient, HttpError
        d = _json(b)
        if "source_key" in d:                       # follow / unfollow an existing source
            with self.write_lock:
                s.follow_guide_source(str(d["source_key"]), bool(d.get("follow")))
                s.repo.commit()
            if d.get("follow") and App.guide_worker:
                App.guide_worker.trigger()
            return {"ok": True}
        try:       # the network lookup runs outside the write lock; only the INSERT takes it (GI-018)
            src = follow_channel(s.repo, HttpClient(timeout=20, retries=1), str(d.get("url", "")), lock=self.write_lock)
        except (ValueError, HttpError, OSError) as e:
            raise ApiError(400, f"couldn't follow that channel: {e}") from None
        if App.guide_worker:
            App.guide_worker.trigger()
        return src

    def guide_refresh(self, s, q, b):
        if App.guide_worker is None:
            raise ApiError(409, "guide feed is disabled (GOLDINTEL_GUIDES_FEED=0)")
        App.guide_worker.trigger()
        return {"ok": True}

    def save_secret(self, s, q, b):
        from .. import secrets_store
        d = _json(b)
        try:
            out = secrets_store.save(str(d.get("name", "")), d.get("value"))
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        except RuntimeError as e:
            raise ApiError(500, str(e)) from None
        started = False
        if App.db_path and str(d.get("name", "")).startswith("BLIZZARD_"):
            started = _sync.start_background_sync(App.db_path) is not None
        return {"saved": out, "blizzard_sync_started": started}

    def get_post_rules(self, s, q, b):
        from .. import posting
        rules = posting.load(s.repo)
        names = s.names(list(rules["items"]))
        from ..market import durations
        return {"rules": rules, "classes": {str(k): v for k, v in posting.CLASSES.items()}, "defaults": posting.DEFAULT,
                "item_names": names, "durations": durations.table(s.repo)}

    def set_post_rules(self, s, q, b):
        from .. import posting
        try:
            rules = posting.validate(_json(b))
        except (ValueError, TypeError, AttributeError, OverflowError) as e:      # a list where an object goes (GB-114)
            raise ApiError(400, str(e)) from None
        with self.write_lock:
            s.repo.set_setting(posting.SETTING, rules)
            s.repo.commit()
        return {"ok": True, "rules": rules}

    def set_sniper(self, s, q, b):
        from .. import posting
        try:
            v = posting.sniper_validate(_json(b), self.clock())
        except (ValueError, TypeError, OverflowError) as e:                     # "inf" (GB-114)
            raise ApiError(400, str(e)) from None
        with self.write_lock:
            s.repo.set_setting(posting.SNIPER_SETTING, v)
            s.repo.commit()
        return {"ok": True, "settings": v}

    def add_event(self, s, q, b):
        import datetime
        from ..eventplaybook import load as load_playbooks
        from ..events import CATEGORIES
        d = _json(b)
        try:
            # friendly messages, never the parser's text or the name "None" (TAB-APPA-013)
            name = d.get("name")
            name = name.strip()[:120] if isinstance(name, str) else ""
            if not name:
                raise ValueError("give the event a name")
            date_s = d.get("date")
            if not isinstance(date_s, str) or not date_s.strip():
                raise ValueError("pick a date")
            try:
                day = datetime.date.fromisoformat(date_s.strip()).toordinal() - datetime.date(1970, 1, 1).toordinal()
            except ValueError:
                raise ValueError("the date must look like 2026-12-20") from None
            # no categories sent: the raid default; an empty list is the user's (unticked every box), refused
            raw = d.get("categories")
            if raw is None:
                raw = ["raid_consumables", "consumable_mats"]
            if not isinstance(raw, list):
                raise ValueError("categories must be a list")
            cats = [c for c in raw if isinstance(c, str) and c in CATEGORIES]
            if not cats:
                raise ValueError("pick at least one category")
            note = as_str(d.get("note") or None, "note", max_len=10_000)
            # which playbooks (data/event_playbook.json) the event uses: raid_general by default for raids
            pbs = d.get("playbooks")
            if pbs is not None:
                known = load_playbooks()["playbooks"]
                if not isinstance(pbs, list) or not all(isinstance(k, str) and k in known for k in pbs):
                    raise ValueError(f"playbooks must be a list of: {', '.join(known)}")
        except (KeyError, ValueError, OverflowError) as e:
            raise ApiError(400, f"bad event: {e}") from None
        with self.write_lock:
            recurs = f"weekly:{datetime.date.fromisoformat(date_s.strip()).weekday()}" if d.get("weekly") else None
            eid = s.add_content_event(name, day, ",".join(cats), (note or "")[:300] or None, self.clock(), recurs)
            if pbs and not recurs:
                from ..eventplaybook import PLAYBOOKS_KEY
                mine = s.repo.get_setting(PLAYBOOKS_KEY) or {}
                mine[str(eid)] = list(dict.fromkeys(pbs))
                s.repo.set_setting(PLAYBOOKS_KEY, mine)
            s.repo.commit()
        return {"ok": True, "event_id": eid}

    def del_event(self, s, q, b, eid):
        with self.write_lock:
            s.delete_content_event(int(eid))
            from ..eventplaybook import PLAYBOOKS_KEY
            mine = s.repo.get_setting(PLAYBOOKS_KEY) or {}
            if isinstance(mine, dict) and str(eid) in mine:     # no orphaned playbook choice (TAB-APPA-020)
                mine.pop(str(eid))
                s.repo.set_setting(PLAYBOOKS_KEY, mine)
            s.repo.commit()
        return {"ok": True}

    def event_plan(self, s, q, b, eid):
        from ..events import plan
        try:
            rise = float(q.get("rise", 20)) / 100
            days = float(q.get("days", 7))
        except ValueError:
            raise ApiError(400, "rise and days must be numbers") from None
        try:
            m = self.market(s, q, True)
            out = plan(s, m, int(eid), max(0.0, min(rise, 5.0)), max(1.0, min(days, 30.0)))
            _buy_trust(s, (out or {}).get("items") or [], market_id=m, estimate=True)
            return out
        except KeyError:
            raise ApiError(404, "no such event") from None

    def event_playbook(self, s, q, b, eid):
        """One event's raid playbook at this house, with prices, holdings and suggested actions (estimates).

        Consumables and materials past raid releases put in demand, your prices, holdings and craft cost,
        suggested actions, and after the event what was measured (eventplaybook.view)."""
        from ..eventplaybook import view
        try:
            m = self.market(s, q, True)
            out = view(s, m, int(eid))
        except KeyError:
            raise ApiError(404, "no such event") from None
        _buy_trust(s, out.get("items") or [], market_id=m, estimate=True)
        return out

    def event_schedule(self, s, q, b):
        """What is announced beyond the built-in events (windows, never invented dates), with sources."""
        from ..eventplaybook import load
        d = load()
        return {"version": d["version"], "schedule": d["schedule"], "sources": d["sources"], "history": d["history"],
                "events": d["events"], "timing": d["timing"], "not_in_forever": d.get("not_in_forever") or [],
                "playbooks": {k: {"label": p["label"], "mechanic": p["mechanic"]} for k, p in d["playbooks"].items()}}

    def app_update(self, s, q, b):
        from ..update import appupdate as au
        cur = au.current_version()
        git = not cur and au.git_mode()
        off = bool(git and au.git_disabled())
        last = s.repo.get_setting("app_update") or {}
        if (cur or git) and not off and App.update_checker is not None \
                and now_ms() - int(last.get("checked_at") or 0) > au.STALE_AFTER_MS:
            App.update_checker.check_soon()      # answer now from the last check; the page asks again shortly
        out = {"enabled": bool(cur or git) and not off, "mode": "git" if git else ("windows" if cur else None), "current": cur}
        if off:                                  # GI-078: say why, instead of "enabled, auto"
            out.update({"disabled_reason": "setting", "disabled": "Updates are turned off on this computer (GOLDINTEL_GIT_UPDATES=0)."})
        if git:
            out.update(au.local_version())       # the version without waiting for a check
        if (cur or git) and not off:
            out.update({k: v for k, v in last.items() if k not in ("current", "addon_version")})   # the running ones are read locally
            if git and last.get("channel") and last.get("channel") != au.channel_setting(s.repo):
                out.update({"newer": False, "behind": 0, "notes": ""})    # checked on the other channel: wait for the re-check
        out["last_install"] = s.repo.get_setting("app_update_result")
        from ..update.progress import STATE as _upd_state
        out["state"] = _upd_state.snapshot()     # the phase now, for the header wheel and this card
        if git:
            a = au.auto_setting(s.repo)
            out.update({"auto": a["on"], "auto_notice": a["notice"], "auto_idle_min": au.IDLE_S // 60,
                        "channel": au.channel_setting(s.repo), "require_signed": au.require_signed(),
                        "install": dict(au.PROGRESS) or None, "checking": bool(App.update_checker and App.update_checker.busy())})
            res = au.last_result(App.db_path or s.repo.path)
            if res:
                out["last_result"] = res
        else:
            out["auto"] = False
        return out

    def app_update_check(self, s, q, b):
        from ..update import appupdate as au
        if au.git_mode() and not au.current_version() and au.git_disabled():
            raise ApiError(409, "Updates are turned off on this computer (GOLDINTEL_GIT_UPDATES=0).")
        if App.update_checker is None:
            raise ApiError(409, "Updates aren't available for this copy (not a git checkout or the Windows app).")
        App.update_checker.run_once(trigger="manual")   # one at a time: a second click waits for the running check
        return self.app_update(s, q, b)

    def app_update_install(self, s, q, b):
        import subprocess
        import sys
        from ..update import appupdate as au
        info = self.app_update(s, q, b)
        if info.get("mode") == "git" and au.git_mode():
            if info.get("disabled_reason"):
                raise ApiError(409, info["disabled"])
            if not info.get("newer"):
                raise ApiError(409, "There's no update to install.")
            if au.INSTALL_LOCK.locked():
                raise ApiError(409, "An update is already being installed.")
            db = App.db_path or s.repo.path
            threading.Thread(target=_runner._git_update_thread, args=(db, info.get("target")), name="goldintel-update",
                             daemon=True).start()
            return {"ok": True, "installing": True, "steps": ["backing_up", "downloading", "testing", "restarting"]}
        if not info.get("enabled") or not getattr(sys, "frozen", False):
            raise ApiError(409, "App updates apply to the installed Windows version.")
        if not info.get("newer"):
            raise ApiError(409, "You already have the latest version.")
        # The launcher downloads and verifies the installer, then runs it; the installer stops this
        # service, replaces the program and reopens Gold Intel. It reports its progress in the update
        # state file (update/progress.py), which the header's wheel shows.
        from ..update.progress import ENV_FILE, STATE as _upd_state
        _upd_state.install_started("manual", "windows", info.get("latest"), phase="downloading", external=True)
        env = {**os.environ, **({ENV_FILE: str(_upd_state.file)} if _upd_state.file else {})}
        subprocess.Popen([sys.executable, "--update"], creationflags=0x00000008 | 0x08000000, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return {"ok": True, "installing": info.get("latest")}

    def app_update_channel(self, s, q, b):
        from ..update import appupdate as au
        ch = (_json(b) or {}).get("channel")
        if ch not in au.CHANNELS:
            raise ApiError(400, "channel must be release or branch")
        s.repo.set_setting("app_update_channel", ch)
        s.repo.commit()
        if App.update_checker is not None:
            App.update_checker.check_soon()
        return self.app_update(s, q, b)

    # ── Settings -> Backups (GI-020) ─────────────────────────────────────
    def backups(self, s, q, b):
        from .. import backup
        return backup.status(App.db_path or s.repo.path, s.repo)

    def backups_create(self, s, q, b):
        from .. import backup
        db = App.db_path or s.repo.path
        if not backup.create_in_background(db, "manual", backup.keep_count(s.repo)):
            raise ApiError(409, "A backup is already being written.")
        return {**backup.status(db, s.repo), "busy": True}

    def backups_keep(self, s, q, b):
        from .. import backup
        try:
            raw = (_json(b) or {}).get("keep")
            if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
                raise ValueError(raw)                          # 1.5 isn't silently 1
            n = int(raw)
        except (TypeError, ValueError):
            raise ApiError(400, "keep must be a number from 1 to 50") from None
        if not 1 <= n <= 50:
            raise ApiError(400, "keep must be a number from 1 to 50")
        # the retrying user-write path, like every other Settings save (TAB-APPA-018)
        self._user_write(s, lambda: s.repo.set_setting("backup.keep", n), "backups to keep")
        return backup.status(App.db_path or s.repo.path, s.repo)

    def backups_restore(self, s, q, b):
        """Restore needs every connection closed: note the request and restart; the next start
        restores before opening the database (the current file is kept, renamed)."""
        from .. import backup
        from ..update import appupdate
        db = App.db_path or s.repo.path
        try:
            r = backup.request_restore(db, str((_json(b) or {}).get("name") or ""))
        except ValueError as e:
            raise ApiError(404, str(e)) from None
        if getattr(__import__("sys"), "frozen", False):
            return {**r, "restart": "manual", "message": "Quit Gold Intel and open it again to finish restoring."}
        log.warning("restore of %s requested; restarting", r["name"])
        appupdate.restart_in_place()
        return {**r, "restart": "now"}

    _timings: list = []
    BOOT = f"{os.getpid()}-{int(time.time())}"

    @classmethod
    def note_timing(cls, method: str, path: str, secs: float, size: int) -> None:
        """Slow requests (over 1 s), newest last, for Settings > Speed and the log."""
        cls.last_request_at = time.time()          # automatic updates wait until the dashboard is idle
        if secs < 1.0:
            return
        log.warning("slow request: %s %s took %.1fs (%d KB)", method, path, secs, size // 1024)
        cls._timings.append({"at": now_ms(), "path": path, "seconds": round(secs, 2), "kb": size // 1024})
        del cls._timings[:-40]

    def profile(self, s, q, b):
        """Diagnostics: build one page fresh (no cache) under the profiler and say where the time went,
        including time spent waiting for the database. /api/profile?path=/api/overview&market=..."""
        import cProfile
        import pstats
        path = q.get("path") or ""
        if not path.startswith("/api/") or path.startswith("/api/profile"):
            raise ApiError(400, "path must be a dashboard page such as /api/overview")
        query = {k: v for k, v in q.items() if k not in ("path", "top")}
        target = None
        for m, pat, fn in self.routes:
            mt = pat.match(path) if m == "GET" else None
            if mt:
                target = (fn, mt.groupdict())
                break
        if target is None:
            raise ApiError(404, "no such page")
        busy = s.repo.conn.execute("PRAGMA busy_timeout").fetchone()[0]
        pr = cProfile.Profile()
        t0 = time.monotonic()
        pr.enable()
        err = None
        try:
            target[0](s, query, b"", **target[1])
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        pr.disable()
        wall = time.monotonic() - t0
        st = pstats.Stats(pr)
        rows = []
        for (fname, line, func), (cc, nc, tt, ct, _) in st.stats.items():
            short = fname.split("goldintel/")[-1] if "goldintel/" in fname else fname.rsplit("/", 1)[-1]
            rows.append({"fn": f"{short}:{line} {func}", "calls": nc, "own_s": round(tt, 3), "total_s": round(ct, 3)})
        top = _int(q, "top", 40) or 40
        by_total = sorted((r for r in rows if "goldintel" in r["fn"] or "/" in r["fn"] or r["fn"].startswith(("services", "market", "crafting", "flipping"))),
                          key=lambda r: -r["total_s"])[:top]
        by_own = sorted(rows, key=lambda r: -r["own_s"])[:20]
        sql = [r for r in rows if "sqlite3" in r["fn"] or "execute" in r["fn"] or "fetch" in r["fn"]]
        return {"path": path, "query": query, "wall_s": round(wall, 2), "error": err, "busy_timeout_ms": busy,
                "sql_s": round(sum(r["own_s"] for r in sql), 2), "by_total": by_total, "by_own": by_own}

    def perf(self, s, q, b):
        jobs = {k: s.repo.get_setting(k) for k in ("addon_data", "ahfyi_backfill")}
        return {"slow": list(reversed(App._timings)),
                "jobs": {"in_game_file_seconds": (jobs["addon_data"] or {}).get("seconds"),
                         "in_game_file_where": (jobs["addon_data"] or {}).get("where"),
                         "backfill": (jobs["ahfyi_backfill"] or {}).get("state")},
                "threads": sorted(t.name for t in threading.enumerate() if t.name.startswith("goldintel"))}

    def app_update_auto(self, s, q, b):
        from ..update.appupdate import set_auto
        on = bool((_json(b) or {}).get("on"))
        set_auto(s.repo, on)                         # an explicit choice (GI-007: off unless chosen)
        s.repo.commit()
        return self.app_update(s, q, b)

    def app_update_seen(self, s, q, b):
        if (_json(b) or {}).get("state"):            # the header's failed/updated note was dismissed
            from ..update.progress import STATE as _upd_state
            _upd_state.mark_seen()
        r = s.repo.get_setting("app_update_result")
        if r:
            s.repo.set_setting("app_update_result", {**r, "seen": True})
        return {"ok": True}

    def autowatch_retry(self, s, q, b):
        if App.autowatcher is None:
            raise ApiError(409, "Automatic import isn't running (the app was started without --watch).")
        rep = App.autowatcher.retry()
        return {"autowatch": s.repo.get_setting("autowatch"), "imported": rep is not None}

    def addon_data_now(self, s, q, b):
        if App.datafile_worker is None:
            raise ApiError(409, "The in-game data file is turned off (GOLDINTEL_ADDON_DATA=0).")
        return App.datafile_worker.run_once(force=True)

    def save_cart(self, s, q, b):
        """The Neutral/Faction buying cart. send=true also writes the in-game data file now.
        Deletes only lines the page saw (seen) and left out, or named in remove (GB-004, decision 2:
        companion/cartsync.py); lines it can't store are reported in `dropped`, never dropped silently."""
        from ..companion import cartsync
        b = _json(b) or {}
        items, dropped = [], []
        raw = b.get("items") if isinstance(b.get("items"), list) else []
        for w in raw[:cartsync_limit()]:
            k = str(w.get("k") or "")[:24] if isinstance(w, dict) else ""
            name = str(w.get("name") or "")[:80] if isinstance(w, dict) else ""
            try:
                q0 = _q0_of(w)
                it = {"id": int(w["id"]), "q": max(0 if q0 else 1, min(10_000, int(w["q"]))), "max": max(1, int(w["max"])),
                      "from": str(w["from"]), "to": str(w.get("to") or ""), "sell": max(0, int(w.get("sell") or 0)),
                      "name": name, "k": k,
                      "group": str(w.get("group") or "cross"), "why": str(w.get("why") or "")[:60]}
                var = _var_of(w)
                if var:
                    it["var"] = var        # the variant the line was added for (TAB-APPB-008)
                it.update(cart_extra(w))
                if q0 and q0 > it["q"]:
                    it["q0"] = q0          # Apply to cart: the line's own quantity, for Restore full quantities
            except (KeyError, TypeError, ValueError, OverflowError):
                dropped.append({"k": k, "name": name, "why": "the item id, variant, quantity or price isn't valid"})
                continue
            if it["id"] <= 0:
                dropped.append({"k": k, "name": name, "why": "no item id"})
                continue
            if (it["group"] not in CART_GROUPS or not it["k"] or it["from"] not in CART_HOUSES + ("vendor",)
                    or it["to"] not in CART_HOUSES + ("vendor", "")
                    or (it["group"] == "cross" and (it["from"] == it["to"] or it["to"] not in CART_HOUSES))):
                dropped.append({"k": k, "name": name, "why": "the group or the houses to buy and sell at aren't valid"})
                continue
            items.append(it)
        proto = cartsync.parse_protocol(b)
        from ..cartcheck import fill_prices
        prev0 = {c.get("k"): c for c in s.repo.get_setting("cart") or []}
        mk = b.get("market") if isinstance(b.get("market"), str) and s.repo.get_market(b["market"]) else None
        fill_prices(s, items, prev0, mk, s.clock())
        res: dict = {}

        def write() -> None:
            # read the cart inside the write turn: an import may have changed it since (INT-001)
            prev_list = s.repo.get_setting("cart") or []
            prev = {c.get("k"): c for c in prev_list}
            rev = cartsync.current_rev(s.repo)
            m = cartsync.merge(prev_list, items, proto, rev, CART_MAX)
            res.clear()
            res.update(m, stale=proto["base_rev"] is not None and proto["base_rev"] != rev)
            if not m["changed"]:
                return
            vals = {"cart": m["cart"], cartsync.REV_SETTING: m["rev"]}
            from ..services import track_record
            track_record.record(s.repo, [it for it in m["cart"] if it.get("k") not in prev       # new, or added again
                                         or (prev[it["k"]].get("added") != it.get("added"))])
            from ..companion.importer import CART_DONE_SETTING, trim_cart_done
            gone = set(m["deleted"]) - {None, ""}
            if gone:               # deleted here: an in-game copy not heard back about can't re-add it (GI-068)
                done = dict(s.repo.get_setting(CART_DONE_SETTING) or {})
                done.update({k: s.clock() for k in gone})
                vals[CART_DONE_SETTING] = trim_cart_done(done)
            checks = s.repo.get_setting("cart.check") or {}
            if checks:     # a line that changed price or left the cart loses its old check
                keep = {it["k"] for it in m["cart"] if (prev.get(it["k"]) or {}).get("price") == it.get("price")}
                vals["cart.check"] = {k: v for k, v in checks.items() if k in keep}
            set_settings_atomic(s.repo, vals)
        self._user_write(s, write, "cart")       # retried while the database is busy, never silently lost
        for k in res.get("full", []):
            it = next((x for x in items if x["k"] == k), {})
            dropped.append({"k": k, "name": it.get("name", ""), "why": f"the cart is full ({CART_MAX} lines)"})
        for k in res.get("gone_elsewhere", []):
            it = next((x for x in items if x["k"] == k), {})
            dropped.append({"k": k, "name": it.get("name", ""), "why": "removed meanwhile (another page or the game)"})
        if dropped:
            log.info("cart save: %d line(s) not stored: %s", len(dropped),
                     "; ".join(f"{d['k'] or '?'} ({d['why']})" for d in dropped[:5]))
        stored = {c.get("k") for c in (s.repo.get_setting("cart") or [])}
        out = {"saved": sum(1 for it in items if it["k"] in stored), "sending": False, "dropped": dropped,
               "stale": bool(res.get("stale")), "deleted": res.get("deleted", [])}
        if b.get("send"):
            snap = self._cart_fit_send(s, b.get("fit"))
            out["fit_sent"] = ({"lines": len(snap["q"]), "capital": snap["capital"], "mode": snap["mode"]}
                               if snap else None)
        view = cart_view(s.repo)
        if App.datafile_worker:
            if b.get("send") and not _addon_folder_known(App.datafile_worker):
                # no WoW/addon folder: say so now; the page waited up to 10 minutes on "Writing the in-game
                # file…" for a status refreshed at most every 600 s, then gave a wrong reason (TAB-APPC-003)
                st = {"state": "no_addon", "checked_at": self.clock()}
                try:
                    self._user_write(s, lambda: s.repo.set_setting("addon_data", st), "in-game data status")
                except ApiError:
                    pass                                   # busy: the answer below still says why
                view["addon_data"] = st
            elif b.get("send"):
                App.datafile_worker.write_soon()          # the page polls /api/addon-data for the result
                out["sending"] = True
            elif res.get("changed"):
                App.datafile_worker.trigger()
        else:
            view["addon_data"] = {"state": "disabled"}
        return {**view, **out}

    def characters_worth(self, s, q, b):
        """Characters with named, valued inventory and net worth (gold + stock), per character and account."""
        from ..worth import add_worth
        chars = s.characters()
        m = q.get("market")
        mk = m if m and s.repo.get_market(m) else s.default_market()
        return {"characters": chars, "account": add_worth(s, chars, mk)}

    def cart_allocation(self, s, q, b):
        """The cart divided by your available capital (a view: the cart doesn't change). capital = the
        capital planner's saved bankroll minus its reserve (GB-160 settings), or ?capital= (an amount) instead.
        mode = best (best return per gold first) | prop (every line scaled alike); house = all | neutral |
        alliance | horde | vendor. Units still to buy (quantity minus bought) only. cartalloc.py; the game's
        twin is CartFit.lua."""
        from ..cartalloc import MODES, plan_cart
        mode = choice(q.get("mode") or "best", "mode", MODES)
        house = choice(q.get("house") or "all", "house", ("all",) + CART_HOUSES + ("vendor",))
        override = as_money(q.get("capital"), "capital")
        capital, source, saved, reserve = _fit_capital(s.repo, override)
        res = plan_cart(cart_view(s.repo)["items"], capital, mode, house)
        res.update(source=source, saved_capital=saved, reserve=reserve)
        return res

    def _cart_fit_send(self, s, fit) -> dict | None:
        """Send to game with "Fit to my capital" on: the allocated quantities go to the game (cartalloc
        send_snapshot, applied to the data file's cart rows by datafile.user_state: q = allocated, q0 = the
        line's own). Off (or no fit): the snapshot is cleared, so the next file has the full quantities."""
        from ..cartalloc import FIT_SEND_SETTING, MODES, plan_cart, send_snapshot
        snap = None
        if isinstance(fit, dict) and fit.get("on") is True:
            mode = choice(fit.get("mode") or "best", "fit.mode", MODES)
            house = choice(fit.get("house") or "all", "fit.house", ("all",) + CART_HOUSES + ("vendor",))
            override = as_money(fit.get("capital"), "fit.capital")
            capital, source, _saved, _reserve = _fit_capital(s.repo, override)
            items = cart_view(s.repo)["items"]
            # no capital saved or typed (TAB-APPC-002): nothing to divide, so the full quantities go, never zeros
            snap = None if capital <= 0 else send_snapshot(items, plan_cart(items, capital, mode, house), mode=mode, house=house,
                                 capital=capital, source=source, at=s.clock())
        if snap is None and s.repo.get_setting(FIT_SEND_SETTING) is None:
            return None
        self._user_write(s, lambda: set_settings_atomic(s.repo, {FIT_SEND_SETTING: snap}), "cart fit")
        return snap

    def recheck_cart(self, s, q, b):
        """Re-price the cart from the latest data; flags lines that moved, went over the limit or are stale."""
        from ..cartcheck import DEFAULT_THRESHOLD, STALE_H, recheck
        b = _json(b) or {}
        try:
            th = float(b.get("threshold") if b.get("threshold") not in (None, "") else DEFAULT_THRESHOLD)
            stale_h = float(b.get("stale_h") if b.get("stale_h") not in (None, "") else STALE_H)
        except (TypeError, ValueError):
            raise ApiError(400, "threshold and stale_h must be numbers") from None
        if not (0 < th <= 5) or not (0 < stale_h <= 24 * 30):
            raise ApiError(400, "threshold must be between 0 and 5 (e.g. 0.1 = 10%); stale_h between 0 and 720")
        mk = b.get("market") if isinstance(b.get("market"), str) and s.repo.get_market(b["market"]) else None
        items = s.repo.get_setting("cart") or []
        res = recheck(s, items, market_hint=mk, now=s.clock(), threshold=th, stale_h=stale_h)
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"cart.check": res}), "cart re-check")   # GB-098/GAP-010
        view = cart_view(s.repo)
        view["recheck"] = {"at": s.clock(), "threshold": th, "stale_h": stale_h, "lines": len(res),
                           "flagged": sum(1 for r in res.values() if set(r["flags"]) - {"vendor"})}
        return view

    def saved_shopping_list(self, s, q, b):
        """The Shopping List page's saved recipes (what the in-game AH panel shows): the page loads these
        instead of overwriting them with one browser's localStorage (GB-018). Not page-cached."""
        items = [{"rid": int(w["rid"]), "n": int(w["n"])} for w in (s.repo.get_setting("shopping.list") or [])
                 if isinstance(w, dict) and _int(w, "rid") and _int(w, "n")]
        craft = s.repo.get_setting("shopping.craft")
        return {"items": items, "craft": True if craft is None else bool(craft)}

    def save_shopping_list(self, s, q, b):
        """The Shopping List page's recipes, kept here too so the in-game AH panel can show them."""
        b = _json(b) or {}
        raw = b.get("items") if isinstance(b.get("items"), list) else []
        items = [{"rid": int(w["rid"]), "n": max(1, min(10_000, int(w["n"])))} for w in raw
                 if isinstance(w, dict) and all(str(w.get(k, "")).isascii() and str(w.get(k, "")).isdigit()
                                                and len(str(w.get(k, ""))) <= 12 for k in ("rid", "n"))][:200]
        self._user_write(s, lambda: set_settings_atomic(
            s.repo, {"shopping.list": items, "shopping.craft": bool(b.get("craft", True))}), "shopping list")
        if App.datafile_worker:
            App.datafile_worker.trigger()
        return {"saved": len(items)}

    def inventory_health(self, s, q, b):
        from ..inventory_health import inventory_health
        days = _int(q, "days") or 90
        if not 1 <= days <= 365:
            raise ApiError(400, "days must be 1-365")
        return inventory_health(s, self.market(s, q, False), days)

    def hub_status(self, s, q, b):
        from ..sources.hub import DEFAULT_REPO, hub_settings
        return {**hub_settings(s.repo), "last": s.repo.get_setting("hub.last"), "default_repo": DEFAULT_REPO,
                "all_houses": bool(s.repo.get_setting("hub.all_houses", False)),
                "running": App.hub_worker is not None,
                "local_keys": bool(os.environ.get("BLIZZARD_CLIENT_ID") and os.environ.get("BLIZZARD_CLIENT_SECRET"))}

    def hub_update(self, s, q, b):
        from ..sources.hub import DEFAULT_REPO, canonical_spec, hub_settings
        b = _json(b) or {}
        if "repo" in b or "enabled" in b:
            if hub_settings(s.repo)["from_env"]:
                raise ApiError(409, "The data repo is set by GOLDINTEL_HUB in settings.env; change it there.")
            spec = str(b.get("repo", s.repo.get_setting("hub.repo", "")) or "").strip()
            if b.get("enabled") is False or not spec:
                s.repo.set_setting("hub.repo", "off")
            else:
                try:
                    spec = canonical_spec(spec)          # GitHub raw only (sources/hub.py base_url)
                except ValueError as e:
                    raise ApiError(400, str(e)) from None
                # every price, name and recipe comes from this repo: a new one needs an explicit yes
                # from the Settings card (the default, or the one already in use, doesn't)
                cur = str(s.repo.get_setting("hub.repo", DEFAULT_REPO) or "")
                if spec not in (cur, DEFAULT_REPO) and b.get("confirm") is not True:
                    raise ApiError(409, f"Confirm the change: Gold Intel would import prices, item names and recipes from {spec}. "
                                        "Use only a data repo you trust.")
                self._user_write(s, lambda: set_settings_atomic(       # GB-098: the three together or none
                    s.repo, {"hub.repo": spec, "hub.imported": [], "hub.items_sha": None}), "data repo")
            s.repo.commit()
        if "all_houses" in b:              # import houses you don't trade on too (sources/hub.py HouseFilter)
            self._user_write(s, lambda: set_settings_atomic(s.repo, {"hub.all_houses": bool(b["all_houses"])}),
                             "data repo houses")
        result = None
        if b.get("sync_now") and App.hub_worker is not None:
            result = App.hub_worker.run_now()
        return {**self.hub_status(s, q, None), "result": result}

    def shared_sales_status(self, s, q, b):
        from ..sources import shared_sales as ss
        return {**ss.status(s.repo), "running": App.shared_sales_worker is not None}

    # ── Forever AH (sources/forever_ah.py): a second source, opt-in ──
    @staticmethod
    def _item_id(q) -> int:
        raw = str(q.get("item") or "")
        if not re.fullmatch(r"[0-9]{1,9}", raw) or int(raw) <= 0:
            raise ApiError(400, "item must be an item id")
        return int(raw)

    def foreverah_status(self, s, q, b):
        """Forever AH: on/off, and per house when it was last read, what came back and any error. No request."""
        from ..sources import forever_ah as fa
        return fa.status(s.repo, s.clock())

    def foreverah_settings(self, s, q, b):
        """Turn Forever AH on or off ({"on": true|false}). On wakes the hourly worker."""
        from ..sources import forever_ah as fa
        on = _json(b).get("on")
        if not isinstance(on, bool):
            raise ApiError(400, "on must be true or false")
        with self.write_lock:
            s.repo.set_setting(fa.SETTING, on)
            s.repo.commit()
        w = getattr(App, "external_sales_worker", None)
        if on and w is not None:
            w.trigger()
        return fa.status(s.repo, s.clock())

    def foreverah_item(self, s, q, b):
        """One item from Forever AH as stored: its row at each house, its daily history at this market, and a
        cross-check against Umbral Market's numbers at the same houses. No request (POST …/fetch loads history)."""
        from ..sources import forever_ah as fa
        return fa.item_view(s.repo, self._item_id(q), self.market(s, q, True), s.clock())

    def foreverah_item_fetch(self, s, q, b):
        """Load one item's daily history at this market from Forever AH (one request; at most once an hour)."""
        from ..sources import forever_ah as fa
        d = {**q, **{k: str(v) for k, v in _json(b).items() if k in ("item", "market")}}
        iid = self._item_id(d)
        m = self.market(s, d, True)
        out = fa.fetch_item_history(s.repo, m, iid, s.clock())
        if out["state"] == "off":
            raise ApiError(409, "Forever AH is off: turn it on under Settings → Sync & sharing")
        return out

    def foreverah_movers(self, s, q, b):
        from ..sources import forever_ah as fa
        return fa.movers(s.repo, self.market(s, q, True), s.clock())

    def foreverah_deals(self, s, q, b):
        from ..fees import cut_rate
        from ..sources import forever_ah as fa
        m = self.market(s, q, True)
        mode = str(q.get("mode") or "market")
        if mode not in ("market", "vendor"):
            raise ApiError(400, "mode must be market or vendor")
        mk = s.repo.get_market(m)
        return fa.deals(s.repo, m, mode, s.clock(), cut_rate(getattr(mk, "house_type", None)))

    def embed_item(self, s, q, b):
        """A shareable price card for one item at one house (embeds.py): text, Markdown and a JSON payload, each with
        the source's credit and the price's age. Read-only."""
        from .. import embeds
        raw = str(q.get("item") or "")
        if not re.fullmatch(r"[0-9]{1,9}(\|[\w:.;=,-]{1,60})?", raw):
            raise ApiError(400, "item must be an item id")
        try:
            return embeds.item_card(s, self.market(s, q, True), raw, s.clock())
        except embeds.NotFound as e:
            raise ApiError(404, str(e)) from None

    # ── margin alerts (alerts_margin.py) ──
    def margin_alerts(self, s, q, b):
        """Every margin alert with its last check: state (fired / under / stale / missing), value and price age."""
        from .. import alerts_margin as am
        return {"alerts": am.listing(s.repo), "default_max_age_s": am.DEFAULT_MAX_AGE_S}

    def add_margin_alert(self, s, q, b):
        from .. import alerts_margin as am
        from ..money import parse_money
        d = _json(b)
        floor = d.get("floor")
        if isinstance(floor, str):
            try:
                floor = parse_money(floor)
            except ValueError:
                raise ApiError(400, "floor: write an amount like 2g or 50s", "floor") from None
        mh = d.get("max_age_h")
        if mh is not None and (isinstance(mh, bool) or not isinstance(mh, (int, float)) or not 0 < mh <= 168):
            raise ApiError(400, "max_age_h must be a number of hours from 0.1 to 168", "max_age_h")
        try:
            with self.write_lock:
                aid = am.add(s.repo, kind=str(d.get("kind") or ""), market_id=str(d.get("market_id") or ""),
                             target=str(d.get("target") or ""), floor=floor,
                             max_age_s=None if mh is None else int(mh * 3600), now=s.clock())
        except am.BadAlert as e:
            raise ApiError(400, str(e)) from None
        return {"ok": True, "alert_id": aid}

    def del_margin_alert(self, s, q, b):
        from .. import alerts_margin as am
        aid = _json(b).get("alert_id")
        if isinstance(aid, bool) or not isinstance(aid, int):
            raise ApiError(400, "alert_id must be a number", "alert_id")
        with self.write_lock:
            am.delete(s.repo, aid)
        return {"ok": True}

    def umbral_item(self, s, q, b):
        """One item on Umbral Market's lists (sources/umbral_market.item_view): its latest numbers at every house you
        follow and each house's stored daily history. Read-only; no network request."""
        from ..sources import umbral_market as um
        from ..sources.external_read import CREDITS, config
        raw = str(q.get("item") or "")
        if not re.fullmatch(r"[0-9]{1,9}", raw) or int(raw) <= 0:
            raise ApiError(400, "item must be an item id")
        d_raw = str(q.get("days") or "400")
        days = int(d_raw) if re.fullmatch(r"[0-9]{1,4}", d_raw) else 400
        out = um.item_view(s.repo, int(raw), s.clock(), days)
        out["enabled"] = bool(config(s.repo)["umbral"])
        out["credits"] = [dict(CREDITS["umbral"]), dict(CREDITS["tsm"])]
        return out

    def umbral_market_list(self, s, q, b):
        """The Umbral Market page (sources/umbral_market.list_items): one house's latest whole-house list from Umbral
        Market with every published field, filtered and sorted. Read-only; no network request."""
        from ..fees import cut_rate
        from ..sources import umbral_market as um
        from ..sources.external_read import CREDITS, config
        m = self.market(s, q, True)
        mk = s.repo.get_market(m)
        cut = cut_rate(getattr(mk, "house_type", None))
        try:
            out = um.list_items(s.repo, m, q, cut, s.clock())
        except um.BadFilter as e:
            raise ApiError(400, str(e)) from None
        from ..sources import forever_ah as fa
        cfg = config(s.repo)
        fah = fa.mode_on(s.repo)
        out["enabled"] = True if fah else bool(cfg["umbral"])
        out["mode"] = fa.MODE if fah else (um.SOURCE if um.is_on(s.repo) else "blizzard")
        # in the Forever AH mode its credit leads; sales speed is still TSM's via Umbral (both credited where shown)
        out["credits"] = ([dict(CREDITS["foreverah"])] if fah else []) + [dict(CREDITS["umbral"]), dict(CREDITS["tsm"])]
        return out

    def external_sales_status(self, s, q, b):
        """Third-party sales (sources/external_sales.status): per source enabled, last fetch, rows, failures, the
        terms and the credits to show. Read-only; no network request."""
        from ..sources import external_sales as xs
        return {**xs.status(s.repo, s.clock()), "running": App.external_sales_worker is not None}

    def item_detail(self, s, q, b, key):
        """The item page. With demand.fusion_shadow on, its demand estimate carries the shadow `fused` (a copy: the
        analysis itself, and everything built from it, never sees the key)."""
        from ..services import fusion_shadow
        m = self.market(s, q, True)
        out = s.item_detail(m, key, _int(q, "days", 60))
        a = out.get("analysis") if isinstance(out, dict) else None
        if isinstance(a, dict) and isinstance(a.get("demand"), dict) and fusion_shadow.enabled(s.repo):
            out = {**out, "analysis": {**a, "demand": fusion_shadow.attach_fused(s.repo, m, key, a["demand"])}}
        return out

    def item_signals(self, s, q, b, key):
        """The item's signals; with demand.fusion_shadow on, `demand` carries the shadow `fused` (a copy)."""
        from ..services import fusion_shadow
        m = self.market(s, q, True)
        out = s.item_signals(m, key)
        if isinstance(out, dict) and isinstance(out.get("demand"), dict) and fusion_shadow.enabled(s.repo):
            out = {**out, "demand": fusion_shadow.attach_fused(s.repo, m, key, out["demand"])}
        return out

    def demand_fused(self, s, q, b):
        """The sales-rate fusion in SHADOW mode for a market (services/fusion_shadow.view; docs/SALES_FUSION.md):
        current vs fused per item, the house biases in words and the switch rule's verdict. Never computed in the
        request: the kept run with its age, or {"status": "building"} while the background pre-build makes it.
        days 7-30 (default 14), limit 1-5000 (default 500). Changes no live number."""
        from ..services import fusion_shadow as fz
        m = self.market(s, q, True)
        days = _int(q, "days", fz.DAYS)
        days = fz.DAYS if days is None else days
        if not fz.DAYS_RANGE[0] <= days <= fz.DAYS_RANGE[1]:
            raise ApiError(400, f"days must be {fz.DAYS_RANGE[0]}-{fz.DAYS_RANGE[1]}", "days")
        limit = _int(q, "limit", fz.LIMIT_DEFAULT)
        limit = fz.LIMIT_DEFAULT if limit is None else limit
        if not 1 <= limit <= fz.LIMIT_MAX:
            raise ApiError(400, f"limit must be 1-{fz.LIMIT_MAX}", "limit")
        return fz.view(s.repo, m, days, limit, s.clock(), names=s.names)

    def external_sales_item(self, s, q, b, key):
        """One item at a house: Umbral (house) and TSM (region) figures with their stored days, and Gold Intel's own
        estimate side by side (sources/external_sales_view.item_view). Carries `credits`."""
        from ..sources import external_sales_view as xv
        k = _item_key({"item": key}, "key")
        return xv.item_view(s.repo, self.market(s, q, True), k, s.clock())

    def external_sales_check(self, s, q, b):
        """Is the listing-removal inference biased? Own estimate vs TSM's per-house sold per day across items
        (sources/external_sales_view.check)."""
        from ..sources import external_sales_view as xv
        return xv.check(s.repo, self.market(s, q, True), s.clock(), names=s.names)

    def shared_sales_items(self, s, q, b):
        """The Shared Sales page: other players' pooled sales at one house (sources/shared_sales.items_view)."""
        from ..sources import shared_sales as ss
        m = self.market(s, q, True)
        try:
            days = int(q.get("days") or ss.DAYS)
        except ValueError:
            raise ApiError(400, "days must be a whole number") from None
        return ss.items_view(s.repo, m, days, s.clock())

    def shared_sales_preview(self, s, q, b):
        """Exactly what "Share my sales" sends (the rows, plus item names for reading them here only)."""
        from ..sources import shared_sales as ss
        return ss.preview(s.repo)

    def shared_sales_update(self, s, q, b):
        from ..sources import shared_sales as ss
        d = _json(b) or {}
        changes = {}
        if "share" in d:
            changes[ss.SHARE] = as_bool(d["share"], "share")
        if "use" in d:
            changes[ss.USE] = as_bool(d["use"], "use")
        if "share_scans" in d:
            changes[ss.SHARE_SCANS] = as_bool(d["share_scans"], "share_scans")
        if "url" in d:
            if os.environ.get("GOLDINTEL_SHARED_SALES_URL") is not None:
                raise ApiError(409, "The collector is set by GOLDINTEL_SHARED_SALES_URL in settings.env; change it there.")
            url = str(d["url"] or "").strip().rstrip("/")
            if not ss.valid_url(url):
                raise ApiError(400, "The collector address must be https://host[/path].")
            changes[ss.URL] = url
        if changes:
            self._user_write(s, lambda: set_settings_atomic(s.repo, changes), "shared sales")
            s.repo.commit()
        if d.get("new_id") is True:
            ss.forget_token(s.repo)
        if (d.get("sync_now") or changes.get(ss.SHARE) or changes.get(ss.SHARE_SCANS) or changes.get(ss.URL)) \
                and App.shared_sales_worker is not None:
            App.shared_sales_worker.trigger()
        return {**self.shared_sales_status(s, q, None)}

    def own_sync_status(self, s, q, b):
        return {**s.own_sync_status(), "sync_running": _sync.sync_running()}

    def own_sync_update(self, s, q, b):
        from ..sources.own_sync import SETTING
        d = _json(b) or {}
        if "enabled" in d:
            s.repo.set_setting(SETTING, as_bool(d["enabled"], "enabled"))     # bool("no") was True (APP-009)
            s.repo.commit()
        started = False
        if d.get("run_now") and App.db_path:
            started = _sync._start_own_sync_now(App.db_path)      # GB-120: one at a time, however often you click
        return {**self.own_sync_status(s, q, None), "started": started,
                **({"already_running": True} if d.get("run_now") and not started else {})}

    def trigger_everloot(self, s, q, b):
        if App.everloot_worker is None:
            raise ApiError(409, "Everloot sync is disabled (GOLDINTEL_EVERLOOT=0)")
        App.everloot_worker.trigger()
        return {"ok": True, "sync": s.repo.get_setting("everloot_sync")}

    def trigger_backfill(self, s, q, b):
        if App.backfill_worker is None:
            raise ApiError(409, "history backfill is disabled (GOLDINTEL_AHFYI_BACKFILL=0)")
        App.backfill_worker.trigger()
        return {"ok": True, "status": s.repo.get_setting("ahfyi_backfill")}

    def chat(self, s, q, b):
        """Ask the advisor one question; with "stream": true it is answered in the background (poll /api/advisor/stream).
        Streaming returns {"job_id", "conversation_id"} at once; GET /api/advisor/stream?job= shows the stages, the model's draft
        while it writes (figures marked until checked), and finally the grounded answer (advisor/streaming.py)."""
        from ..advisor.prefs import load_prefs, profile_for
        d = _json(b)
        if not isinstance(d, dict):
            raise ApiError(400, "expected a JSON object")
        prof = d.get("profile") or profile_for(load_prefs(s.repo))      # explicit choice, else your saved risk preference
        if not isinstance(prof, str) or prof not in PROFILES:
            raise ApiError(400, "unknown profile")
        message = str(d.get("message", ""))
        if not message.strip():
            raise ApiError(400, "empty question")
        unset = None
        try:
            prov = provider_from_settings(s.repo)
        except RuntimeError as e:          # a cloud model picked without its key: answer from the data, say why
            prov, unset = None, str(e)
        conv = d.get("conversation_id") or None
        if conv is not None and (not isinstance(conv, str) or len(conv) > 64):
            raise ApiError(400, "bad conversation_id")
        kw = {"conversation_id": conv, "character_id": _int(d, "character_id"), "market_id": d.get("market_id"),
              "profile": prof}

        def finish(out: dict) -> dict:
            if unset:
                out = {**out, "mode": "rule_based_fallback", "ai_note": f"AI model not configured: {unset}"}
            return out
        if d.get("stream") and self.db_path != ":memory:":
            import uuid as _uuid
            from ..advisor.streaming import JOBS
            kw["conversation_id"] = conv or _uuid.uuid4().hex
            db_path, clock, lock = self.db_path, self.clock, self.write_lock

            def run(progress):
                repo = SQLiteRepository(db_path)        # the job's own connection (the request's closes when it ends)
                try:
                    return finish(Advisor(Services(repo, clock), prov, write_lock=lock).ask(
                        message, on_progress=progress, **kw))
                finally:
                    repo.close()
            try:
                job = JOBS.start(kw["conversation_id"], run)
            except RuntimeError as e:
                raise ApiError(503, str(e)) from None
            return {"job_id": job.id, "conversation_id": job.conversation_id, "streaming": True}
        # No write lock around the model call (GI-018): the advisor takes it only for its INSERTs.
        try:
            return finish(Advisor(s, prov, write_lock=self.write_lock).ask(message, **kw))
        except WriteBusy as e:
            raise ApiError(503, str(e)) from None
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def advisor_stream(self, s, q, b):
        """Where a streamed answer is (POST /api/advisor/chat with "stream": true)."""
        from ..advisor.streaming import JOBS
        job = JOBS.get(str(q.get("job") or ""))
        if job is None:
            raise ApiError(404, "no such answer in progress (it may have finished more than 10 minutes ago)")
        return job.view()

    def advisor_prefs(self, s, q, b):
        """Your advisor preferences (set here only, never inferred from the chat)."""
        from ..advisor import prefs as P
        return {"preferences": P.load_prefs(s.repo), "defaults": P.DEFAULTS, "risks": list(P.RISKS),
                "focus": list(P.FOCUS)}

    def set_advisor_prefs(self, s, q, b):
        """Save advisor preferences: risk, capital_limit, solo, focus (advisor/prefs.py)."""
        from ..advisor import prefs as P
        try:
            clean = P.validate_prefs(_json(b))
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        self._user_write(s, lambda: s.repo.set_setting(P.SETTING, clean), "advisor preferences")
        return {"preferences": clean}

    def advisor_metrics(self, s, q, b):
        """Per-answer advisor metrics, aggregated (no question text)."""
        from ..advisor.metrics import summary
        n = _int(q, "last", 200)
        return summary(s.repo, 200 if n is None else n)



def _addon_folder_known(worker) -> bool:
    """Whether the in-game data file has somewhere to go (the addon's folder under WoW)."""
    from ..companion.datafile import addon_dir
    try:
        return addon_dir(worker.sv_path_fn()) is not None
    except Exception:  # noqa: BLE001 - can't tell: let the writer try and report
        return True


def _bump_cache_epoch() -> None:
    App._cache_epoch += 1


_workers.CACHE_CHANGED.append(_bump_cache_epoch)    # a backfill or sync changed results: pages rebuild

CART_MAX = 100
CART_HOUSES = ("neutral", "alliance", "horde")
CART_GROUPS = ("cross", "flip", "swing", "event", "craft", "shuffle", "disenchant", "vendor", "vendor_ah", "item", "upgrade")


def cart_view(repo) -> dict:
    """The cart with what the addon reports bought so far (from your last save)."""
    bought = repo.get_setting("cart.bought") or {}
    from ..cartcheck import profit_of
    checks = repo.get_setting("cart.check") or {}
    items = [{"group": "cross", "why": "", **it, "bought": min(it["q"], int(bought.get(it["k"]) or 0))}
             for it in (repo.get_setting("cart") or [])]
    for it in items:
        it["profit_unit"], it["profit_basis"] = profit_of(it)
        if it["k"] in checks:
            it["check"] = checks[it["k"]]
    from ..companion.cartsync import current_rev
    return {"items": items, "addon_data": repo.get_setting("addon_data"), "rev": current_rev(repo)}


def _fit_capital(repo, override: int | None) -> tuple[int, str, int | None, int]:
    """(capital, source, saved capital, reserve) for Fit to my capital: the amount typed (override), else
    the capital planner's saved bankroll minus its reserve (GB-160 settings), else 0."""
    saved = repo.get_setting("capital")
    reserve = repo.get_setting("reserve")
    saved = saved if isinstance(saved, int) and not isinstance(saved, bool) else None
    reserve = reserve if isinstance(reserve, int) and not isinstance(reserve, bool) and reserve > 0 else 0
    if override is not None:
        return override, "override", saved, reserve
    if saved is not None:
        return max(0, saved - reserve), "saved", saved, reserve
    return 0, "none", saved, reserve


def cartsync_limit() -> int:
    """How many posted lines are read: the cap plus room for lines the page sends that the app drops."""
    return CART_MAX * 2


def _q0_of(w) -> int | None:
    """A posted line's q0 (its full quantity before Apply to cart put the capital split in q), or None."""
    v = w.get("q0") if isinstance(w, dict) else None
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 10_000:
        return None
    return v


def _var_of(w: dict) -> str | None:
    from ..cartcheck import clean_var
    return clean_var(w.get("var"))


def cart_extra(w: dict) -> dict:
    from ..cartcheck import clean_extra
    return clean_extra(w)


def _json(b: bytes) -> dict:
    try:
        d = json.loads(b.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "invalid JSON") from None
    if not isinstance(d, dict):
        raise ApiError(400, "expected a JSON object")
    return d


def _approx_size(o, _depth: int = 0) -> int:
    """Rough JSON size of a response (bytes), sampling long lists: for the cache's byte budget."""
    from ..memsize import approx_size
    return approx_size(o)


class AppServer(ThreadingHTTPServer):
    """Closes each request thread's database connection when the request is done (GI-051), and counts
    the requests being answered (a graceful stop waits for them: shutdown.py, GI-106)."""
    app: "App | None" = None
    daemon_threads = True
    active = 0
    _active_lock = threading.Lock()

    def process_request_thread(self, request, client_address):  # noqa: D401
        with self._active_lock:
            self.active += 1
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._active_lock:
                self.active -= 1
            if self.app is not None:
                self.app.release_thread()

    def handle_error(self, request, client_address):  # noqa: D401
        """socketserver prints raw tracebacks (home folder, user name) to stderr = console.log (GB-103).
        A client that went away is not an error; anything else goes through the redacting log."""
        handle_request_error(client_address)


def handle_request_error(client_address) -> None:
    e = sys.exc_info()[1]
    if isinstance(e, (ConnectionError, TimeoutError)):
        log.info("client gone: %s", type(e).__name__)
        return
    log.error("request failed\n%s", traceback.format_exc(limit=8))     # redacted by logsetup's formatter


def make_handler(app: App, token: str | None, local_only: bool = True, auth="auto"):
    """The HTTP handler class. `auth`: the local sign-in check (api/localauth.py, GB-042). "auto" turns it
    on for a local server without an API token (the per-install secret beside app.db_path); None turns it
    off (the remote LAN view has its own pairing cookie)."""
    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
    from . import localauth
    if auth == "auto":
        auth = localauth.LocalAuth.for_db(getattr(app, "db_path", None)) if (local_only and not token) else None

    class Handler(BaseHTTPRequestHandler):
        server_version = server_header()          # from the addon TOC (GI-083)
        timeout = HANDLER_TIMEOUT_S           # socket timeout: a stalled client can't hold a thread forever

        def log_message(self, fmt, *args):  # path only; never headers/bodies
            log.info("%s %s", self.command, urllib.parse.urlsplit(self.path).path)

        def _send(self, status: int, body: bytes, ctype: str = "application/json", headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in httpguard.SECURITY_HEADERS:     # nosniff, CSP (+ frame-ancestors), X-Frame-Options
                self.send_header(k, v)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _port(self) -> int | None:
            try:
                addr: Any = getattr(self.server, "server_address", ())
                return int(addr[1])
            except (AttributeError, IndexError, TypeError, ValueError):
                return None

        def _authorised(self) -> bool:
            if token:
                return httpguard.same_bytes(self.headers.get("Authorization") or "", f"Bearer {token}")
            if auth is not None:                       # local sign-in: cookie or the install's secret
                return auth.authorised(self.headers, self._port())
            return True

        def _bearer_client(self) -> bool:
            """Clients that authenticate with a header a browser never adds by itself (hosted token, or the
            local secret: CLI, watch --remote, scripts): no page token needed."""
            return bool(token) or (auth is not None and auth.bearer_ok(self.headers))

        def _login(self, query: str) -> None:
            """GET /auth/login?t=<one-time ticket>: sets the session cookie and goes to the dashboard."""
            if not httpguard.host_ok(self.headers, local_only):
                return self._send(403, b"refused", "text/plain")
            ok = auth.redeem(localauth.ticket_from_query(query))
            if ok or auth.cookie_ok(self.headers, self._port()):      # an old link in a restored tab
                hdr = {"Location": localauth.next_location(query), "Cache-Control": "no-store",
                       "Referrer-Policy": "no-referrer"}
                if ok:
                    hdr["Set-Cookie"] = auth.set_cookie(self._port())
                return self._send(303, b"", "text/plain", headers=hdr)
            return self._send(403, localauth.LOGIN_FAILED_PAGE.encode(), "text/html; charset=utf-8",
                              headers={"Cache-Control": "no-store"})

        def _same_site(self, method: str = "GET") -> bool:
            """Refuse requests a web page on another site makes to this local server (CSRF), and
            DNS-rebinding requests that reach 127.0.0.1 under a foreign host name (api/httpguard.py)."""
            return httpguard.host_ok(self.headers, local_only) and httpguard.origin_refusal(method, self.headers) is None

        def handle(self):  # one slot per connection: a flood can't start unlimited handler threads
            if not slots.acquire(timeout=5):
                try:
                    self.connection.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except OSError:
                    pass
                return
            try:
                super().handle()
            except (TimeoutError, ConnectionError):      # the client went away mid-answer: not an error
                pass
            except Exception:  # noqa: BLE001 - logged redacted, never printed raw to console.log (GB-103)
                handle_request_error(self.client_address)
            finally:
                slots.release()

        def _handle(self, method: str) -> None:
            u = urllib.parse.urlsplit(self.path)
            # One decoded path for every check below AND for routing (GB-041): checking the raw path
            # while routing the unquoted one let /api/%70rofile skip the page-token rule.
            path = httpguard.request_path(u.path)
            if path is None:
                return self._send(400, b'{"error":"bad path"}')
            if path == "/healthz":                      # for the host's health check; reveals nothing
                try:
                    return self._send(200, b'{"ok":true}')
                except (TimeoutError, ConnectionError):  # the prober gave up already (APP-008)
                    return None
            if path == localauth.LOGIN_PATH and method == "GET" and auth is not None:
                return self._login(u.query)
            if not path.startswith("/api/"):
                return self._static(path)
            t0 = time.monotonic()
            try:
                if not self._authorised():
                    return self._send(401, json.dumps(localauth.UNAUTHORISED if auth is not None and not token
                                                      else {"error": "unauthorised"}).encode())
                if not self._same_site(method):
                    self._drain_refused(method)
                    return self._send(403, b'{"error":"cross-site request refused"}')
                if path == "/api/csrf" and method == "GET":      # the dashboard's per-boot write token
                    return self._send(200, json.dumps({"token": httpguard.CSRF_TOKEN, "header": httpguard.CSRF_HEADER}).encode(),
                                      headers={"Cache-Control": "no-store"})
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
                # Bearer clients (hosted token, or the local secret: CLI, `watch --remote`) are exempt:
                # browsers never send that header cross-site on their own.
                if not self._bearer_client() and (method != "GET" or httpguard.sensitive_get(path, q)):
                    if method != "GET" and not httpguard.content_type_ok(path, self.headers):
                        self._drain_refused(method)
                        return self._send(403, json.dumps({"error": "refused: send Content-Type: application/json"
                                                           + (" or application/octet-stream" if path in httpguard.RAW_BODY_ROUTES else ""),
                                                           "code": "content_type"}).encode())
                    if not httpguard.csrf_ok(self.headers):
                        self._drain_refused(method)
                        return self._send(403, json.dumps({"error": "refused: missing or expired page token; reload the page",
                                                           "code": "csrf"}).encode())
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    return self._send(411, b'{"error":"send a Content-Length"}')
                try:
                    n = httpguard.body_length(self.headers, path, MAX_BODY)
                except OverflowError:
                    return self._send(413, b'{"error":"body too large"}')
                except ValueError:
                    return self._send(400, b'{"error":"bad Content-Length"}')
                body = self.rfile.read(n) if n else b""
                if len(body) < n:
                    return self._send(400, b'{"error":"incomplete body"}')
                try:
                    seen_at = float(self.headers.get("X-GI-Seen") or "") / 1000
                except ValueError:
                    seen_at = None
                loc = getattr(app, "local", None)
                if loc is not None:
                    loc.built_at = None
                out = app.dispatch(method, path, q, body, seen_at=seen_at)
                data = json.dumps(out, default=str).encode()
                built = getattr(loc, "built_at", None)           # a cached page: when it was built (GB-039)
                self._send(200, data, headers={"X-GI-Built-At": str(int(built * 1000))} if built else None)
                App.note_timing(method, path, time.monotonic() - t0, len(data))
            except ApiError as e:
                self._send(e.status, json.dumps({"error": str(e), **({"field": e.field} if e.field else {})}).encode())
            except (TimeoutError, ConnectionError):        # slow or vanished client (handler timeout)
                log.info("client gone on %s %s", method, path)
            except Exception:  # noqa: BLE001
                log.error("unhandled error on %s %s\n%s", method, path, traceback.format_exc(limit=5))
                if not local_only:                     # hosted / remote view: no internals to strangers
                    return self._send(500, b'{"error":"internal error (details in the server log)"}')
                e = sys.exc_info()[1]          # local app: say what broke, so a screenshot is enough to fix it
                where = traceback.extract_tb(e.__traceback__)[-1] if e and e.__traceback__ else None
                detail = f"{type(e).__name__}: {str(e)[:160]}" + (f" ({Path(where.filename).name}:{where.lineno})" if where else "")
                self._send(500, json.dumps({"error": f"internal error: {detail} (full details in the server log)"}).encode())

        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve() or not target.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            body, etag, gz = _static_file(target)
            # the browser keeps the page code and checks it on every load (no-cache = revalidate, not "don't keep"):
            # unchanged files answer 304 with no body instead of the whole 1 MB script again
            hdr = {"Cache-Control": "no-cache", "ETag": etag, "Vary": "Accept-Encoding"}
            if etag in [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]:
                return self._send(304, b"", ctype, hdr)
            if gz is not None and "gzip" in (self.headers.get("Accept-Encoding") or "").lower():
                return self._send(200, gz, ctype, {**hdr, "Content-Encoding": "gzip"})
            self._send(200, body, ctype, hdr)

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        DRAIN_MAX = 65536

        def _drain_refused(self, method: str) -> None:
            """Read and discard a small body of a POST that is about to be refused, so the client receives
            the 403 instead of a connection reset (closing a socket with unread data resets it on Windows).
            Bounded: larger or unparsable bodies are left unread. The bytes are never used."""
            if method == "GET":
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= self.DRAIN_MAX:
                    self.rfile.read(n)
            except (ValueError, OSError):
                pass

        def do_POST(self):  # noqa: N802
            self._handle("POST")

    return Handler


MIN_TOKEN_LEN = 24


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8765, watch: bool = False) -> ThreadingHTTPServer:
    os.environ["GOLDINTEL_PORT"] = str(port)          # the in-game data file links back here
    token = os.environ.get("GOLDINTEL_API_TOKEN")
    if host not in ("127.0.0.1", "localhost", "::1"):
        if not token:
            raise SystemExit("Refusing to bind to a non-local address without GOLDINTEL_API_TOKEN set.")
        if len(token) < MIN_TOKEN_LEN:
            raise SystemExit(f"GOLDINTEL_API_TOKEN must be at least {MIN_TOKEN_LEN} characters for a public bind.")
    app = App(db_path)
    srv = AppServer((host, port), make_handler(app, token, local_only=host in ("127.0.0.1", "localhost", "::1")))
    srv.app = app
    from ..filemodes import fix_backup_modes
    fix_backup_modes(db_path)                      # backups made by older versions were 0644 (GB-104)
    from ..sources import catalog_fetch

    def _recipes_arrived() -> None:
        App._cache_epoch += 1                      # the planner page shows the new recipe database
    catalog_fetch.ON_DONE.append(_recipes_arrived)
    if host in ("127.0.0.1", "localhost", "::1"):
        from .remote import RemoteControl
        App.remote = RemoteControl(app, make_handler)
        App.remote.apply(app.services().repo)
    App.db_path = db_path
    from ..workers.start import start_workers
    start_workers(app, db_path, watch)
    return srv


def _event_flags(s: Services) -> dict:
    """{item id: the upcoming event whose playbook lists it} for the small event badges (eventplaybook.flags).
    A page never fails over it."""
    try:
        from ..eventplaybook import flags
        return {str(k): v for k, v in flags(s.repo, s.clock() // 86_400_000).items()}
    except Exception:  # noqa: BLE001 - a badge, not the page
        log.warning("event flags failed", exc_info=True)
        return {}


def _buy_trust(s: Services, rows: list[dict], limit: int = 300, *, market_id: str | None = None,
               estimate: bool = False) -> None:
    """Trust fields (P3-03) on rows you'd BUY at the row's `market_id` (or `market_id`): upgrades, event
    stock. The shared buy quote's conf, age, basis, and its flags as `trust_flags` (the rows keep their own
    `flags`); `estimate` adds that flag (a scenario's sale price is a projection)."""
    from ..market.quote import TrustModel
    tms: dict = {}
    for r in rows[:limit]:
        m, k = r.get("market_id") or market_id, r.get("item_key") or r.get("item_id")
        if not m or k is None:
            continue
        tm = tms.setdefault(m, TrustModel(s.repo, s.h, m, s.clock()))
        q = tm.buy_price(str(k))
        r.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, trust_basis=q.basis,
                 trust_flags=list(q.flags) + (["estimate"] if estimate else []))


def main() -> None:
    ap = argparse.ArgumentParser(description="Forever Gold Intelligence local server")
    ap.add_argument("--db", default=os.environ.get("GOLDINTEL_DB", "goldintel.db"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    # GB-118: the same start/stop safety steps as `cli serve` (settings.env and Keychain, the instance
    # lock, a pending restore, the start-up check and recovery page, the update guard, the SIGTERM drain)
    from .. import cli
    raise SystemExit(cli.main(["--db", a.db, "serve", "--host", a.host, "--port", str(a.port)]))


if __name__ == "__main__":
    main()
