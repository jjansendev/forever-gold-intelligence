"""GoldIntelData.lua: what the in-game addon knows about prices.

Addons can't read files or the network while WoW runs, but WoW loads every file listed in the TOC
at login and on each UI reload (which is what the addon's "Save now" does). So the app writes this
file into Interface/AddOns/GoldIntel/ whenever its data changes; the next reload picks it up.

Per market (faction houses and the Neutral house) it carries, for every item with recent prices:
  "mv,min,dpd,med,sig,..."  market value, current cheapest (copper; blank if no current scan),
                        demand units/day (blank if unknown), N-day median (N up to 30), signal letter,
                        then the trust fields (format minor `vm` 1; companion/trustexport.py): the app's
                        resale (sell quote), buy verdict, confidence, age, basis, flags, N, demand lo80
plus short lists for the AH panel (deals, Neutral/faction flips, vendor flips, the shopping list,
the watchlist) and crafting cost/profit per known recipe. Every number has the same meaning and
caveats as on the dashboard; the file is regenerated, never edited by hand.
"""
from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from pathlib import Path

from .. import atomicfile
from ..db.repository import SQLiteRepository, now_ms
from ..flipping.engine import saved_strategy
from ..market.history import epoch_day
from ..models import clean_name, exact_unit

log = logging.getLogger("goldintel.datafile")
FILE = "GoldIntelData.lua"
# GoldIntelData.lua format (GoldIntelData.v; the addon's Data.lua refuses a newer one with a message).
#   1: up to app 0.10.10.  2: ack[accountKey] = {t=, skip={scan ids}} (was a number); receipt[accountKey].
FORMAT = 2
EXT_VERSION = 1             # GoldIntelData.ext.v: the in-game section contract (companion/ingame/)
SIG = {"BUY_NOW": "B", "SELL_NOW": "S", "STOCKPILE": "K", "AVOID": "A", "HOLD": "H"}
MAX_ITEMS = 8000
_ID = re.compile(r"^\d+$")


def addon_dir(sv_path: str | None) -> Path | None:
    """.../_forever_/WTF/Account/X/SavedVariables/GoldIntel.lua -> .../_forever_/Interface/AddOns/GoldIntel"""
    if not sv_path:
        return None
    p = Path(sv_path).resolve()
    if len(p.parents) < 5:
        return None
    d = p.parents[4] / "Interface" / "AddOns" / "GoldIntel"
    return d if d.is_dir() else None


def _n(v) -> str:
    """Whole copper for the addon. A positive price under 1c per unit (GI-065: 200 units for 37c) is sent as 1c,
    the least the game shows, never 0 (which would read as free)."""
    if v is None:
        return ""
    return "1" if 0 < v < 0.5 else str(int(round(v)))


def _kind(market_id: str) -> str | None:
    tail = market_id.rsplit(".", 1)[-1]
    return tail if tail in ("horde", "alliance", "neutral") else None


MAX_VARIANTS = 400


def variant_prices(repo, market_id: str, today: int) -> dict:
    """Random-suffix variants' prices for the tooltip (GI-033): {itemID: {suffixID: "mv,med,days,age"}}
    with mv = the newest day's market value, med = the median of the daily values (30 days), days = how
    many days that is, age = days since the newest. Only `sfx:` keys: those the game can match from an
    item link (item-string field 7; whether Forever puts the suffix there is client check C-14).
    The most-listed MAX_VARIANTS of the last 14 days."""
    from statistics import median
    keys = [r["item_key"] for r in repo.query(
        "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? AND item_key LIKE '%|sfx:%' "
        "GROUP BY item_key ORDER BY u DESC LIMIT ?", (market_id, today - 14, MAX_VARIANTS))]
    out: dict = {}
    for k in keys:
        base, _, var = k.partition("|sfx:")
        if not base.isdigit() or not var.lstrip("-").isdigit():
            continue
        rows = [r for r in repo.query("SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? "
                                      "AND day>=? AND market_value>0 ORDER BY day", (market_id, k, today - 30))]
        if not rows:
            continue
        vals = [r["market_value"] for r in rows]
        out.setdefault(int(base), {})[int(var)] = (f"{vals[-1]},{round(median(vals))},{len(vals)},"
                                                   f"{max(0, today - rows[-1]['day'])}")
    return out


def export_markets(repo, market_ids: list[str]) -> list[str]:
    """One market per house kind for the file. Per-realm markets (markets.per_realm, off by default
    until C-22): the realm of the character seen most recently, else the regional market; off: the
    regional markets only (realm markets left from a time it was on are not exported)."""
    from ..markets import per_realm
    on = per_realm(repo)
    realm_of = {}
    for mid in market_ids:
        m = repo.get_market(mid)
        realm_of[mid] = getattr(m, "realm", None) if m else None
    current = None
    if on:
        from ..markets import realm_slug
        # the character whose gold the addon saw last (every login records it), else the newest row
        r = repo.one("SELECT c.realm FROM character c JOIN gold_snapshot g USING (character_id) WHERE c.realm<>'' "
                     "ORDER BY g.observed_at DESC LIMIT 1") or repo.one(
            "SELECT realm FROM character WHERE realm<>'' ORDER BY character_id DESC LIMIT 1")
        current = realm_slug(r["realm"]) if r else None
    out: dict[str, str] = {}
    for mid in market_ids:
        kind, realm = _kind(mid), realm_of[mid]
        if not kind or (realm and (not on or realm != current)):
            continue
        # the realm's market beats the regional one; otherwise the later one wins (as before)
        if kind not in out or bool(realm) >= bool(realm_of[out[kind]]):
            out[kind] = mid
    keep = set(out.values())
    return [m for m in market_ids if m in keep]


_HOUSE = re.compile(r"^forever\.[a-z]+\.house-(\d+)$")


def is_provisional_house(repo, market_id: str) -> bool:
    """A Blizzard house not (yet) matched to one of your markets: flagged provisional, or still
    named forever.<region>.house-<id> (some older databases have the flag 0 on those)."""
    if _HOUSE.match(market_id):
        return True
    m = repo.get_market(market_id)
    return bool(m and m.provisional)


def unverified_houses(repo, today: int, have: set[str]) -> dict[str, dict]:
    """House kinds the file has no verified market for -> the provisional Blizzard house shown instead:
    {kind: {"id": market id, "house": Blizzard house id, "of": how many such houses had data}}.

    Blizzard lists 5 houses per faction and the house -> your realm/ruleset mapping is unverified
    (docs/ARCHITECTURE.md "Market identity"; sources/house_match.py pairs them using your own scans).
    Until one is matched the game used to get no market at all for that kind, so every tab was empty.
    Now it gets one house, labelled unverified (markets[kind].uv), never merged with anything: a
    character's home house if one is such a house, else the one with the most recent price history
    (the busiest; ties: the lower house id). Matching later replaces it with your verified market."""
    homes = {r["home_market_id"] for r in repo.query(
        "SELECT home_market_id FROM character WHERE home_market_id IS NOT NULL")}
    cand: dict[str, list] = {}
    for r in repo.query("SELECT market_id, COUNT(*) n FROM price_daily WHERE day>=? GROUP BY market_id", (today - 14,)):
        mid = r["market_id"]
        if not is_provisional_house(repo, mid):
            continue
        m = repo.get_market(mid)
        kind = m.faction if m else None
        if kind not in ("horde", "alliance", "neutral") or kind in have:
            continue
        hm = _HOUSE.match(mid)
        cand.setdefault(kind, []).append((mid in homes, int(r["n"]), -(int(hm.group(1)) if hm else 0), mid))
    out = {}
    for kind, xs in cand.items():
        xs.sort(reverse=True)
        mid = xs[0][3]
        hm = _HOUSE.match(mid)
        out[kind] = {"id": mid, "house": int(hm.group(1)) if hm else 0, "of": len(xs)}
        log.info("datafile: no verified %s market; showing unverified Blizzard house %s (busiest of %d)",
                 kind, mid, len(xs))
    return out


def file_markets(repo, today: int) -> list[tuple[str, str, dict | None]]:
    """[(kind, market id, unverified info or None)]: the markets GoldIntelData.lua carries, one per
    house kind. Verified markets (your addon's, or Blizzard houses matched to them) first
    (export_markets); a kind with none gets an unverified provisional house (unverified_houses)."""
    from ..sources import umbral_market
    if umbral_market.is_on(repo) and not repo.get_setting(umbral_market.ADDON_FILE, True):
        # market.source = "umbral": the game file carries prices built from Umbral Market's data (the owner's
        # decision, 2026-12-13: third-party data throughout the app and the addon), with out["src"] so the addon
        # prints "Data by Umbral Market" wherever they show. umbral.addon_file = false keeps them out: the file
        # then carries your own state only.
        return []
    markets = [r["market_id"] for r in repo.query(
        "SELECT DISTINCT market_id FROM price_daily WHERE day>=? AND market_id NOT LIKE '%.provisional%'", (today - 14,))]
    out: list[tuple[str, str, dict | None]] = []
    for m in export_markets(repo, markets):
        kind = _kind(m)
        if kind and kind not in {k for k, _, _ in out}:
            out.append((kind, m, None))
    for kind, uv in unverified_houses(repo, today, {k for k, _, _ in out}).items():
        out.append((kind, uv["id"], uv))
    return out


MAX_DROPS_PER_SOURCE = 8


def drop_data(repo) -> dict:
    """What mobs and nodes drop, for the addon's tooltips: {"n": {npc: str}, "o": {object: str}} where str
    is "<loot windows>|item:rate:avgQty;..." (avgQty 0 = unknown), plus "c": {npc: average copper a kill}. Only rates with enough loot windows
    to trust (route_value.MIN_SAMPLE); the addon values them with its own prices at the house you're at."""
    from ..farming.route_value import MIN_SAMPLE
    rows = repo.query("SELECT npc_id, object_id, item_id, drop_rate, avg_quantity, sample_size, source FROM loot_table_entry "
                      "WHERE drop_rate IS NOT NULL AND sample_size >= ?", (MIN_SAMPLE,))
    best: dict[tuple[str, int], dict[int, tuple]] = {}
    for r in rows:
        key = ("n", r["npc_id"]) if r["npc_id"] is not None else ("o", r["object_id"])
        if key[1] is None:
            continue
        cur = best.setdefault(key, {}).get(r["item_id"])
        if cur is None or r["sample_size"] > cur[2]:
            best[key][r["item_id"]] = (float(r["drop_rate"]), r["avg_quantity"], int(r["sample_size"]))
    out: dict = {"n": {}, "o": {}}
    # average coin a kill from your own looting: {"c": {npc: copper}}
    from ..farming.route_value import MIN_COIN_KILLS
    coin = {int(r["npc_id"]): round(r["copper"] / r["kills"]) for r in repo.query(
        "SELECT npc_id, SUM(kills) kills, SUM(copper) copper FROM npc_coin GROUP BY npc_id HAVING SUM(kills) >= ?",
        (MIN_COIN_KILLS,))}
    if coin:
        out["c"] = coin
    for (kind, ref), items in best.items():
        top = sorted(items.items(), key=lambda kv: -kv[1][0])[:MAX_DROPS_PER_SOURCE]
        sample = max(v[2] for _, v in top)
        out[kind][int(ref)] = f"{sample}|" + ";".join(
            f"{iid}:{round(rate, 3)}:{round(qty, 2) if qty else 0}" for iid, (rate, qty, _) in top)
    return out


def _raw_value_at(repo, svc, market_id: str, key: str, t: int) -> tuple[int | None, str] | None:
    """(market value, source) of an item's observation at `t` (its newest raw one): the app's "last seen"
    (HistoryService.live_price's last_value and source), not the day's rollup (TAB-PAR-003). One index probe."""
    from ..market.stats import Listing, snapshot_stats
    from ..models import SOURCE_RELIABILITY
    by: dict[str, list] = {}
    for r in repo.query("SELECT source, unit_buyout, stack_buyout, quantity, listing_count FROM auction_observation "
                        "WHERE market_id=? AND item_key=? AND observed_at=? AND unit_buyout IS NOT NULL",
                        (market_id, key, t)):
        by.setdefault(r["source"], []).append(Listing(exact_unit(r["unit_buyout"], r["stack_buyout"], r["quantity"]),
                                                      r["quantity"], r["listing_count"]))
    if not by:
        return None
    src = max(by, key=lambda x: SOURCE_RELIABILITY.get(x, 0))
    h = getattr(svc, "h", None)
    st = snapshot_stats(by[src], h.floor_fraction) if h is not None else snapshot_stats(by[src])
    return (st.market_value if st else None), src


def bulk_items(repo, svc, market_id: str, keys: list[str], sig: dict, now: int,
               trust_out: dict | None = None) -> tuple[dict, int]:
    """Tooltip prices for thousands of items in a few set queries (per-item analyses took minutes on a
    big database): market value and cheapest from the newest scan of each scope (up to 12 h old),
    the median of daily market values (with its true number of days), sales/day, a buy/stockpile signal,
    and the trust fields (companion/trustexport.py: the app's sell quote, verdict, confidence, age,
    basis, flags, demand lo80 + trust; GI-004, GI-040)."""
    from ..market.demand import estimate_market
    from ..market.history import NEWEST_SCAN_MAX_MS
    from ..market.quote import TrustModel
    from ..market.stats import Listing, snapshot_stats
    from . import trustexport as TX
    want = set(keys)
    batches = repo.query("""SELECT scope, MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1
                            AND status='ok' AND source!='ahfyi' AND observed_at BETWEEN ? AND ? GROUP BY scope""",
                         (market_id, now - NEWEST_SCAN_MAX_MS, now))
    listings: dict[str, tuple[int, list]] = {}
    src: dict[str, str | None] = {}
    for b in batches:
        rows = repo.query("SELECT batch_id, source FROM ingest_batch WHERE market_id=? AND scope=? "
                          "AND observed_at=? AND complete=1", (market_id, b["scope"], b["t"]))
        ids = [r["batch_id"] for r in rows]
        if not ids:
            continue
        bsrc = rows[0]["source"]
        for r in repo.query(f"SELECT item_key, unit_buyout, stack_buyout, quantity, listing_count FROM auction_observation "
                            f"WHERE batch_id IN ({','.join('?' * len(ids))}) AND unit_buyout IS NOT NULL", ids):
            k = r["item_key"]
            if k not in want:
                continue
            cur = listings.get(k)
            if cur is None or cur[0] < b["t"]:
                listings[k] = (b["t"], [])
                src[k] = bsrc
                cur = listings[k]
            if cur[0] == b["t"]:
                cur[1].append(Listing(exact_unit(r["unit_buyout"], r["stack_buyout"], r["quantity"]),  # GI-065
                                      r["quantity"], r["listing_count"]))
    today = now // 86_400_000
    hist: dict[str, list[tuple[int, int]]] = {}
    units: dict[str, list[int]] = {}
    snaps: dict[str, int] = {}
    # the app's 30-day window (HistoryService.summary: day > today-30), with auctionhouse.fyi's days where the
    # house has none of its own: the tooltip's "N-day median" is the Item page's (TAB-PAR-003, TAB-GAMEB-004)
    for r in repo.query("SELECT item_key, day, market_value, units_listed, snapshots FROM price_daily WHERE market_id=? "
                        "AND day > ? AND day <= ? AND market_value > 0 ORDER BY day", (market_id, today - 30, today)):
        k = r["item_key"]
        if k in want:
            hist.setdefault(k, []).append((r["day"], r["market_value"]))
            units.setdefault(k, []).append(r["units_listed"] or 0)
            if r["day"] == today:
                snaps[k] = r["snapshots"] or 1          # snapshots today: the 24 h sample, from the rollup
    ext_days: dict[str, list[tuple[int, int]]] = {}
    for r in repo.query("SELECT item_key, day, last FROM external_daily WHERE source='ahfyi' AND market_id=? "
                        "AND day > ? AND day <= ? AND last IS NOT NULL", (market_id, today - 30, today)):
        if r["item_key"] in want:
            ext_days.setdefault(r["item_key"], []).append((r["day"], r["last"]))
    for k, ev in ext_days.items():
        own = {d for d, _ in hist.get(k, [])}
        add = [(d, v) for d, v in ev if d not in own]
        if add:
            hist[k] = sorted(hist.get(k, []) + add)
    # Gold Intel's own inference only: third-party sales figures (sources/external_sales.py) are never written to
    # the addon data file (terms: attribution wherever they appear; build() runs in own_only() as well, and
    # tests/test_external_sales.py guards it)
    dem = estimate_market(repo, market_id, now, keys=want, external=False)
    model = TrustModel(repo, getattr(svc, "h", None), market_id, now)
    rows_t: dict[int, tuple[list, dict]] = {}
    latest = 0
    from statistics import median as _median
    from ..market.prefetch import scope
    with scope(repo, market_id, keys, now):        # the per-item reads below, per house in bulk (GB-048)
        for k in keys:
            st = snapshot_stats(listings[k][1], svc.h.floor_fraction) if k in listings else None
            hv = hist.get(k) or []
            if (st is None or st.market_value is None) and len(hv) < 3:
                continue
            us = units.get(k)
            t = TX.item_trust(model, k, st=st if st and st.market_value is not None else None,
                              observed_at=listings[k][0] if k in listings else None, source=src.get(k), hv_days=hv,
                              units_usual=_median(us) if us else None, snapshots=snaps.get(k, 1), demand=dem.get(k), now=now,
                              seen_at=lambda k=k: repo.latest_snapshot_time(market_id, k, now),
                              last_seen=lambda t, k=k: _raw_value_at(repo, svc, market_id, k, t))
            mv, med = t["mv"], t["med"]
            if mv is None and med is None:
                continue
            s = sig.get(k)
            if not s and mv and med and len(hv) >= 14 and mv <= 0.8 * med:
                s = "STOCKPILE"
            rows_t[int(k)] = ([_n(mv), _n(st.min_unit if st else None), _n((dem.get(k) or {}).get("units_per_day")),
                               _n(med), SIG.get(s, "")], t)
            if k in listings:
                latest = max(latest, listings[k][0])
    tr = TX.house_defaults(t for _, t in rows_t.values())
    items = {iid: TX.item_row(legacy, t, latest, now, _n, tr) for iid, (legacy, t) in rows_t.items()}
    if trust_out is not None:
        trust_out["tr"] = tr
    return items, latest


def newest_scan(repo, market_id: str, now: int) -> int:
    """The newest complete scan of a house, however old (TRU-014: the game always shows how old it is)."""
    r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 AND status='ok' "
                 "AND source!='ahfyi' AND observed_at<=?", (market_id, now))
    return int(r["t"] or 0) if r else 0


class BuildMemo:
    """The Services of one data-file build, with the heavy per-house lists computed once.

    The core file (deals, cross, vendor flips, recipes) and the in-game sections (ext.deals,
    ext.crafting) ask for the same lists per house; without this each was computed twice per house
    (flips alone ~0.8 s per house on dv2). Calls are keyed by their bound arguments with defaults
    applied, so flips(m) and flips(m, "balanced") are one call. The first caller gets the result, a
    pristine copy is kept (pickled) and every later caller gets its own copy (callers may change what they
    get: GI-107). A call that raises is not kept. Everything else goes straight to the Services."""
    SHARED = ("flips", "cross_ah", "vendor_flips_both", "crafting")

    def __init__(self, svc) -> None:
        self._svc = svc
        self._memo: dict = {}
        self.computed: dict[str, int] = {}
        self.reused: dict[str, int] = {}

    def __getattr__(self, name: str):
        attr = getattr(self._svc, name)
        if name not in self.SHARED or not callable(attr):
            return attr
        import copy
        import inspect
        import pickle
        sig = inspect.signature(getattr(type(self._svc), name))

        def call(*args, **kwargs):
            try:
                b = sig.bind(self._svc, *args, **kwargs)
                b.apply_defaults()
                key = (name, tuple(b.arguments.items())[1:])
                hash(key)
            except TypeError:                 # unhashable or unexpected arguments: just compute
                return attr(*args, **kwargs)
            if key in self._memo:
                self.reused[name] = self.reused.get(name, 0) + 1
                kept = self._memo[key]
                return pickle.loads(kept[1]) if kept[0] else copy.deepcopy(kept[1])
            out = attr(*args, **kwargs)
            try:                              # a pickle round trip is ~3x cheaper than deepcopy here
                self._memo[key] = (True, pickle.dumps(out, pickle.HIGHEST_PROTOCOL))
            except (pickle.PicklingError, TypeError, AttributeError):
                self._memo[key] = (False, copy.deepcopy(out))
            self.computed[name] = self.computed.get(name, 0) + 1
            return out
        return call


# settings the game uses that change no price data: a change rebuilds the file on the writer's next cycle
# (TAB-PAR-002: reserve, disenchant rates, the flip strategy and the watchlist waited for the next price batch)
GAME_SETTINGS = ("reserve", "capital", "de.my_rates", "de.min_n", "flip_strategy")


def watch_signature(repo) -> tuple:
    """A cheap fingerprint of the watchlist (adds and removals change it)."""
    try:
        r = repo.one("SELECT COUNT(*) n, MAX(created_at) t, TOTAL(LENGTH(market_id) + LENGTH(item_key)) l FROM watchlist")
        return (r["n"], r["t"], r["l"]) if r else ()
    except Exception:  # noqa: BLE001 - no watchlist table yet
        return ()



OPP_ROWS = 30
_OPP_KIND = {"flip": "f", "cross": "x", "craft": "c", "disenchant": "d", "vendor_ah": "v", "ah_vendor": "a",
             "swing": "s", "shuffle": "u"}


def _house_letter(m: str | None) -> str:
    if m == "vendor":
        return "v"
    if not m:
        return ""
    for k in ("neutral", "alliance", "horde"):
        if m.endswith("." + k):
            return k[0]
    return "?"


# the eligibility gates (opportunity/eligibility.GATES) as one letter each, for the in-game "outside your limits" marker
_GATE_LETTER = {"profit": "p", "risk_adjusted": "k", "capital": "g", "trade_share": "s", "access_buy": "b",
                "access_sell": "o", "recipe": "r", "level": "l", "days": "d", "confidence": "c", "fresh": "f"}
BEST_N = 5                      # the Trading Desk's "Best actions now" (GET /api/opportunities/best, n = 5)


def best_marks(svc, market_id: str) -> tuple[dict[str, int], dict[str, str], list[dict]]:
    """The Trading Desk's "Best actions now" for this house (services/opportunities.best_actions with the saved
    preferences, as the dashboard calls it with no query): {board id: rank 1..BEST_N}, {board id: failed gate
    letters} for the rows that fail one of your limits, and the action rows themselves (full board rows)."""
    from ..services import opportunities as opp
    b = opp.best_actions(svc, market_id, BEST_N)
    acts = list(b.get("actions") or [])
    ranks = {a["id"]: i + 1 for i, a in enumerate(acts)}
    failed = {}
    for x in b.get("ineligible") or []:
        letters = "".join(_GATE_LETTER[g] for g in (x.get("failed") or []) if g in _GATE_LETTER)
        failed[x["id"]] = letters or "?"
    return ranks, failed, acts


def opportunity_rows(svc, market_id: str, kind: str) -> list[dict]:
    """The Opportunities board's best rows for the in-game Home list (services/opportunities.py): the stored
    build when it is current (opportunities.board_for), else built (and stored) here. Compact keys:
    k kind, id item (or recipe), n name, pl plan, p profit, g gold/day, dy days, w worst likely, cf confidence
    (percent: the row's conf_effective, the figure the dashboard shows; absent when unknown), ag minutes old and st 1 when stale (past
    12 h), at / to where to buy / sell (n/a/h house, v vendor), and for rows with a cart line q units, b price limit.
    Overhaul slice 4 (additive; older addons ignore them): ri the board's recommendation id (the dashboard's row
    id, "<kind>:<key>:<buy>><sell>"), ba the row's place in the Trading Desk's "Best actions now" (1..5), nx the
    letters of the limits it fails (_GATE_LETTER: "f" stale prices, "c" confidence, ...), rk the board rank of a
    best action appended after the first OPP_ROWS rows. The rows stay in the board's order (gold per day)."""
    from ..services import opportunities as opp
    board = opp.board_for(svc, market_id, svc.clock())     # the dashboard's board, aged to now (one confidence)
    try:
        ranks, failed, acts = best_marks(svc, market_id)
    except Exception as e:  # noqa: BLE001 - the marks are extra; the board goes without them
        log.warning("datafile best actions %s: %s", market_id, e)
        ranks, failed, acts = {}, {}, []
    all_rows = board.get("rows", [])
    picked = list(all_rows[:OPP_ROWS])
    shown = {r.get("id") for r in picked}
    pos = {r.get("id"): i + 1 for i, r in enumerate(all_rows)}
    for a in acts:                                          # a best action ranked below the first rows by gold/day
        if a["id"] not in shown:
            picked.append(next((r for r in all_rows if r.get("id") == a["id"]), a))
            shown.add(a["id"])
    out = []
    for i, r in enumerate(picked):
        try:
            rid = int(str(r["item_key"]).split("|")[0])
        except (TypeError, ValueError):
            continue
        row = {"k": _OPP_KIND.get(r["kind"], "?"), "id": rid, "ri": r["id"], "n": r.get("name") or "", "pl": r.get("plan") or "",
               "p": int(r["profit"]), "g": int(r["gpd"]), "dy": round(float(r["days"]), 1), "w": int(r["p10"])}
        # the confidence every surface shows: aged to now (opportunities.freshen), never the build's figure; none
        # known: no cf at all, so the game says "Unrated" (never a made-up 0%)
        conf = r.get("conf_effective", r.get("conf"))
        if conf is not None:
            row["cf"] = int(round(float(conf) * 100))
        row["at"], row["to"] = _house_letter(r.get("buy_at")), _house_letter(r.get("sell_at"))
        age_s = (r.get("conf_basis") or {}).get("age_s")
        if age_s is not None:
            row["ag"] = int(age_s // 60)             # minutes old when the file was written (as the deals rows' ag)
        if r.get("stale"):
            row["st"] = 1                            # past the 12 h a scan stays current: the game says "stale"
        c = r.get("cart")
        if c:
            row["q"], row["b"] = int(c.get("q") or 0), int(round(float(c.get("max") or 0)))
        if r["id"] in ranks:
            row["ba"] = ranks[r["id"]]
        if r["id"] in failed:
            row["nx"] = failed[r["id"]]
        if i >= OPP_ROWS:
            rk = pos.get(r["id"])
            if rk:
                row["rk"] = rk
        out.append(row)
    return out

def build(svc, now: int | None = None) -> dict:
    """The in-game data file. Built entirely with third-party sales figures off (sources/external_read.own_only, this
    thread): every demand rate, days to sell, sell-through, ranking and "theoretical" mark in it is Gold Intel's own
    inference, whatever the external-sales settings (the provider terms need a visible credit wherever their figures
    appear; the game shows none). Memoised results built with the figures on are not reused inside (their keys carry
    the flag). tests/test_external_sales.py: the file with figures stored and both sources on equals the file with
    them off."""
    from ..sources.external_read import own_only
    with own_only():
        return _build(svc, now)


def _build(svc, now: int | None = None) -> dict:
    if not isinstance(svc, BuildMemo):
        svc = BuildMemo(svc)                  # one computation per list and house for the whole build
    now = now or svc.clock()
    repo = svc.repo
    today = epoch_day(now)
    from .importer import ack_for_addon
    from .trustexport import FORMAT_MINOR, observed, row_fields
    out: dict = {"v": FORMAT, "vm": FORMAT_MINOR, "t": now // 1000, "markets": {}, "vendor": {},
                 "ext": {"v": EXT_VERSION}, "ack": ack_for_addon(repo)}
    # disenchant bands for the tooltip / verdict (Data.lua D.disenchant): the rates every app value uses, i.e.
    # your own per band where you have them (disenchanting/rates.py), per band only (never per item)
    from ..disenchanting.rates import rated_table_for
    de_table = rated_table_for(repo, now)
    de_mats = sorted({m for mats in de_table.mats.values() for m, _ in mats})
    if de_table:
        out["de"] = {"bands": de_table.export(), "ench": svc.has_enchanter()}
    out["drops"] = drop_data(repo)
    from ..update.appupdate import REPO_ROOT, toc_version
    av = toc_version(REPO_ROOT)
    if av:                       # the addon version the app installs, so the game can say when to /reload or restart
        last = repo.get_setting("app_update_result") or {}
        out["addon"] = {"v": av, "restart": bool((last.get("addon") or {}).get("restart_wow"))}
    out["app"] = f"http://127.0.0.1:{int(os.environ.get('GOLDINTEL_PORT') or 8765)}"     # for "Show in the app"
    out.update(user_state(svc, now))
    from ..sources import umbral_market as _um
    if _um.is_on(repo) and repo.get_setting(_um.ADDON_FILE, True):
        # the credit the addon prints wherever these prices show (Data.lua D.sourceCredit); in game a link
        # cannot be clicked, so the site is spelled out
        out["src"] = {"id": _um.SOURCE, "t": "Data by Umbral Market", "u": "umbralmarket.com/forever"}
    from ..sources import forever_ah as _fa
    if _fa.mode_on(repo):
        # Forever AH is the price source: its credit (its API page asks for "Forever AH" and Blizzard's Battle.net API)
        out["src"] = {"id": _fa.SOURCE, "t": "Auction data from Forever AH · Blizzard Battle.net API", "u": "forever-ah.com"}
    for kind, m, uv in file_markets(repo, today):
        keys = [r["item_key"] for r in repo.query(
            "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? GROUP BY item_key "
            "ORDER BY u DESC LIMIT ?", (m, today - 30, MAX_ITEMS)) if _ID.match(r["item_key"])]
        keys += [str(i) for i in de_mats if str(i) not in set(keys)]      # disenchant values need the materials
        try:
            fl = svc.flips(m, saved_strategy(repo))     # the Flipping page's saved strategy (TAB-PAR-001)
        except Exception as e:  # noqa: BLE001 - one failing list must not cost the whole file
            log.warning("datafile flips %s: %s", m, e)
            fl = {"opportunities": [], "signals": []}
        sig = {s["item_key"]: s["signal"] for s in fl["signals"]}
        trust: dict = {}
        items, latest = bulk_items(repo, svc, m, keys, sig, now, trust)
        # t: the newest scan of the house, however old (TRU-014); cur=0: none is current (<= 12 h)
        mk: dict = {"id": m, "t": max(latest, newest_scan(repo, m, now)) // 1000, "cur": 1 if latest else 0,
                    "items": items, "tr": trust.get("tr") or {},
                    "deals": [{"id": int(o["item_key"]), "n": o.get("name") or "", "b": o["buy_below"],
                               "u": o["units_available"], "s": o["expected_resale_unit"], "p": o["expected_net_profit"],
                               **({"pv": 1} if o.get("provisional") else {}), **row_fields(o), **observed(o, now)}
                              for o in [x for x in fl["opportunities"] if not x.get("demoted")][:25]
                              if _ID.match(o["item_key"])],
                    "watch": [int(r["item_key"]) for r in repo.query("SELECT item_key FROM watchlist WHERE market_id=?", (m,))
                              if _ID.match(r["item_key"])]}
        if uv:          # not matched to your market: the game labels it (Data.lua D.unverified)
            mk["uv"], mk["uvn"] = uv["house"], uv["of"]
        try:
            opp_rows = opportunity_rows(svc, m, kind)
            if opp_rows:
                mk["opp"] = opp_rows
        except Exception as e:  # noqa: BLE001 - the board is extra; the file goes without it
            log.warning("datafile opportunities %s: %s", m, e)
        try:
            vars_ = variant_prices(repo, m, today)
            if vars_:
                mk["vars"] = vars_
        except Exception as e:  # noqa: BLE001 - variant prices are extra; the file goes without them
            log.warning("datafile variants %s: %s", m, e)
        if kind != "neutral":
            try:
                cx = svc.cross_ah(m)["opportunities"][:30]
            except Exception as e:  # noqa: BLE001
                log.warning("datafile cross %s: %s", m, e)
                cx = []
            mk["cross"] = [{"id": int(o["item_key"]), "n": o.get("name") or "",
                            "from": "n" if o["direction"].startswith("neutral") else kind[0],
                            "b": o["buy_below"], "s": o["sell_unit"], "u": o["units"], "p": o["profit"],
                            **({"th": 1} if o.get("theoretical") else {}), **row_fields(o), **observed(o, now)}     # th: no demand evidence (GI-013)
                           for o in cx if _ID.match(o["item_key"])]
        try:
            vf = svc.vendor_flips_both(m)
        except Exception as e:  # noqa: BLE001
            log.warning("datafile vendor %s: %s", m, e)
            vf = {"vendor_to_ah": [], "ah_to_vendor": []}
        mk["vendorFlips"] = [{"id": int(o["item_id"]), "n": o.get("name") or "", "v": o.get("vendor_source") or "",
                              "c": o.get("vendor_price") or 0, "s": o.get("ah_value") or 0, "p": o.get("profit_per_unit") or 0}
                             for o in (vf.get("vendor_to_ah") or [])[:15] if o.get("item_id")]
        mk["toVendor"] = [{"id": int(o["item_id"]), "n": o.get("name") or "", "b": o.get("max_unit") or o.get("cheapest") or 0,
                           "s": o.get("vendor_sell") or 0, "u": o.get("units") or 0}
                          for o in (vf.get("ah_to_vendor") or [])[:15] if o.get("item_id")]
        shop = shopping_for(svc, m)
        if shop is not None:
            mk["shopping"] = shop
        try:
            # the same call as the Crafting tab (BuildMemo shares it); this list keeps the recipes
            # your characters have (D.recipe / D.craftFor in game: "your best recipe for this item")
            cr = [r for r in svc.crafting(m, catalog=True)["all"] if r.get("recipe_source") != "catalog"]
        except Exception as e:  # noqa: BLE001
            log.warning("datafile crafting %s: %s", m, e)
            cr = []
        rec = {}
        for r in cr:
            if r.get("complete") and r.get("material_cost") is not None:
                out_id = (r.get("outputs") or [{}])[0].get("item_id") or 0
                # cost,profit,output[,conf %,code,age min]: the craft's weakest leg (market/quote.py combine)
                tf = row_fields(r) if r.get("conf") is not None else None
                rec[int(r["recipe_id"])] = (f"{int(r['material_cost'])},{int(r['profit'] or 0)},{int(out_id)}"
                                            + (f",{tf['cf']},{tf['fl']},{tf.get('ag', '')}" if tf else ""))
        mk["recipes"] = rec
        out["markets"][kind] = mk
    # "Vendor sells for": unlimited stock at a gold price only (GI-044: not limited-stock items, not 0c tokens).
    # Per unit and from each vendor's latest price, as the app shows it (GB-030: a 200-arrow purchase price
    # was sent as the unit price, and the MIN over every observation ever)
    for iid, (per, _src, _at) in repo.vendor_buy_prices().items():
        if per:
            out["vendor"][int(iid)] = int(per)
    _extras(svc, now, out)
    return out


def _extras(svc, now: int, out: dict) -> None:
    """Extension point: every module in companion/ingame/ writes its section under out["ext"][name]
    only (versioned, size-budgeted, read-only view of the rest; docs/INGAME_TABS.md). One failing
    costs only its section."""
    from . import ingame
    houses = {k: mk.get("id") for k, mk in (out.get("markets") or {}).items()}
    out["ext"], report = ingame.build_sections(svc, now, houses, out, ext_version=EXT_VERSION)
    global LAST_SECTIONS
    LAST_SECTIONS = dict(report.sections)      # the child build returns it to the app's log (GB-081)
    for name, r in report.sections.items():
        log.info("datafile section %s: %s", name, r)


LAST_SECTIONS: dict = {}


def log_sections(sections: dict, where: str = "") -> None:
    """The in-game sections' build report in the server log: failures and over-budget as warnings."""
    for name, r in (sections or {}).items():
        if not isinstance(r, dict):
            continue
        if not r.get("ok"):
            log.warning("datafile section %s failed%s: %s", name, where, r.get("err"))
        elif r.get("warn"):
            log.warning("datafile section %s over budget%s: %s", name, where, r.get("warn"))
        else:
            log.info("datafile section %s%s: %s bytes", name, where, r.get("bytes"))


def shopping_for(svc, market_id: str) -> list | None:
    """The shopping list's buys at one house (None: no list, or it couldn't be priced)."""
    repo = svc.repo
    wants = [(int(w["rid"]), int(w["n"])) for w in (repo.get_setting("shopping.list") or [])
             if str(w.get("rid", "")).isdigit() and int(w.get("n") or 0) > 0]
    if not wants:
        return None
    try:
        # use_held=False: the game subtracts what the character holds from its live bags itself
        sl = svc.shopping_list(market_id, wants, craft_intermediates=bool(repo.get_setting("shopping.craft", True)),
                               use_held=False)
        from .trustexport import row_fields
        return [{"id": int(x["item"]), "q": x["qty"], "max": x.get("max_unit") or 0,
                 "src": x.get("source") or "", **(row_fields(x) if x.get("source") == "AH" else {})} for x in sl["buy"]]
    except Exception as e:  # noqa: BLE001
        log.warning("datafile shopping %s: %s", market_id, e)
        return None


# Top-level keys that come from what you set in the app (cart, rules, plans), not from prices.
# Sending the cart rewrites only these into the last full build: seconds, not minutes.
USER_KEYS = ("ack", "receipt", "mailPlan", "cart", "cartDone", "cartFit", "cartRev", "cap", "post", "cb", "xs", "snipe", "route", "fees", "durations")


def _safe_int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return None


def _cart_var(v) -> dict:
    """A variant cart line's fields for the game (TAB-APPB-008): v = the variant key (the line is that
    variant, not the plain item); sx = its random suffix id when the game can read it from an item link
    (an `sfx:` key; AHPanel.lua buys and counts only that suffix there). Blizzard bonus-id variants (bz:)
    carry v only."""
    if not isinstance(v, str) or not v:
        return {}
    out: dict = {"v": v[:80]}
    if v.startswith("sfx:"):
        try:
            out["sx"] = int(v[4:])
        except ValueError:
            pass
    return out


def user_state(svc, now: int) -> dict:
    repo = svc.repo
    from .importer import ack_for_addon, receipts_for_addon
    out: dict = {"ack": ack_for_addon(repo)}
    rc = receipts_for_addon(repo)
    if rc:
        out["receipt"] = rc             # what the last import stored / skipped, shown in game
    mp = mail_plan(repo)
    if mp:
        out["mailPlan"] = mp
    from .importer import CART_DONE_SETTING
    done = repo.get_setting(CART_DONE_SETTING) or {}
    if done:                   # in-game cart additions the app deleted or refused: the game drops them (GI-068)
        out["cartDone"] = sorted(done)
    cart = repo.get_setting("cart") or []
    if cart:
        # house kinds as the addon names them: neutral | alliance | horde
        # g = group (why you're buying it), w = short note (recipe, event...); at may be "vendor"
        out["cart"] = [{"k": c["k"], "id": int(c["id"]), "q": int(c["q"]), "max": int(c["max"]), "at": c["from"],
                        "to": c.get("to") or "", "s": int(c.get("sell") or 0), "g": c.get("group") or "cross",
                        **({"w": c["why"]} if c.get("why") else {}),
                        **_cart_var(c.get("var")),
                        **({"q0": int(c["q0"])} if isinstance(c.get("q0"), int) and c["q0"] > int(c["q"]) else {})}
                       for c in cart]
        # Send to game with "Fit to my capital" on: the split's quantities (q; the line's own in q0)
        from ..cartalloc import FIT_SEND_SETTING, apply_snapshot
        snap = repo.get_setting(FIT_SEND_SETTING)
        if apply_snapshot(out["cart"], snap):
            out["cartFit"] = {"mode": str(snap.get("mode") or "best"), "capital": _safe_int(snap.get("capital")) or 0,
                              "at": (_safe_int(snap.get("at")) or 0) // 1000}
        from .cartsync import current_rev
        out["cartRev"] = current_rev(repo)       # which cart this file holds (/gi diag; the Cart page's note)
        # GB-006: what the game reported bought of each line goes back with it, so a session that had
        # no usable data file (and so lost its own counter) doesn't ask to buy the whole line again
        # p: expected profit per unit (cartcheck.profit_of, the Cart page's figure), for "Fit to my gold" in
        # game (CartFit.lua: the same split as cartalloc.py); left out when there is no estimate
        from ..cartcheck import profit_of
        for row, c in zip(out["cart"], cart):
            pu = profit_of(c)[0]
            if pu is not None:
                row["p"] = int(pu)
        bought = repo.get_setting("cart.bought") or {}
        for row in out["cart"]:
            b = _safe_int(bought.get(row["k"]))
            if b and b > 0:
                row["bought"] = min(b, row["q"])      # AHPanel.lua reads c.bought (the larger count wins)
        try:                     # per-row confidence and age where it's bought (TRU-016)
            from .trustexport import cart_trust, market_ids
            for i, f in cart_trust(svc, cart, market_ids(repo, epoch_day(now)), now).items():
                out["cart"][i].update(f)
        except Exception as e:  # noqa: BLE001 - the cart still goes to the game without them
            log.warning("datafile cart trust: %s", e)
    reserve = _safe_int(repo.get_setting("reserve"))
    if reserve and reserve > 0:            # the capital planner's reserve: Fit to my gold keeps it (CartFit.lua)
        out["cap"] = {"reserve": reserve}
    from .. import posting
    from ..fees import for_addon as fees_for_addon
    out["fees"] = fees_for_addon()               # the AH cut table (fees.py is the one source, GI-061)
    from ..market import durations
    out["durations"] = durations.for_addon(repo)  # duration codes -> hours, and whether that's assumed (GI-015)
    try:                         # the deposit: where the reported formula fits YOUR learned deposits (estimate only)
        from ..market import deposit_estimate as dep_est
        tab = durations.table(repo)
        fitd = dep_est.fit(repo, tab["hours"], tab["source"])
        ok_h = {ht: sorted(int(h) for h, d in (v.get("durations") or {}).items() if d.get("checked"))
                for ht, v in fitd["houses"].items() if v.get("verdict") == dep_est.FITS}
        out["dep"] = {"r": {str(h): r for h, r in dep_est.REPORTED_RATES.items()}, "nx": dep_est.REPORTED_NEUTRAL_FACTOR,
                      "min": dep_est.REPORTED_MIN_COPPER, "fit": {ht: ok_h.get(ht, []) for ht in dep_est.HOUSE_TYPES}}
    except Exception:  # noqa: BLE001 - no estimate is a valid answer: the addon shows the deposit as unknown
        log.warning("deposit fit for the game file failed", exc_info=True)
    out["post"] = posting.for_addon(posting.load(repo), saved=repo.get_setting(posting.SETTING) is not None)
    try:                         # posting v2: cost basis (floor) and expiries in a row (stop reposting)
        out.update(posting.for_addon_v2(svc, now))
    except Exception as e:  # noqa: BLE001 - must not cost the whole file
        log.warning("datafile posting v2: %s", e)
    if repo.get_setting(posting.SNIPER_SETTING):
        out["snipe"] = posting.sniper_load(repo)
    act = repo.get_setting("route.active")
    if act:
        try:
            d = svc.farm_route(None, int(act["map_id"]), [tuple(x) for x in act["refs"]], w=act.get("w"), h=act.get("h"),
                               speed=act.get("speed"))
            if d.get("stops"):
                rt = d["route"]
                out["route"] = {"map": int(act["map_id"]), "name": act.get("name") or "", "zone": d.get("zone") or "",
                                "yards": d.get("map_yards") or [0, 0], "loopYards": rt.get("distance_yards") or 0,
                                "minutes": rt.get("minutes_per_loop") or 0,
                                "stops": [[s["x"], s["y"], s["spots"], s["what"]] for s in d["stops"]],
                                "set": int((act.get("set_at") or 0) // 1000)}
        except Exception as e:  # noqa: BLE001
            log.warning("datafile route: %s", e)
    return out


def cache_path(db_path: str) -> Path:
    """The last full build, kept beside the database so a cart send can reuse it."""
    return Path(str(db_path) + ".addondata.json")


def _replace_atomically(path: Path, data: bytes) -> None:
    """Write beside `path` under a name of its own, then swap it in (GI-064: the writers in this process
    and the child build used to share one `.tmp`, so two at once could swap in a torn file). Flushed to
    disk before the swap, so a crash can't leave an empty file under the real name (GB-150)."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        atomicfile.replace(tmp, path)               # Windows: retried while the game has it open
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


CACHE_INT_KEYS = "_ik"      # in the JSON cache: the paths of the dicts whose keys were ints (GI-105)


def _int_key_paths(o, path: list, out: list) -> None:
    if isinstance(o, dict):
        if any(isinstance(k, int) and not isinstance(k, bool) for k in o):
            out.append(list(path))
        for k, v in o.items():
            if isinstance(v, (dict, list)):
                _int_key_paths(v, path + [str(k)], out)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, (dict, list)):
                _int_key_paths(v, path + [i], out)


def save_cache(db_path: str, data: dict) -> None:
    """The full build as JSON, for the quick write. JSON makes every key a string, so the paths of the
    maps the build keyed by number (items, recipes, vendor, drops, variant maps, any section's own)
    go with it under CACHE_INT_KEYS: loading puts back exactly those keys, nothing else (GI-105)."""
    import json as _json
    paths: list = []
    _int_key_paths(data, [], paths)
    body = {**data, CACHE_INT_KEYS: paths}
    _replace_atomically(cache_path(db_path), _json.dumps(body, separators=(",", ":")).encode("utf-8"))


def load_cache(text: str) -> dict:
    """A save_cache file back to the build it came from (the numeric keys ints again). A cache from an
    older app (no CACHE_INT_KEYS) falls back to converting every all-digit key (_int_keys)."""
    import json as _json
    data = _json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a data file cache")
    paths = data.pop(CACHE_INT_KEYS, None)
    if not isinstance(paths, list):
        return _int_keys(data)
    for path in sorted(paths, key=len, reverse=True):       # inner maps first: their path names the parent's keys
        node = data
        try:
            for step in path:
                node = node[step]
        except (KeyError, IndexError, TypeError):
            log.warning("addon data cache: int-key path %r not found; left as is", path)
            continue
        if isinstance(node, dict):
            fixed = {(int(k) if isinstance(k, str) and k.lstrip("-").isdigit() and str(int(k)) == k else k): v
                     for k, v in node.items()}       # "007" was never an int key: it stays a string
            node.clear()
            node.update(fixed)
    return data


def _int_keys(o):
    """Legacy caches (before GI-105): every all-digit string key back to an int. JSON turns the build's
    numeric keys (item, recipe and vendor maps) into strings; the addon looks them up by number."""
    if isinstance(o, dict):
        return {(int(k) if isinstance(k, str) and k.isdigit() else k): _int_keys(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_int_keys(v) for v in o]
    return o


def _shift_field(row: str, i: int, shift_s: int) -> str:
    """Field i (0-based) of a comma row is an age in minutes at the build: make it the age at the
    build + shift_s seconds (blank stays blank: that row is dated by the house's newest scan)."""
    f = row.split(",")
    if len(f) <= i or not f[i].isdigit():
        return row
    f[i] = str((int(f[i]) * 60 + shift_s) // 60)
    return ",".join(f)


def rebase_ages(data: dict, shift_s: int) -> None:
    """Every `ag` under markets counts minutes back from the file's `t` (Data.lua D.rowAge: ag * 60 +
    the file's age). The quick write keeps those rows from the full build but moves `t` on by shift_s,
    so without this an item, recipe, deal or Neutral/Faction row looked shift_s younger in game. The
    cache keeps the build's own ages, so repeated quick writes never add up. Shopping rows are rebuilt
    at the quick write and the cart is user state: neither is touched."""
    if shift_s <= 0:
        return
    for mk in (data.get("markets") or {}).values():
        if not isinstance(mk, dict):
            continue
        items = mk.get("items")
        if isinstance(items, dict):            # mv,min,dpd,med,sig,code,lo,cf,days,ag,rs
            for k, row in items.items():
                if isinstance(row, str) and row.count(",") >= 9:
                    items[k] = _shift_field(row, 9, shift_s)
        recs = mk.get("recipes")
        if isinstance(recs, dict):             # cost,profit,output,conf,code,ag
            for k, row in recs.items():
                if isinstance(row, str) and row.count(",") >= 5:
                    recs[k] = _shift_field(row, 5, shift_s)
        for lst in ("deals", "cross"):         # these also carry `ob` (absolute), which newer addons prefer
            for r in mk.get(lst) or []:
                if isinstance(r, dict) and isinstance(r.get("ag"), int):
                    r["ag"] = (r["ag"] * 60 + shift_s) // 60


def quick_write(db_path: str, out_path: Path, now: int | None = None) -> dict | None:
    """Rewrite the file from the last full build with your current cart, shopping list, rules and
    plans. None when there's no full build to start from (then a full build is needed)."""
    from ..services import Services
    p = cache_path(db_path)
    if not p.exists():
        return None
    try:
        data = load_cache(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    repo = SQLiteRepository(db_path)
    try:
        svc = Services(repo)
        now = now or svc.clock()
        for k in USER_KEYS:
            data.pop(k, None)
        data.update(user_state(svc, now))
        built = data.get("t")
        data["t"] = now // 1000
        if isinstance(built, int):
            rebase_ages(data, data["t"] - built)
        data["v"] = FORMAT                        # a cache from an older build: only ack's shape changed
        data.setdefault("ext", {"v": EXT_VERSION})
        ext = data.get("ext")
        if isinstance(ext, dict) and isinstance(ext.get("auctions"), dict):
            # the in-game requests the app has answered since the full build (GB-147): the game drops them
            from .ingame.auctions import DONE_KEY, done_for_file
            ext["auctions"]["done"] = done_for_file(repo.get_setting(DONE_KEY) or [])
            last = repo.get_setting(DONE_KEY + ".last")
            if last:
                ext["auctions"]["last"] = last
        for kind, mk in (data.get("markets") or {}).items():
            shop = shopping_for(svc, mk.get("id") or "")
            if shop is None:
                mk.pop("shopping", None)
            else:
                mk["shopping"] = shop
        size = write(Path(out_path), data)
        return {"bytes": size, "markets": {k: len(v.get("items") or {}) for k, v in data["markets"].items()}}
    finally:
        repo.close()


# ── Lua rendering ──────────────────────────────────────────────────────────
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _lua_str(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 0xD800 <= o <= 0xDFFF:
            out.append("\ufffd")              # a lone surrogate can't be written as UTF-8 (GB-080)
            continue
        if ch in '"\\':
            out.append("\\" + ch)
        elif o < 32 or o == 127:
            out.append(f"\\{o:03d}")
        else:
            out.append(ch)
    return '"' + "".join(out).replace("\n", "\\n") + '"'


def to_lua(v, indent: int = 0) -> str:
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        # inf / nan have no Lua literal: written as they read (`inf` is an undefined global, and `-inf`
        # made the whole file fail to load). Not a number the game can use: nil (GB-080)
        return repr(round(v, 4)) if math.isfinite(v) else "nil"
    if isinstance(v, str):
        return _lua_str(v)
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(to_lua(x, indent + 1) for x in v) + "}"
    if isinstance(v, dict):
        parts = []
        for k, x in v.items():
            if isinstance(k, bool):
                key = "[true]" if k else "[false]"      # was [True]: not Lua (GB-080)
            elif isinstance(k, int):
                key = f"[{k}]"
            elif _IDENT.match(str(k)):
                key = str(k)
            else:
                key = "[" + _lua_str(str(k)) + "]"
            parts.append(f"{key}={to_lua(x, indent + 1)}")
        sep = ",\n" if indent == 0 else ","
        return "{" + ("\n" if indent == 0 else "") + sep.join(parts) + ("\n" if indent == 0 else "") + "}"
    raise TypeError(f"can't write {type(v).__name__} to Lua")


# The shape the addon reads the top level in (GB-148: Data.lua checks only `v` and `markets`; one
# wrong-typed field broke pages and tooltips). Checked before every write: a wrong-typed key is left
# out (logged), never written.
SHAPE = {"v": int, "t": int, "src": dict, "markets": dict, "vendor": dict, "recipes": dict, "drops": dict, "de": dict,
         "addon": dict, "app": str, "ext": dict, "ack": dict, "receipt": dict, "mailPlan": dict, "cart": list,
         "cartDone": list, "cartFit": dict, "cartRev": int, "cap": dict, "fees": dict, "durations": dict, "dep": dict, "post": dict, "snipe": dict, "route": dict}


def check_shape(data: dict) -> list[str]:
    """Drop the top-level keys (and cart rows, markets) whose type isn't what the addon reads. Returns
    what was dropped."""
    bad = []
    for k, want in SHAPE.items():
        v = data.get(k)
        if v is None:
            continue
        if not isinstance(v, want) or (want is int and isinstance(v, bool)):
            bad.append(k)
            data.pop(k)
    for kind, mk in list((data.get("markets") or {}).items()):
        if not isinstance(mk, dict):
            bad.append(f"markets.{kind}")
            data["markets"].pop(kind)
    if isinstance(data.get("cart"), list):
        rows = [r for r in data["cart"] if isinstance(r, dict) and isinstance(r.get("k"), str)
                and all(isinstance(r.get(f), int) and not isinstance(r.get(f), bool) for f in ("id", "q", "max"))]
        if len(rows) != len(data["cart"]):
            bad.append(f"cart ({len(data['cart']) - len(rows)} rows)")
            data["cart"] = rows
    if bad:
        log.warning("in-game data file: left out wrong-typed %s", ", ".join(bad))
    return bad


NAME_KEYS = ("n", "name", "zone")


def plain_names(obj):
    """Every display name in the data file as plain text (GI-112, defence in depth for names stored before
    names were cleaned at import): WoW markup in an "n" / "name" / "zone" string is removed in place, so a
    name from the data repo, Blizzard or Everloot can never colour, link or texture the game's text."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str):
                    if k in NAME_KEYS and ("|" in v or any(ord(c) < 32 for c in v)):
                        o[k] = clean_name(v)
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(o, list):
            stack.extend(x for x in o if isinstance(x, (dict, list)))
    return obj


def render(data: dict) -> str:
    plain_names(data)
    return ("-- Written by the Gold Intel app. Regenerated whenever prices change; edits are overwritten.\n"
            f"GoldIntelData = {to_lua(data)}\n")


def write(path: Path, data: dict) -> int:
    check_shape(data)
    text = render(data).encode("utf-8")
    _replace_atomically(Path(path), text)
    return len(text)


def mail_plan(repo: SQLiteRepository) -> dict | None:
    """From your saved crafting plan: which materials each crafter still needs mailed to them
    ({id = plan, items = [{to, g, id, q}]}). Needed = what that crafter's crafts use minus what they
    hold now (bags and bank at your last save: the addon records no mailbox contents, GI-070); the addon
    sends from whoever is at the mailbox. `to` is the crafter's plain in-game name (what the recipient box
    takes) and `g` its GUID (GB-031); holdings are per character, not per name (GB-096: two characters of
    one name on two realms were merged)."""
    p = repo.get_setting("craft_plan")
    if not p or not p.get("crafts"):
        return None
    from .importer import display_names
    chars = repo.query("SELECT character_id, name, guid, realm FROM character")
    disp = display_names(repo)
    count: dict[str, int] = {}
    for ch in chars:
        count[ch["name"]] = count.get(ch["name"], 0) + 1
    by_name: dict[str, list] = {}
    for ch in chars:
        names = {ch["name"], disp.get(int(ch["character_id"]), ch["name"])}
        if count[ch["name"]] > 1 and ch["realm"]:          # "Grukk (Realm)": how plans name a shared name
            names.add(f"{ch['name']} ({str(ch['realm']).split('#')[0]})")
        for nm in names:
            by_name.setdefault(nm, []).append(ch)

    def who(crafter):
        """The crafter of a plan line: the one character of that (plain or shown) name, else None (an
        ambiguous name: the mail is planned to the name only, nothing is subtracted)."""
        m = by_name.get(crafter) or []
        return m[0] if len(m) == 1 else None
    crafter = {c["name"]: c.get("crafter") for c in p["crafts"]}
    holds: dict[tuple[int, int], int] = {}
    for r in repo.query(
            """SELECT s.character_id cid, s.item_id, SUM(s.quantity) q FROM inventory_snapshot s
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                     WHERE location IN ('bags','bank') GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
               GROUP BY s.character_id, s.item_id"""):
        holds[(r["cid"], r["item_id"])] = r["q"]
    need: dict[tuple[str, int], int] = {}
    for m in p.get("shopping", []):
        for f in m.get("for", []):
            to = crafter.get(f["recipe"])
            if to and f.get("qty"):
                need[(to, m["item_id"])] = need.get((to, m["item_id"]), 0) + int(f["qty"])
    items = []
    for (to, iid), q in sorted(need.items()):
        ch = who(to)
        left = q - (holds.get((ch["character_id"], iid), 0) if ch else 0)
        if left > 0:
            items.append({"to": ch["name"] if ch else to, **({"g": ch["guid"]} if ch and ch["guid"] else {}),
                          "id": iid, "q": left})
    return {"id": int(p["saved_at"]), "items": items} if items else None


# ── background writer ──────────────────────────────────────────────────────
def _child_main(db_path: str, out_path: str) -> None:
    """Entry point of the separate build process: build, write to out_path (a temp file the parent swaps
    in under its lock, GB-079), save the cache, print a JSON summary with the sections' report (GB-081)
    and whether the cache was saved."""
    import json as _json
    import logging as _logging
    from ..services import Services
    _logging.basicConfig(level=_logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    repo = SQLiteRepository(db_path)
    try:
        data = build(Services(repo))
        size = write(Path(out_path), data)
        cache_ok = True
        try:
            save_cache(db_path, data)
        except OSError as e:
            log.warning("addon data cache: %s", e)
            cache_ok = False
        print(_json.dumps({"bytes": size, "markets": {k: len(v["items"]) for k, v in data["markets"].items()},
                           "sections": LAST_SECTIONS, "cache": cache_ok}))
    finally:
        repo.close()


def clean_orphans(target_dir: Path, older_s: float = 3600) -> int:
    """Temp files a killed writer left beside the data file (GB-150): removed at start."""
    n = 0
    for f in list(Path(target_dir).glob(FILE + ".*.tmp")) + list(Path(target_dir).glob(FILE + ".*.build")):
        try:
            if time.time() - f.stat().st_mtime > older_s:
                f.unlink()
                n += 1
        except OSError:
            continue
    if n:
        log.info("addon data: removed %d leftover temp file(s) in %s", n, target_dir)
    return n


def _build_elsewhere(db_path: str, out_path: Path, timeout_s: int = 600) -> dict | None:
    """Build the file in its own Python process, so the dashboard keeps all of the app's CPU while it
    runs (Python threads share one CPU core for Python code). None: do it in-process instead."""
    import json as _json
    import subprocess
    import sys
    if getattr(sys, "frozen", False) or os.environ.get("GOLDINTEL_ADDON_DATA_PROCESS", "1") == "0":
        return None
    core = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": core + os.pathsep + os.environ.get("PYTHONPATH", "")}
    try:
        r = subprocess.run([sys.executable, "-c", "import sys; from goldintel.companion.datafile import _child_main; "
                            "_child_main(sys.argv[1], sys.argv[2])", db_path, str(out_path)],
                           capture_output=True, text=True, timeout=timeout_s, env=env, cwd=core)
        if r.returncode != 0:
            log.warning("addon data build process failed: %s", (r.stderr or "").strip()[-400:])
            return None
        for line in (r.stderr or "").strip().splitlines()[-20:]:     # its warnings reach the server log (GB-081)
            if line.strip():
                log.warning("addon data build: %s", line.strip()[:300])
        res = _json.loads(r.stdout.strip().splitlines()[-1])
        log_sections(res.get("sections") or {}, " (separate process)")
        return res
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log.warning("addon data build process: %s", e)
        return None


class DataFileWorker:
    """Rewrites the file when the data changes (checked every 2 minutes; at most every 5)."""

    def __init__(self, db_path: str, sv_path_fn, every_s: float = 120, min_gap_s: float = 300) -> None:
        self.db_path, self.sv_path_fn, self.every_s, self.min_gap_s = db_path, sv_path_fn, every_s, min_gap_s
        self._wake = threading.Event()
        self._lock = threading.Lock()          # one writer of the file at a time
        self._last_token: tuple | None = None
        self._last_at = 0.0

    def trigger(self) -> None:
        self._last_at = 0.0
        self._wake.set()

    def write_soon(self) -> bool:
        """Write the file now, in the background. Your cart, shopping list, rules and plans are patched
        into the last full build (about a second); a full build runs only when there's none yet."""
        def go() -> None:
            st = self.quick_once()
            if st.get("state") != "ok" and not getattr(self, "_writing", False):
                self._writing = True
                try:
                    self.run_once(force=True)
                finally:
                    self._writing = False
        threading.Thread(target=go, name="goldintel-addondata-now", daemon=True).start()
        return True

    def quick_once(self) -> dict:
        repo = None
        try:
            repo = SQLiteRepository(self.db_path)       # inside the try: a busy database is retried (GI-012)
            target = addon_dir(self.sv_path_fn())
            if target is None:
                st = {"state": "no_addon", "checked_at": now_ms()}
                from ..writer import set_status
                set_status(repo, "addon_data", st)          # idle: written only when it changes
                return st
            t0 = time.monotonic()
            with self._lock:
                res = quick_write(self.db_path, target / FILE)
            if res is None:
                return {"state": "no_cache"}
            prev = repo.get_setting("addon_data") or {}
            st = {"state": "ok", "path": str(target / FILE), "written_at": now_ms(), "bytes": res["bytes"],
                  "markets": res["markets"], "seconds": round(time.monotonic() - t0, 1), "where": "quick",
                  "prices_at": prev.get("prices_at") or prev.get("written_at")}
            repo.set_setting("addon_data", st)
            return st
        except Exception as e:  # noqa: BLE001
            log.warning("addon data quick write: %s", e)
            st = {"state": "error", "error": str(e)[:300], "checked_at": now_ms()}
            try:
                if repo is not None:
                    repo.set_setting("addon_data", st)
            except Exception as exc:  # noqa: BLE001
                log.warning("addon data: couldn't record the quick-write error: %s", exc)
            return st
        finally:
            if repo is not None:
                repo.close()

    def run_once(self, force: bool = False) -> dict:
        from ..market.analysis import data_token
        from ..services import Services
        repo = None
        try:
            repo = SQLiteRepository(self.db_path)       # inside the try: a busy database is retried (GI-012)
            target = addon_dir(self.sv_path_fn())
            if target is None:
                st = {"state": "no_addon", "checked_at": now_ms()}
                from ..writer import set_status
                set_status(repo, "addon_data", st)          # idle: written only when it changes
                return st
            token = data_token(repo)[1:] + tuple(repr(repo.get_setting(k)) for k in ("shopping.list", "cart", "craft_plan", "sv_ack", "sv_receipt", "route.active",
                                                                                     "flip.short_history", "post.rules",
                                                                                     "sniper.settings") + GAME_SETTINGS) \
                + (watch_signature(repo),)
            if not force and token == self._last_token:
                return {"state": "unchanged"}
            # a big database takes minutes to build: wait at least three builds' time between them
            gap = max(self.min_gap_s, 3 * float(getattr(self, "_last_secs", 0) or 0))
            if not force and time.monotonic() - self._last_at < gap:
                return {"state": "waiting"}
            t0 = time.monotonic()
            if not getattr(self, "_cleaned", False):
                clean_orphans(target)
                self._cleaned = True
            # the child writes a file of its own; it is swapped in here, under the lock, so a quick write
            # ("Cart sent to the game") meanwhile is never overwritten by the cart as it was at the build's
            # start (GB-079)
            tmp = target / f"{FILE}.{os.getpid()}.build"
            res = _build_elsewhere(self.db_path, tmp)
            where = "separate process"
            if res is not None:
                with self._lock:
                    try:
                        atomicfile.replace(tmp, target / FILE)
                    except OSError as e:
                        log.warning("addon data: couldn't swap in the new file: %s", e)
                        res = None
            else:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            if res is not None and res.get("cache") is False:
                # the cache wasn't saved: the quick write below would put the previous build's prices
                # back (GB-079); the new file stays as built
                self._last_token, self._last_at = token, time.monotonic()
                self._last_secs = time.monotonic() - t0
                st = {"state": "ok", "path": str(target / FILE), "written_at": now_ms(), "bytes": res["bytes"],
                      "markets": res["markets"], "seconds": round(time.monotonic() - t0, 1), "where": where,
                      "prices_at": now_ms(), "warning": "cache not saved: your latest cart reaches the game with the next build"}
                repo.set_setting("addon_data", st)
                return st
            if res is None:                 # Windows app (frozen) or the child failed: build here
                data = build(Services(repo))
                cache_ok = True
                try:
                    save_cache(self.db_path, data)
                except OSError as e:
                    log.warning("addon data cache: %s", e)
                    cache_ok = False
                with self._lock:
                    res = {"bytes": write(target / FILE, data), "markets": {k: len(v["items"]) for k, v in data["markets"].items()}}
                where = "app"
                if not cache_ok:            # see above: no quick write from an older cache
                    self._last_token, self._last_at = token, time.monotonic()
                    st = {"state": "ok", "path": str(target / FILE), "written_at": now_ms(), "bytes": res["bytes"],
                          "markets": res["markets"], "seconds": round(time.monotonic() - t0, 1), "where": where,
                          "prices_at": now_ms(), "warning": "cache not saved"}
                    repo.set_setting("addon_data", st)
                    return st
            with self._lock:                # the build read your cart when it started: put in the latest one
                res = quick_write(self.db_path, target / FILE) or res
            self._last_token, self._last_at = token, time.monotonic()
            self._last_secs = time.monotonic() - t0
            st = {"state": "ok", "path": str(target / FILE), "written_at": now_ms(), "bytes": res["bytes"],
                  "markets": res["markets"], "seconds": round(time.monotonic() - t0, 1), "where": where,
                  "prices_at": now_ms()}
            repo.set_setting("addon_data", st)
            return st
        except Exception as e:  # noqa: BLE001
            log.warning("addon data file: %s", e)
            st = {"state": "error", "error": str(e)[:300], "checked_at": now_ms()}
            try:
                if repo is not None:
                    repo.set_setting("addon_data", st)
            except Exception as exc:  # noqa: BLE001
                log.warning("addon data: couldn't record the error: %s", exc)
            return st
        finally:
            if repo is not None:
                repo.close()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(30)
            while True:
                self._wake.clear()
                # run_once reports its own failures as state "error": those back off too
                w.run(self.run_once, check=lambda st: (st.get("error") or "error") if (st or {}).get("state") == "error" else None)
                w.sleep(self.every_s, self._wake)
        return supervisor.spawn("addondata", loop)
