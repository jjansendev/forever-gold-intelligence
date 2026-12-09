"""An ESTIMATED auction deposit for items you have never posted: only where a reported formula has been
checked against your own deposits.

Why: a deposit is used when it was learned in game (market/deposits.py) or seen on your sale mail
(market/expiry.DepositRisk). For everything else the cost was left out and flagged, which overstates the
profit of items never posted (most for gear with a high vendor price).

What is known, and what is not:
  REPORTED, NOT CONFIRMED by Blizzard (community guides; accessed 2026-12-09, see SOURCES): Forever uses the
  Classic deposit rule: per unit posted, 5% / 20% / 60% of the item's vendor sell price for a 2 h / 8 h /
  24 h listing at a faction house, five times that at the neutral (Blackwater) house, at least 1 copper.
  NOT known: the rounding (rounded up here: a cost is never understated by rounding), whether the 1 copper
  minimum is per unit or per posting (per posting here; deposits that small are not used to test the formula
  and are immaterial as a cost), and whether a hotfix changed any rate.

So the formula is a CANDIDATE, never a fact. It is used only like this:
  fit(repo)       compares the candidate with every deposit the app has LEARNED (auction_deposit: the best
                  observation per house, item and duration code, as deposits.learned picks it), for items whose
                  vendor price your WoW client confirmed (market/vendor_check.basis == "client"; a catalogue
                  price can be out of date and would blame the formula for a wrong vendor price). Per kind of
                  house (faction / neutral, never pooled: the x5 is its own claim): the number of deposits and
                  distinct items, the median of observed / formula, and the spread. Verdict:
                    "fits"          MIN_ITEMS distinct items with MIN_VENDOR_PRICES distinct vendor prices, the
                                    median ratio within MEDIAN_TOL of 1 and WITHIN_SHARE of the deposits within
                                    SAMPLE_TOL of the formula
                    "does not fit"  enough items, but the numbers disagree with the formula
                    "unverified"    too few deposits to say either way
  estimate(...)   the formula's deposit ONLY when the verdict for that kind of house is "fits", that listing
                  length was itself among the checked deposits (MIN_DURATION_ITEMS items, median within
                  MEDIAN_TOL: each length has its own reported rate), and the item's vendor price is confirmed
                  by your client. Otherwise None with the reason. Nothing is guessed.

Thresholds (stated so they can be argued with):
  MIN_ITEMS = 8           one item proves nothing about a rule "x% of the vendor price"; eight distinct items with
                          at least four different vendor prices test the proportionality itself, and with 80% of
                          them required within 10% a wrong rate cannot pass by a coincidence on one or two items.
  MEDIAN_TOL = 5%         the reported rates differ from each other by 4x and 3x, and from the neutral house by
                          5x: a wrong rate or house factor is off by far more than 5%.
  SAMPLE_TOL = 10%, WITHIN_SHARE = 80%
                          allows a few odd deposits (a vendor price changed by a hotfix since the client read it,
                          a stack split) without accepting a formula that is wrong for a whole group of items.
  MIN_FIT_COPPER = 20     a deposit under 20 copper moves 5% or more with 1 copper of rounding: not evidence.

The listing hours of a duration code come from market/durations.py (assumed 2/8/24 h until the client confirms
them): the callers pass that table in (`hours`). The fit tests the formula together with that table, and
estimate() is asked with hours from the same table, so a wrong table shows up as "does not fit" instead of a
wrong estimate.

A leaf module: it imports nothing from the app (tests/test_import_graph.py: the import cycles must not grow), so
the duration table is passed in and two small rules are restated here and tests keep them equal to their owners: which vendor prices are
client-confirmed (market/vendor_check.basis) and which observation of a deposit is the best one
(market/deposits.learned: charged > quoted when posting > quoted at the AH, then the largest stack, then the newest).

Reads only; no table, no setting. Money is integer copper.
"""
from __future__ import annotations

import math
from statistics import median

REPORTED_RATES: dict[int, float] = {2: 0.05, 8: 0.20, 24: 0.60}      # REPORTED, unverified: share of the vendor price
REPORTED_NEUTRAL_FACTOR = 5                                           # REPORTED, unverified
REPORTED_MIN_COPPER = 1                                               # REPORTED, unverified
STATUS = "reported by community guides; not confirmed by Blizzard"
ACCESSED = "2026-12-09"
SOURCES = ("https://epiccarry.com/blogs/wow-forever-auction-house-deposit/",
           "https://conquestcapped.com/guides/wow-forever/wow-forever-auction-house/")
HOUSE_TYPES = ("faction", "neutral")

MIN_ITEMS = 8
MIN_VENDOR_PRICES = 4
MIN_DURATION_ITEMS = 3
MEDIAN_TOL = 0.05
SAMPLE_TOL = 0.10
WITHIN_SHARE = 0.80
MIN_FIT_COPPER = 20

FITS, NO_FIT, UNVERIFIED = "fits", "does not fit", "unverified"
_SOURCES = ("paid", "post", "quote")                   # = market/deposits.SOURCES (a test keeps them equal)


def candidate_raw(vendor_sell: int, quantity: int, duration_h: int, house_type: str) -> float | None:
    """The REPORTED (unverified) formula before rounding: rate x vendor price x units (x5 at the neutral house).
    None when it says nothing: no rate for that listing length, an unknown kind of house, no vendor price."""
    rate = REPORTED_RATES.get(int(duration_h)) if duration_h is not None else None
    if rate is None or house_type not in HOUSE_TYPES or not vendor_sell or vendor_sell <= 0 or quantity <= 0:
        return None
    return rate * vendor_sell * quantity * (REPORTED_NEUTRAL_FACTOR if house_type == "neutral" else 1)


def candidate(vendor_sell: int, quantity: int, duration_h: int, house_type: str) -> int | None:
    """The REPORTED (unverified) formula in copper for the whole posting: rounded up, at least 1 copper."""
    raw = candidate_raw(vendor_sell, quantity, duration_h, house_type)
    return None if raw is None else max(REPORTED_MIN_COPPER, math.ceil(raw - 1e-9))


def describe() -> dict:
    """The candidate and its standing, for a page or the assistant to show."""
    return {"formula": ("deposit = rate x vendor sell price x units, rate 5% / 20% / 60% for 2 h / 8 h / 24 h at a "
                        "faction house, x5 at the neutral house, at least 1 copper"),
            "rates": dict(REPORTED_RATES), "neutral_factor": REPORTED_NEUTRAL_FACTOR, "status": STATUS,
            "verified": False, "sources": list(SOURCES), "accessed": ACCESSED,
            "thresholds": {"min_items": MIN_ITEMS, "min_vendor_prices": MIN_VENDOR_PRICES,
                           "min_duration_items": MIN_DURATION_ITEMS, "median_tolerance": MEDIAN_TOL,
                           "sample_tolerance": SAMPLE_TOL, "within_share": WITHIN_SHARE,
                           "min_fit_copper": MIN_FIT_COPPER}}


def _client_vendor(item_row: dict | None) -> int | None:
    """The vendor sell price when your client confirmed it (the rule of market/vendor_check.basis: the row came
    from the addon and is confirmed), else None."""
    if not item_row or not (item_row.get("source") == "addon" and item_row.get("verification") == "confirmed"):
        return None
    v = item_row.get("vendor_sell")
    return int(v) if isinstance(v, (int, float)) and v > 0 else None


def _empty(house_type: str) -> dict:
    return {"house_type": house_type, "verdict": UNVERIFIED, "n": 0, "items": 0, "vendor_prices": 0,
            "median_ratio": None, "min_ratio": None, "max_ratio": None, "within": None, "durations": {},
            "why": f"no learned deposits to check the reported formula against ({MIN_ITEMS} distinct items needed)"}


def _house_fit(house_type: str, samples: list[dict]) -> dict:
    if not samples:
        return _empty(house_type)
    ratios = sorted(s["ratio"] for s in samples)
    items = {s["item_id"] for s in samples}
    vendors = {s["vendor_sell"] for s in samples}
    med = median(ratios)
    within = sum(1 for r in ratios if abs(r - 1) <= SAMPLE_TOL) / len(ratios)
    durs: dict[int, dict] = {}
    for h in sorted({s["duration_h"] for s in samples}):
        rs = [s["ratio"] for s in samples if s["duration_h"] == h]
        n_items = len({s["item_id"] for s in samples if s["duration_h"] == h})
        m = median(rs)
        durs[h] = {"n": len(rs), "items": n_items, "median_ratio": round(m, 4),
                   "checked": n_items >= MIN_DURATION_ITEMS and abs(m - 1) <= MEDIAN_TOL}
    out = {"house_type": house_type, "n": len(ratios), "items": len(items), "vendor_prices": len(vendors),
           "median_ratio": round(med, 4), "min_ratio": round(ratios[0], 4), "max_ratio": round(ratios[-1], 4),
           "within": round(within, 4), "durations": durs}
    numbers = (f"{len(ratios)} deposit(s) of {len(items)} item(s): median observed/formula {med:.3f} "
               f"(range {ratios[0]:.3f} to {ratios[-1]:.3f}), {within:.0%} within {SAMPLE_TOL:.0%}")
    if len(items) < MIN_ITEMS or len(vendors) < MIN_VENDOR_PRICES:
        out.update(verdict=UNVERIFIED,
                   why=f"too few to tell: {numbers}; needs {MIN_ITEMS} distinct items with {MIN_VENDOR_PRICES} "
                       f"different vendor prices")
    elif abs(med - 1) <= MEDIAN_TOL and within >= WITHIN_SHARE:
        out.update(verdict=FITS, why=f"the reported formula matches your deposits: {numbers}")
    else:
        out.update(verdict=NO_FIT,
                   why=f"the reported formula does not match your deposits: {numbers} (needs the median within "
                       f"{MEDIAN_TOL:.0%} and {WITHIN_SHARE:.0%} within {SAMPLE_TOL:.0%})")
    return out


def best_observations(repo) -> dict[str, dict[int, dict[int, dict]]]:
    """{market_id: {item_id: {duration_code: {"quantity", "deposit", "source", "observed_at"}}}}: the best learned
    deposit per house, item and duration code, picked as market/deposits.learned picks it. {} when nothing was
    learned (or the table is missing, or still in the layout from before duration codes)."""
    try:
        rows = repo.query("SELECT market_id, item_id, quantity, duration_code, deposit, source, observed_at "
                          "FROM auction_deposit")
    except Exception:  # noqa: BLE001 - table not created yet: nothing learned, nothing to fit
        return {}
    out: dict[str, dict[int, dict[int, dict]]] = {}
    for r in rows:
        if r["duration_code"] is None or not r["quantity"] or r["quantity"] <= 0:
            continue
        rank = (_SOURCES.index(r["source"]) if r["source"] in _SOURCES else 9, -r["quantity"], -r["observed_at"])
        slot = out.setdefault(r["market_id"], {}).setdefault(r["item_id"], {})
        cur = slot.get(r["duration_code"])
        if cur is None or rank < cur["_rank"]:
            slot[r["duration_code"]] = {"quantity": r["quantity"], "deposit": r["deposit"], "source": r["source"],
                                        "observed_at": r["observed_at"], "_rank": rank}
    for items in out.values():
        for codes in items.values():
            for v in codes.values():
                v.pop("_rank", None)
    return out


def fit(repo, hours: dict[int, int], hours_source: str | None = None) -> dict:
    """Test the reported formula against your learned deposits. `hours`: {duration code: hours}, the table of
    market/durations.py (durations.table(repo)["hours"]; this module holds no table of its own: GI-015), and
    `hours_source` its source (assumed | client | configured).
    {"houses": {"faction": {...}, "neutral": {...}}, "samples", "skipped": {reason: n}, "durations", "candidate":
     describe()}; each house: verdict, n (deposits), items, vendor_prices, median_ratio, min_ratio, max_ratio,
    within (share within SAMPLE_TOL), durations {hours: {n, items, median_ratio, checked}}, why."""
    out: dict = {"houses": {h: _empty(h) for h in HOUSE_TYPES}, "samples": 0, "skipped": {}, "durations": None,
                 "candidate": describe()}
    per_market = best_observations(repo)
    if not per_market:
        return out
    table = dict(hours or {})
    out["durations"] = {"hours": table, "source": hours_source}
    ids = sorted({i for learn in per_market.values() for i in learn})
    info = repo.items(ids) if ids else {}
    skipped: dict[str, int] = {}
    samples: dict[str, list[dict]] = {h: [] for h in HOUSE_TYPES}

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for m in sorted(per_market):
        learn = per_market[m]
        mk = repo.get_market(m)
        ht = getattr(mk, "house_type", None)
        for item_id in sorted(learn):
            for code in sorted(learn[item_id]):
                obs = learn[item_id][code]
                if ht not in HOUSE_TYPES:
                    skip("house of unknown kind")
                    continue
                vendor = _client_vendor(info.get(item_id))
                if vendor is None:
                    skip("vendor price not confirmed by your client")
                    continue
                h = table.get(code)
                raw = candidate_raw(vendor, obs["quantity"], h, ht) if h is not None else None
                if raw is None:
                    skip("no reported rate for that listing length")
                    continue
                if raw < MIN_FIT_COPPER:
                    skip(f"deposit under {MIN_FIT_COPPER}c by the formula (rounding dominates)")
                    continue
                samples[ht].append({"market_id": m, "item_id": item_id, "duration_code": code, "duration_h": h,
                                    "quantity": obs["quantity"], "vendor_sell": vendor, "observed": obs["deposit"],
                                    "formula": round(raw, 2), "ratio": obs["deposit"] / raw, "source": obs["source"]})
    for ht in HOUSE_TYPES:
        out["houses"][ht] = _house_fit(ht, samples[ht])
    out["samples"] = sum(len(v) for v in samples.values())
    out["skipped"] = skipped
    return out


def _none(reason: str, **extra) -> dict:
    return {"deposit": None, "estimated": False, "reason": reason, **extra}


def estimate(repo, market_id: str, item_id: int, quantity: int, duration_h: int, *, fit: dict) -> dict:
    """{"deposit": copper or None, "reason" (when None), "label", "basis", "fit": {...}}: the deposit for posting
    `quantity` of the item for `duration_h` hours at the house, from the reported formula, ONLY when it fits your
    learned deposits for that kind of house and listing length and your client confirmed the item's vendor price.
    `fit`: the result of fit(repo, hours), made once for many items; `duration_h` must come from the same
    duration table the fit was made with."""
    if quantity is None or quantity <= 0:
        return _none("nothing to list")
    f = fit or {}
    mk = repo.get_market(market_id) if market_id else None
    ht = getattr(mk, "house_type", None)
    if ht not in HOUSE_TYPES:
        return _none("the kind of house (faction or neutral) is not known")
    hf = (f.get("houses") or {}).get(ht) or _empty(ht)
    if hf["verdict"] != FITS:
        return _none(f"deposit formula {hf['verdict']} at {ht} houses: {hf['why']}", verdict=hf["verdict"])
    if int(duration_h) not in REPORTED_RATES:
        return _none(f"no reported rate for a {duration_h} h listing", verdict=FITS)
    df = (hf.get("durations") or {}).get(int(duration_h))
    if not df or not df.get("checked"):
        return _none(f"the reported rate for {duration_h} h listings has not been checked against your deposits "
                     f"({MIN_DURATION_ITEMS} items at that length needed)", verdict=FITS)
    try:
        row = (repo.items([int(item_id)]) or {}).get(int(item_id))
    except Exception:  # noqa: BLE001 - no item table
        row = None
    vendor = _client_vendor(row)
    if vendor is None:
        return _none("vendor price not confirmed by your WoW client (hover the item in game, then save)", verdict=FITS)
    dep = candidate(vendor, int(quantity), int(duration_h), ht)
    if dep is None:
        return _none("the formula gives nothing for this posting", verdict=FITS)
    rate = REPORTED_RATES[int(duration_h)]
    label = (f"estimated (formula fitted to {hf['n']} of your deposits): {rate:.0%} of the vendor price a unit for "
             f"{duration_h} h" + (f", x{REPORTED_NEUTRAL_FACTOR} at the neutral house" if ht == "neutral" else "")
             + f"; a reported rule, not confirmed by Blizzard (median of yours/formula {hf['median_ratio']:.2f}, "
               f"{hf['items']} items)")
    return {"deposit": dep, "estimated": True, "reason": None, "label": label,
            "basis": f"estimated (formula fitted to {hf['n']} of your deposits)",
            "vendor_sell": vendor, "rate": rate, "house_type": ht, "duration_h": int(duration_h),
            "fit": {"verdict": FITS, "house_type": ht, "n": hf["n"], "items": hf["items"],
                    "median_ratio": hf["median_ratio"], "within": hf["within"], "status": STATUS,
                    "sources": list(SOURCES)}}
