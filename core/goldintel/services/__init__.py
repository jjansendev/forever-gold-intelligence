"""Service facade used by the HTTP API and the AI advisor. Every function returns plain JSON-able
data with provenance (observed_at / source / confidence / assumptions).

The facade is one class, Services, assembled from one part per domain (GI-057, P4-07: split behind the
same class and method names):
  items.py     item search, detail, sales, history, forecasts     auctions.py  your auctions and items
  flips.py     flips, swing, shuffles, vendor flips, disenchant,  crossah.py   Neutral <-> Faction
               capital, scorecard                                 crafting.py  crafting, shopping list,
  signals.py   shortage, flow, dips, calibration                               levelling, trackers
  guides.py    guides and their sources                           farming.py   world, routes, farming
  overview.py  overview, briefing, content events                 ledger.py    ledger, characters, portfolio
  settings.py  markets, watchlist, alerts, deals, own sync, change counters
  _common.py   constants and helpers the parts share
The memo of the heavy page builders (_shared, its keys and state) stays here.
"""
from __future__ import annotations

import time

from ..db.repository import SQLiteRepository, now_ms
from ..config import FEES  # noqa: F401 - the one fee model (config.py); services.FEES stays importable
from ..market.history import DAY_MS, HistoryService
from ..models import split_item_key

# the shared constants and helpers keep their old names here (goldintel.services.CATALOG_SOURCE, ...)
from ._common import (  # noqa: F401
    AH_TO_VENDOR_MIN_C,
    AH_TO_VENDOR_MIN_ROI,
    TRADE_SUPPLIES,
    POISON_SUPPLIES,
    _DEMAND_RANK,
    _passes,
    _CROSS_MEMO,
    SETTINGS_EPOCH,
    _MEMO_LOCK,
    CATALOG_SOURCE,
    _copy_trust,
    _trust_rows,
    _deposit_risk,
    _competitor_listings,
    DEPOSIT_NOTE,
    _ah_deposit,
    _potential,
    ServicesPart,
)


# ── shared results of the heavy page builders ──────────────────────────────────────────────────────
# Overview and Briefing are built from Crafting, Neutral ⇄ Faction, Flipping, movers and Farming; the
# warmer and the pages build the same things. Each result is kept until new price data lands
# (a new non-auctionhouse.fyi batch or rollup, as the page cache and analysis.data_token count it: GB-111) or
# you change something (SETTINGS_EPOCH, bumped by the server on every save), so one build serves all of
# them instead of each rebuilding (Overview: ~22 s -> a few seconds).
#
# The key is the call's bound signature with defaults applied and dicts/sets/lists frozen (GB-184), so
# flips(m), flips(m, "balanced") and flips(m, "balanced", short_history=None) are one entry, and the
# Crafting page's call (user_costs dict, exclude/prefer sets) is memoised too.
#
# A result is kept and handed out AS IS, never copied (GI-107: two deep copies per computed result and one
# per hit cost more than some builds): every caller treats it as read-only and copies what it changes
# (test_memo_shared.py checks every route with memo_audit()). A caller that must change a result takes
# its own copy (copy.deepcopy, or a shallow {**d} of the level it changes).
import functools as _functools
import hashlib as _hashlib
import inspect as _inspect
import pickle as _pickle
from collections import OrderedDict as _OrderedDict

MEMO_ENABLED = [False]                 # switched on by the running app (api.server.serve), off in tests
MEMO_AUDIT = [False]                   # tests: remember a digest of every kept result (memo_audit)
_MEMO: "_OrderedDict" = _OrderedDict()
_MEMO_TTL_S = 15 * 60
_MEMO_MAX = 48
_MEMO_MAX_BYTES = 64 * 1024 * 1024          # estimated size of everything memoised (GI-051)
_MEMO_ITEM_MAX_BYTES = 16 * 1024 * 1024     # a bigger result is returned, not kept
_MEMO_SIZES: dict = {}
_MEMO_DIGESTS: dict = {}


def bump_settings_epoch() -> None:
    SETTINGS_EPOCH[0] += 1
    with _MEMO_LOCK:
        _MEMO.clear()
        _MEMO_SIZES.clear()
        _MEMO_DIGESTS.clear()
        _CROSS_MEMO.clear()                  # GB-192: the Neutral/Faction evaluation follows your settings too


from ..workers import MEMO_CHANGED as _MEMO_CHANGED  # noqa: E402

if bump_settings_epoch not in _MEMO_CHANGED:      # workers.inputs_changed(): e.g. a third-party sales import
    _MEMO_CHANGED.append(bump_settings_epoch)


def _digest(o) -> str:
    return _hashlib.sha256(_pickle.dumps(o, _pickle.HIGHEST_PROTOCOL)).hexdigest()


def memo_audit() -> list:
    """Memo keys whose kept result changed since it was stored (a caller mutated a shared result).
    Only with MEMO_AUDIT on (tests)."""
    with _MEMO_LOCK:
        items = [(k, v[1]) for k, v in _MEMO.items() if k in _MEMO_DIGESTS]
    return [k for k, v in items if _digest(v) != _MEMO_DIGESTS.get(k)]


def _freeze(v):
    """A hashable stand-in for an argument value (GB-184): equal values give equal keys."""
    if isinstance(v, dict):
        return ("d", tuple(sorted(((_freeze(k), _freeze(x)) for k, x in v.items()), key=repr)))
    if isinstance(v, (set, frozenset)):
        return ("s", tuple(sorted((_freeze(x) for x in v), key=repr)))
    if isinstance(v, list):
        return ("l", tuple(_freeze(x) for x in v))
    if isinstance(v, tuple):
        return ("t", tuple(_freeze(x) for x in v))
    hash(v)                                   # anything else must be hashable as it is (TypeError: not memoised)
    return v


def _memo_key(fn, sig, self, args, kwargs):
    b = sig.bind(self, *args, **kwargs)
    b.apply_defaults()
    bound = tuple((k, _freeze(v)) for k, v in list(b.arguments.items())[1:])
    r = self.repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                      "(SELECT value FROM user_setting WHERE key='rollup_version') v")
    from ..sources.external_read import suppressed
    # suppressed(): a result built inside external_read.own_only() (the in-game data file) is its own entry, so the
    # file never reuses one built with third-party figures on, and the dashboard never gets one built without
    key = (fn.__name__, getattr(self.repo, "cache_id", id(self.repo)), bound,
           (r["b"], r["v"]) if r else None, suppressed(), SETTINGS_EPOCH[0])
    hash(key)
    return key


def bound_args(name: str, market_id, *args, **kwargs) -> dict:
    """The bound arguments of a call to Services.<name> (defaults applied, no self), as the memo and the kept
    results (services/prebuilt.py) key it: flips(m) and flips(m, "balanced") are the same call."""
    fn = getattr(getattr(Services, name), "__wrapped__", getattr(Services, name))
    b = _inspect.signature(fn).bind(None, market_id, *args, **kwargs)
    b.apply_defaults()
    return dict(list(b.arguments.items())[1:])


def _kept(fn, sig, self, args, kwargs):
    """A pre-built result of this call (services/prebuilt.py: kept by the background pre-build after new data),
    when it is current; else None. Only for the prebuilt.NAMES builders, only with the memo on (the running app)."""
    from . import prebuilt
    if (fn.__name__ not in prebuilt.NAMES or not prebuilt.ENABLED[0] or getattr(prebuilt.LOCAL, "off", False)
            or not hasattr(self.repo, "conn")):
        return None
    try:
        b = sig.bind(self, *args, **kwargs)
        b.apply_defaults()
        return prebuilt.load(self.repo, fn.__name__, dict(list(b.arguments.items())[1:]), int(self.clock()),
                             allow_stale=bool(getattr(prebuilt.LOCAL, "stand_ins", False)), with_flag=True)
    except Exception:  # noqa: BLE001 - a kept result is a shortcut, never a reason to fail the page
        return None


def _shared(fn):
    sig = _inspect.signature(fn)

    @_functools.wraps(fn)
    def wrap(self, *args, **kwargs):
        if not MEMO_ENABLED[0]:
            return fn(self, *args, **kwargs)
        try:
            key = _memo_key(fn, sig, self, args, kwargs)
        except TypeError:                       # unhashable argument or a call that doesn't bind: just compute
            return fn(self, *args, **kwargs)
        now = time.monotonic()
        with _MEMO_LOCK:
            hit = _MEMO.get(key)
            if hit and now - hit[0] < _MEMO_TTL_S:
                _MEMO.move_to_end(key)
                return hit[1]
        kept = _kept(fn, sig, self, args, kwargs)
        if kept is not None:
            out, stale = kept
            if stale:
                # stands in while the background pre-build (which runs after new data settles) rebuilds it: never
                # memoised, so the rebuilt result is served as soon as it is kept
                return out
        else:
            out = fn(self, *args, **kwargs)
        from ..memsize import approx_size
        size = approx_size(out)
        if size > _MEMO_ITEM_MAX_BYTES:
            return out
        digest = _digest(out) if MEMO_AUDIT[0] else None
        with _MEMO_LOCK:
            _MEMO[key] = (now, out)
            _MEMO.move_to_end(key)
            _MEMO_SIZES[key] = size
            if digest is not None:
                _MEMO_DIGESTS[key] = digest
            total = sum(_MEMO_SIZES.get(k, 0) for k in _MEMO)
            while len(_MEMO) > 1 and (len(_MEMO) > _MEMO_MAX or total > _MEMO_MAX_BYTES):
                old, _ = _MEMO.popitem(last=False)          # least recently used first
                total -= _MEMO_SIZES.pop(old, 0)
                _MEMO_DIGESTS.pop(old, None)
        return out
    return wrap


from .items import ItemsMixin  # noqa: E402
from .auctions import AuctionsMixin  # noqa: E402
from .flips import FlipsMixin  # noqa: E402
from .crossah import CrossAhMixin  # noqa: E402
from .crafting import CraftingMixin  # noqa: E402
from .signals import SignalsMixin  # noqa: E402
from .guides import GuidesMixin  # noqa: E402
from .farming import FarmingMixin  # noqa: E402
from .overview import OverviewMixin  # noqa: E402
from .ledger import LedgerMixin  # noqa: E402
from .settings import SettingsMixin  # noqa: E402


class Services(ItemsMixin, AuctionsMixin, FlipsMixin, CrossAhMixin, CraftingMixin, SignalsMixin, GuidesMixin,
               FarmingMixin, OverviewMixin, LedgerMixin, SettingsMixin):
    def __init__(self, repo: SQLiteRepository, clock=now_ms) -> None:
        self.repo, self.h, self.clock = repo, HistoryService(repo), clock

    # ── helpers ─────────────────────────────────────────────────────────────
    def default_market(self) -> str | None:
        m = self.repo.get_setting("default_market")
        if m and self.repo.get_market(m):
            return m
        # the house with the most data. Counted from the import log, not the observation table:
        # COUNT(*) over millions of listings took ~45 s and ran on every page load.
        r = self.repo.one(
            """SELECT b.market_id, SUM(b.rows_accepted) n FROM ingest_batch b JOIN market m USING (market_id)
               GROUP BY b.market_id ORDER BY m.provisional ASC, n DESC LIMIT 1""")
        if r is None:
            r = self.repo.one("""SELECT o.market_id FROM auction_observation o JOIN market m USING (market_id)
                                 ORDER BY m.provisional ASC LIMIT 1""")
        return r["market_id"] if r else None

    def house_type(self, market_id: str) -> str:
        m = self.repo.get_market(market_id)
        return m.house_type if m else "unknown"

    def names(self, keys) -> dict[str, str | None]:
        ids = {split_item_key(k)[0] for k in keys}
        info = self.repo.items(ids)
        missing = [i for i in ids if not (info.get(i) or {}).get("name")]
        cat: dict = {}
        for j in range(0, len(missing), 500):        # Forever's own item data (recipe database download)
            chunk = missing[j:j + 500]
            cat.update({r["item_id"]: r["name"] for r in self.repo.query(
                f"SELECT item_id, name FROM catalog_item WHERE item_id IN ({','.join('?' * len(chunk))})", chunk)})
        return {k: (info.get(split_item_key(k)[0]) or {}).get("name") or cat.get(split_item_key(k)[0]) for k in keys}

    def item_meta(self, item_id: int) -> dict:
        return self.repo.items([item_id]).get(item_id) or {}

    # ── maintenance ─────────────────────────────────────────────────────────
    def refresh_rollups(self, since_ms: int | None = None, *, batch_ids: list[int] | None = None,
                        include_provisional: bool = False) -> int:
        """Recompute daily aggregates. With batch_ids, only the (market, item, day) cells those batches
        touched (cheap; used after every import). Provisional Blizzard houses are skipped unless asked:
        nothing reads their rollups until they are matched to one of your markets."""
        prov = "" if include_provisional else \
            " AND market_id NOT IN (SELECT market_id FROM market WHERE provisional=1)"
        if batch_ids is not None:
            if not batch_ids:
                return 0
            rows = []
            for i in range(0, len(batch_ids), 500):
                chunk = batch_ids[i:i + 500]
                rows += self.repo.query(
                    f"SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                    f"WHERE batch_id IN ({','.join('?' * len(chunk))}){prov}", (DAY_MS, *chunk))
        else:
            since = since_ms if since_ms is not None else self.clock() - 2 * DAY_MS
            rows = self.repo.query("SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                                   f"WHERE observed_at >= ?{prov}", (DAY_MS, since))
        # Commit in short slices: other jobs (your addon import above all) get a turn to write in
        # between instead of waiting for the whole rebuild, which can take minutes after a catch-up.
        # In the writer queue (writer.py) as one background job that hands its turn to a waiting user
        # save after each slice: a save waits for at most one slice, not for the whole rebuild.
        from ..writer import WRITER, background
        last = time.monotonic()
        self.repo.pd_batch = True                      # no disk sync per row: commit every 0.25 s
        try:
            with background("rollups", conn=self.repo.conn):
                for r in rows:
                    self.h.rollup_day(r["market_id"], r["item_key"], int(r["day"]))
                    if time.monotonic() - last > 0.25:
                        self.repo.commit()
                        WRITER.handoff(self.repo.conn)
                        last = time.monotonic()
                self.repo.commit()
        finally:
            self.repo.pd_batch = False
        self.repo.commit()
        if rows:
            self.repo.set_setting("rollup_version", self.clock())   # cheap change marker for /api/version
        return len(rows)

    # ── status ──────────────────────────────────────────────────────────────
    def _observations_imported(self) -> int:
        """Listings imported, ever: the import log's counts plus those of the batches maintenance removed from
        it (GB-099)."""
        n = self.repo.one("SELECT IFNULL(SUM(rows_accepted),0) n FROM ingest_batch")["n"]
        return int(n) + int((self.repo.get_setting("ingest_log.pruned") or {}).get("rows_accepted") or 0)

    def status(self, full: bool = True) -> dict:
        """full=False: what every page needs (markets, freshness, counts), kept small and quick.
        full=True adds the Settings page's details (diagnostics, data quality, house matching...)."""
        q = self.repo.one
        # full_at: the newest complete batch of a whole house (or its items/commodities half): the header's "Latest scan"
        # for the selected market (TAB-APPA-001), so a few imported rows don't read as a fresh scan
        last_batches = self.repo.query("SELECT market_id, source, scope, MAX(observed_at) at, "
                                       "MAX(CASE WHEN complete=1 AND scope<>'item-list' THEN observed_at END) full_at, "
                                       "COUNT(*) batches FROM ingest_batch GROUP BY market_id, source, scope ORDER BY at DESC")
        if not full:
            return {
                "now": self.clock(),
                "counts": {"observations": self._observations_imported(),
                           "recipes": q("SELECT COUNT(*) n FROM recipe")["n"],
                           "characters": q("SELECT COUNT(*) n FROM character")["n"]},
                "attribution": {"everloot": bool(self.repo.get_setting("attribution.everloot"))},
                "markets": [m for m in self.repo.query("SELECT * FROM market ORDER BY provisional, market_id")],
                "default_market": self.default_market(),
                "sources": [{"market_id": r["market_id"], "source": r["source"], "at": r["at"], "full_at": r["full_at"]}
                            for r in last_batches],
                "last_addon_import": self.repo.get_setting("last_addon_import"),
                "sample_data": bool(self.repo.get_setting("sample_data", False)),
            }
        return {
            "now": self.clock(),
            "counts": {
                "observations": self._observations_imported(),  # cheap; COUNT(*) scans millions
                "items": q("SELECT COUNT(*) n FROM item")["n"],
                "recipes": q("SELECT COUNT(*) n FROM recipe")["n"],
                "characters": q("SELECT COUNT(*) n FROM character")["n"],
                "transactions": q("SELECT COUNT(*) n FROM gold_transaction")["n"],
                "sessions": q("SELECT COUNT(*) n FROM farming_session")["n"],
            },
            "markets": [m for m in self.repo.query("SELECT * FROM market ORDER BY provisional, market_id")],
            "house_match": self.repo.get_setting("house_match"),
            "default_market": self.default_market(),
            "sources": last_batches,
            "diagnostics": self.repo.query("SELECT * FROM addon_diagnostic ORDER BY check_name"),
            "quality_issues": self.repo.query("SELECT kind, COUNT(*) n FROM data_quality_issue GROUP BY kind"),
            # rows imports refused in the last 7 days, by reason (ingest_rejection was write-only, GB-099)
            "recent_rejections": self.repo.query(
                """SELECT r.reason, COUNT(*) n, MAX(b.observed_at) last_at FROM ingest_rejection r
                   JOIN ingest_batch b ON b.batch_id = r.batch_id WHERE b.observed_at >= ?
                   GROUP BY r.reason ORDER BY n DESC LIMIT 10""", (self.clock() - 7 * 86_400_000,)),
            "attribution": {"everloot": self.repo.get_setting("attribution.everloot")},
            "last_addon_import": self.repo.get_setting("last_addon_import"),
            "ahfyi_backfill": self.repo.get_setting("ahfyi_backfill"),
            "sample_data": bool(self.repo.get_setting("sample_data", False)),
        }


# Every method a part marked @shared gets the memo here, on the facade class (one memo for all parts).
for _part in Services.__mro__[1:]:
    for _name, _fn in list(vars(_part).items()):
        if getattr(_fn, "_memo_shared", False) and _name not in vars(Services):
            setattr(Services, _name, _shared(_fn))
del _part, _name, _fn
