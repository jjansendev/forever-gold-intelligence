"""Your disenchant rates: what YOUR disenchants gave per band, blended with the typical rates.

A disenchant band is an item class, quality and item-level range (market/disenchant.py). For each band:

  typical   the table's rates (Everloot's player-reported results, else the built-in Classic table):
            per material its average units per disenchant, and where the source says, the chance it comes
            and the quantity range when it does;
  yours     the complete disenchants the addon recorded (Disenchant Tracker, de_event / de_mat) of known
            items in that band, over the last LOOKBACK_DAYS: per material units / n (average units per
            disenchant), hits / n (the chance it came) and the fewest / most units it gave.

Which is used (the "credibility" of your sample, n = your disenchants in the band):
  n >= min_n (setting "de.min_n", default MIN_N)   your rates alone            label "your rates (n)"
  0 < n < min_n                                    w = n / (n + K) of yours,   label "blended"
                                                   1 - w of typical
  n = 0, or the setting "de.my_rates" is off       typical                     label "typical"
Blended per material: per = w * per_yours + (1 - w) * per_typical (a material missing on one side counts 0
there); the chance the same way (unknown when the typical chance is unknown); the quantity range spans both.

Rates are averages over many disenchants: one disenchant can give more or less. Never a guarantee.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict

from ..market.disenchant import DisenchantTable, table_for

MIN_N = 20                # disenchants per band before your rates are used alone (setting de.min_n)
MIN_N_RANGE = (5, 500)
K = 20                    # credibility constant: weight of your rates below min_n = n / (n + K)
LOOKBACK_DAYS = 365
DAY_MS = 86_400_000
SOURCE_LABEL = {"yours": "your rates", "blended": "blended", "typical": "typical"}

_cache: dict = {}
_lock = threading.Lock()
TTL_S = 300


def settings(repo) -> dict:
    """{'use_mine': bool (default on), 'min_n': int}: the Settings page's "Use my disenchant rates"."""
    use = repo.get_setting("de.my_rates")
    n = repo.get_setting("de.min_n")
    try:
        n = int(n) if n is not None and not isinstance(n, bool) else MIN_N
    except (TypeError, ValueError):
        n = MIN_N
    return {"use_mine": use is not False, "min_n": max(MIN_N_RANGE[0], min(MIN_N_RANGE[1], n))}


def _facts(repo, ids: list[int]) -> dict[int, dict]:
    """Class / subclass / quality / item level per item (the client's catalogue first), as the tracker does."""
    from ..crafting.madecredit import item_facts
    if not ids:
        return {}
    items = repo.items(ids)
    q = ",".join("?" * len(ids))
    cat = {r["item_id"]: r for r in repo.query(
        f"SELECT item_id, class_id, subclass_id, quality, item_level FROM catalog_item WHERE item_id IN ({q})", ids)}
    return {i: item_facts(items.get(i), cat.get(i)) for i in ids}


def observed(repo, table, now: int | None = None) -> dict[str, dict]:
    """band_id -> {'n', 'units': {mat: total}, 'hits': {mat: disenchants it came in}, 'lo': {mat}, 'hi': {mat}}
    from the complete disenchants of known items with materials (last LOOKBACK_DAYS)."""
    now = now if now is not None else int(time.time() * 1000)
    events = repo.query("SELECT de_id, item_id, quality, item_level FROM de_event WHERE complete=1 AND item_id IS NOT NULL "
                        "AND occurred_at>=?", (now - LOOKBACK_DAYS * DAY_MS,))
    if not events:
        return {}
    mats: dict[int, dict[int, int]] = defaultdict(dict)
    for m in repo.query("SELECT m.de_id, m.item_id, m.quantity FROM de_mat m JOIN de_event e USING (de_id) "
                        "WHERE e.complete=1 AND e.occurred_at>=?", (now - LOOKBACK_DAYS * DAY_MS,)):
        if (m["quantity"] or 0) > 0:
            mats[m["de_id"]][int(m["item_id"])] = int(m["quantity"])
    facts = _facts(repo, sorted({int(e["item_id"]) for e in events}))
    out: dict[str, dict] = {}
    for e in events:
        got = mats.get(e["de_id"])
        if not got:
            continue
        f = dict(facts.get(int(e["item_id"])) or {})
        if e.get("quality") is not None:
            f["quality"] = e["quality"]
        if e.get("item_level"):
            f["item_level"] = e["item_level"]
        b = table.band(f)
        if not b:
            continue
        o = out.setdefault(b["band_id"], {"n": 0, "units": defaultdict(int), "hits": defaultdict(int), "lo": {}, "hi": {}})
        o["n"] += 1
        for mid, q in got.items():
            o["units"][mid] += q
            o["hits"][mid] += 1
            o["lo"][mid] = min(o["lo"].get(mid, q), q)
            o["hi"][mid] = max(o["hi"].get(mid, q), q)
    return out


def blend(typical: list[dict], obs: dict | None, *, min_n: int = MIN_N, k: int = K, use_mine: bool = True) -> dict:
    """The rates used for one band. typical: [{item_id, per, chance, lo, hi}] (DisenchantTable.typical);
    obs: one band of observed(). -> {'source': yours|blended|typical, 'label', 'n', 'weight' (of yours),
    'mats': [{item_id, per, chance, lo, hi}] (largest per first, materials with per 0 left out)}."""
    n = int((obs or {}).get("n") or 0)
    if not use_mine or n <= 0:
        src, w = "typical", 0.0
    elif n >= min_n:
        src, w = "yours", 1.0
    else:
        src, w = "blended", n / (n + k)
    t = {m["item_id"]: m for m in typical}
    units, hits = (obs or {}).get("units") or {}, (obs or {}).get("hits") or {}
    ids = set(t) | (set(units) if w > 0 else set())
    mats = []
    for mid in ids:
        tm = t.get(mid) or {}
        per_t, ch_t = float(tm.get("per") or 0.0), tm.get("chance")
        per_y = units.get(mid, 0) / n if n else 0.0
        ch_y = hits.get(mid, 0) / n if n else 0.0
        per = w * per_y + (1 - w) * per_t
        if w >= 1.0:
            chance = ch_y
        elif w <= 0.0:
            chance = ch_t
        elif ch_t is not None or mid not in t:
            chance = w * ch_y + (1 - w) * (ch_t or 0.0)
        else:
            chance = None                        # typical chance unknown: so is the blend's
        los = [x for x in ((obs or {}).get("lo", {}).get(mid) if w > 0 else None, tm.get("lo") if w < 1 else None) if x]
        his = [x for x in ((obs or {}).get("hi", {}).get(mid) if w > 0 else None, tm.get("hi") if w < 1 else None) if x]
        if per <= 0:
            continue
        mats.append({"item_id": mid, "per": round(per, 4), "chance": round(chance, 4) if chance is not None else None,
                     "lo": min(los) if los else None, "hi": max(his) if his else None})
    mats.sort(key=lambda m: (-m["per"], m["item_id"]))
    label = f"your rates ({n})" if src == "yours" else SOURCE_LABEL[src]
    return {"source": src, "label": label, "n": n, "weight": round(w, 4), "mats": mats}


class RatedTable(DisenchantTable):
    """A disenchant table whose materials are the rates used for you (blend above); the same interface as
    DisenchantTable (band / materials / value / export), so every caller gets your rates the same way.
    `base` is the typical table (the tracker compares against it)."""

    def __init__(self, base: DisenchantTable, obs: dict[str, dict] | None = None, *, use_mine: bool = True,  # noqa: D107
                 min_n: int = MIN_N, k: int = K) -> None:
        self.base, self.obs = base, obs or {}
        self.use_mine, self.min_n, self.k = use_mine, min_n, k
        self.bands = base.bands
        self._rates: dict[str, dict] = {}
        self.mats, self.detail = {}, {}
        for b in base.bands:
            bid = b["band_id"]
            if bid not in base.mats and bid not in self.obs:
                continue
            r = self.rates(bid)
            self.mats[bid] = [(m["item_id"], m["per"]) for m in r["mats"]]
            self.detail[bid] = {m["item_id"]: (m["chance"], m["lo"], m["hi"]) for m in r["mats"]}

    def rates(self, band_id: str) -> dict:
        if band_id not in self._rates:
            self._rates[band_id] = blend(self.base.typical(band_id), self.obs.get(band_id), min_n=self.min_n, k=self.k,
                                         use_mine=self.use_mine)
        return self._rates[band_id]

    def band(self, info: dict) -> dict | None:
        return self.base.band(info)

    def export(self) -> list[list]:
        """Compact bands for the addon (companion/datafile.py, Data.lua D.disenchant), first match wins:
        [class, quality, minLevel, maxLevel, 'mat:per;...', 'mat:chance%:lo:hi;...', rates]
        chance% is 0-100 (one decimal below 10%, '' unknown); lo / hi '' unknown; rates 'y<n>' your rates,
        'b<n>' blended with n of yours, 't' typical. Per band only, never per item."""
        seen, out = set(), []
        for b in self.bands:
            bid = b["band_id"]
            key = (b["item_class"], b["quality"], b["min_level"], b["max_level"])
            mats = self.mats.get(bid)
            if not mats or key in seen or b["item_class"] not in (2, 4) or b["quality"] not in (2, 3, 4):
                continue
            seen.add(key)
            r = self.rates(bid)
            det = []
            for m in r["mats"]:
                c = m["chance"]
                cs = "" if c is None else (f"{round(c * 100, 1):g}" if c < 0.1 else str(round(c * 100)))
                det.append(f"{m['item_id']}:{cs}:{m['lo'] or ''}:{m['hi'] or ''}")
            code = {"yours": "y", "blended": "b", "typical": "t"}[r["source"]] + (str(r["n"]) if r["n"] and r["source"] != "typical" else "")
            out.append([int(b["item_class"]), int(b["quality"]), int(b["min_level"] or 0), int(b["max_level"] or 999),
                        ";".join(f"{m}:{round(p, 3):g}" for m, p in mats), ";".join(det), code])
        return out

    def summary(self, names: dict | None = None) -> list[dict]:
        """Per band with any disenchant of yours: your rates next to typical, the counts and what is used."""
        out = []
        for b in self.bands:
            bid = b["band_id"]
            o = self.obs.get(bid)
            if not o:
                continue
            used = self.rates(bid)
            yours = blend(self.base.typical(bid), o, min_n=1, use_mine=True)        # yours alone, whatever n
            typ = {m["item_id"]: m for m in self.base.typical(bid)}
            y = {m["item_id"]: m for m in yours["mats"]}
            rows = []
            for mid in sorted(set(typ) | set(y), key=lambda i: -max((y.get(i) or {}).get("per", 0), (typ.get(i) or {}).get("per", 0))):
                ym, tm = y.get(mid) or {}, typ.get(mid) or {}
                rows.append({"item_id": mid, "name": (names or {}).get(str(mid)),
                             "yours_per": round(ym.get("per", 0.0), 3), "yours_chance": ym.get("chance", 0.0),
                             "yours_lo": ym.get("lo"), "yours_hi": ym.get("hi"), "hits": int(o["hits"].get(mid, 0)),
                             "typical_per": round(tm["per"], 3) if tm else None, "typical_chance": tm.get("chance"),
                             "typical_lo": tm.get("lo"), "typical_hi": tm.get("hi")})
            n = o["n"]
            out.append({"band": bid, "label": b.get("label") or bid, "n": n, "min_n": self.min_n,
                        "used": used["source"], "used_label": used["label"], "weight": used["weight"],
                        "confidence": confidence(n, self.min_n), "mats": rows})
        out.sort(key=lambda r: -r["n"])
        return out


def confidence(n: int, min_n: int = MIN_N) -> str:
    """A plain note on how far n disenchants can be trusted (a chance of p measured on n disenchants is off by
    about sqrt(p(1-p)/n): ~11 points at n=20, ~5 at n=100)."""
    if n <= 0:
        return "no disenchants of yours in this band"
    if n < min_n:
        return f"low: {n} disenchant{'s' if n != 1 else ''}; blended with typical until {min_n}"
    if n < 100:
        return f"fair: {n} disenchants; chances can still be off by ~{round(50 / n ** 0.5)} points"
    return f"good: {n} disenchants"


def rated_table_for(repo, now: int | None = None, *, use_mine: bool | None = None) -> RatedTable:
    """The table every disenchant value uses: the typical table (market/disenchant.table_for) with your rates
    blended in per the settings. Cached briefly per database and disenchant data."""
    st = settings(repo)
    if use_mine is not None:
        st["use_mine"] = use_mine
    sig = repo.one("SELECT COUNT(*) n, IFNULL(MAX(de_id),0) m, IFNULL(SUM(complete),0) c FROM de_event") or {}
    bsig = repo.one("SELECT COUNT(*) n, IFNULL(MAX(fetched_at),0) t FROM disenchant_band") or {}
    key = (getattr(repo, "cache_id", id(repo)), tuple(sig.values()), tuple(bsig.values()), st["use_mine"], st["min_n"])
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_S:
            return hit[1]
    base = table_for(repo)
    obs = observed(repo, base, now)          # also with the setting off: the tracker's panel shows them
    t = RatedTable(base, obs, use_mine=st["use_mine"], min_n=st["min_n"])
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (time.monotonic(), t)
    return t


def forget() -> None:
    with _lock:
        _cache.clear()
