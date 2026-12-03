"""In-game trust fields for GoldIntelData.lua (GI-004, GI-040; TRU-006/007/008/009/014/016).

The app decides; the addon presents. Every price the addon acts on (Sniper resale and flips, the
tooltip verdict, "Flip there", posting) comes with the app's own sell quote (market/quote.py:
`TrustModel.sell_price`, with its falling-market and lone-high guards), a verdict, the confidence, the
age, the basis and the flags, so the addon no longer re-derives a resale from `med or mv`.

Item rows (format minor 1) append to the five legacy fields; old addons read only the first five:

  mv,min,dpd,med,sig,code,lo,cf,days,ag,rs
  mv    market value of the newest scan, lone/thin guarded (a 1-2 listing price >= 5x the median is
        the median; with no median, 2 listings 10x apart use the cheaper one)
  code  basis letter (none: live; S last seen, M median, X no price) + flag letters (FLAG below;
        "t2" = thin, 2 listings) + the buy verdict for buying to resell: none ok, "?" caution, "!" don't
  lo    demand lo80 (units/day), + trust letter g/r/p unless it is the house's default
  cf    confidence, percent (0-100)
  days  N: the days of history behind the median ("N-day median", never "30-day" from 3 days)
  ag    age of the quote in minutes at the file's `t` (blank: the house's newest scan, `t`); the quick
        write re-bases it when it moves `t` on (datafile.rebase_ages)
  rs    resale: the app's sell quote (blank: same as mv)
A blank code, cf, days or demand letter means the house's most common value, written once per house as
markets[kind].tr = {c=, cf=, days=, dt=} (that keeps the file within a few % of its old size; GI-040).
Trailing empty fields are dropped (the first five are always written).

Rows of deals, Neutral/Faction flips, the shopping list and the cart get `cf` (percent), `ag`
(minutes at write time), `fl` (code as above) and `vd` (only when not ok). Deals and Neutral/Faction
rows, which the quick write keeps from the last full build, also get `ob` (unix s observed; `observed`).
"""
from __future__ import annotations

from types import SimpleNamespace

FORMAT_MINOR = 1                  # GoldIntelData.vm: trust fields present (the major FORMAT is unchanged)

BASIS = {"live": "", "last_seen": "S", "median": "M", "vendor": "V", "user": "U", "crafted": "C", "none": "X"}
FLAG = {"thin": "t", "lone_high": "l", "stale": "s", "provisional": "p", "falling": "f", "diverging": "d",
        "short_depth": "h", "not_listed": "n", "no_price": "x"}
DEMAND = {"good": "g", "rough": "r", "poor": "p"}

# The buy verdict (one rule for every in-game surface): never buy to resell on a falling or stale
# market, or on a price far from its median; be careful with thin, lone or short-history prices.
VERDICT_NO = frozenset({"falling", "diverging", "stale", "no_price"})
VERDICT_CAUTION = frozenset({"thin", "lone_high", "provisional", "short_depth", "not_listed"})
CONF_NO = 0.15
CONF_CAUTION = 0.35
TWO_LISTING_RATIO = 10.0          # 2 listings this far apart, no median to compare: the cheaper is the price


def code(basis: str | None, flags, listings: int | None = None) -> str:
    out = BASIS.get(basis or "none", "X")
    for f in flags or ():
        c = FLAG.get(f)
        if c and c not in out:
            out += c
            if c == "t" and listings is not None:
                out += str(int(listings))
    return out


def verdict(value, flags, conf) -> str:
    fl = set(flags or ())
    if value is None or fl & VERDICT_NO or (conf is not None and conf < CONF_NO):
        return "!"
    if fl & VERDICT_CAUTION or (conf is not None and conf < CONF_CAUTION):
        return "?"
    return ""


def pct(conf) -> int:
    return max(0, min(100, int(round(float(conf or 0) * 100))))


def row_fields(row: dict) -> dict:
    """Compact trust fields for one recommendation row carrying conf/age/basis/flags (market/quote.py)."""
    flags = list(row.get("flags") or [])
    if row.get("provisional") and "provisional" not in flags:
        flags.append("provisional")
    conf = row.get("conf")
    out: dict = {"cf": pct(conf)}
    if row.get("age") is not None:
        out["ag"] = int(row["age"]) // 60
    basis = row.get("basis") or ("none" if conf is None else "live")
    out["fl"] = code(basis, flags)
    v = verdict(0 if basis != "none" else None, flags, conf)
    if v:
        out["vd"] = v
    return out


def observed(row: dict, now_ms: int) -> dict:
    """{"ob": unix s of the row's newest observation} for a core-list row (deals, Neutral/Faction flips):
    `ag` counts from the file's `t`, which the quick write (cart send) moves on while these rows stay from
    the last full build, so the addon dates a row by `ob` when it has one (Data.lua D.rowTrust)."""
    if row.get("age") is None:
        return {}
    return {"ob": int(now_ms) // 1000 - int(row["age"])}


def _lo(d: dict | None) -> str:
    if not d or d.get("lo80") is None:
        return ""
    lo = float(d["lo80"])
    s = str(int(round(lo))) if lo >= 10 else f"{lo:.1f}".rstrip("0").rstrip(".")
    return s + DEMAND.get(d.get("label") or "", "")


class _Flag:
    __slots__ = ("code",)

    def __init__(self, c: str) -> None:
        self.code = c


def item_trust(model, key: str, *, st, observed_at: int | None, source: str | None, hv_days: list[tuple[int, int]],
               units_usual: float | None, snapshots: int, demand: dict | None, now: int, seen_at=None,
               last_seen=None) -> dict:
    """The sell quote and the guarded market value for one item, from data bulk_items already holds.

    The facts are set on a light stand-in for `analyse_item` (per-item analyses take minutes for a
    house's 8,000 items) and priced by the shared `TrustModel`, so the rules are the app's own.
    hv_days: (day, daily market value) for the median window, oldest first. seen_at(): the item's newest
    raw observation (only asked for items not in a current scan). last_seen(t): (market value, source) of the
    observation at t, the app's "last seen" price (TAB-PAR-003)."""

    from ..market.analysis import LONE_HIGH_RATIO, LONE_LISTINGS, THIN_LISTINGS
    from ..market.history import DAY_MS
    from ..market.stats import median_value, volatility
    vals = [v for _, v in hv_days]
    days = len(vals)
    med = median_value(vals) if days >= 3 else None        # rounded as the app's 30-day median (TAB-PAR-003)
    raw = st.market_value if st else None
    live = raw is not None
    extra: list[str] = []
    mv = raw
    lone = False
    if live:
        thin_now = (st.listings or 0) <= LONE_LISTINGS or bool(units_usual and (st.units or 0) < 0.25 * units_usual)
        if thin_now and med and raw >= LONE_HIGH_RATIO * med:
            lone, mv = True, med
        elif not med and (st.listings or 0) <= LONE_LISTINGS and st.min_unit and raw >= TWO_LISTING_RATIO * st.min_unit:
            # GI-040: no median to compare, two listings 10x apart: the cheaper one is the price
            mv, raw = st.min_unit, st.min_unit
            extra.append("lone_high")
    flags = []
    thin = bool(st and (st.thin or (st.listings or 0) < THIN_LISTINGS))
    if thin:
        flags.append(_Flag("thin_market"))
    last_day = hv_days[-1][0] if hv_days else None
    if live:
        obs, last = observed_at, raw
        med_obs = observed_at if last_day is not None and last_day == now // DAY_MS else (
            last_day * DAY_MS if last_day is not None else None)
    else:
        # no current scan: the last daily value, dated by its newest raw observation that day, else at the
        # START of its day (the oldest it can honestly be; market/history.py median_observed_at)
        obs = last_day * DAY_MS if last_day is not None else None
        t = seen_at() if seen_at is not None else None
        if obs is not None and t is not None and obs <= t <= min(now, obs + DAY_MS - 1):
            obs = t
        med_obs = obs
        last = hv_days[-1][1] if hv_days else None
        raw_last = last_seen(t) if (last_seen is not None and t is not None) else None
        if raw_last is not None and raw_last[0]:
            # the app's last seen: the newest raw observation's value, time and source (TAB-PAR-003)
            last, obs = raw_last[0], t
            source = source or raw_last[1]
    a = SimpleNamespace(live=live, observed_at=obs, raw_live_value=raw if live else None, market_value=mv,
                        flags=flags, days_of_history=days, hist_median_30d=med, lone_high=lone,
                        listings=st.listings if st else None, units=st.units if st else None, source=source,
                        snapshots_24h=max(1, snapshots or 1), demand={"label": (demand or {}).get("label")},
                        volatility_30d=volatility(vals), last_value=last, median_observed_at=med_obs)
    model._a[key] = a
    q = model.sell_price(key)
    qflags = list(q.flags) + [f for f in extra if f not in q.flags]
    return {"mv": mv, "rs": q.value, "conf": q.confidence, "observed_at": q.observed_at, "basis": q.basis,
            "flags": qflags, "listings": st.listings if st else None, "days": days, "med": med,
            "vd": verdict(q.value, qflags, q.confidence), "lo": _lo(demand)}


def item_code(t: dict) -> str:
    return code(t["basis"], t["flags"], t["listings"]) + t["vd"]


def house_defaults(ts) -> dict:
    """The most common code, confidence, days and demand letter of a house's rows (written once)."""
    from collections import Counter
    ts = list(ts)
    if not ts:
        return {}
    def mode(vals):
        c = Counter(v for v in vals if v not in (None, ""))
        return c.most_common(1)[0][0] if c else None
    out = {"c": mode(item_code(t) for t in ts) or "", "cf": mode(pct(t["conf"]) for t in ts),
           "days": mode(t["days"] for t in ts), "dt": mode(t["lo"][-1:] for t in ts if t["lo"][-1:].isalpha())}
    return {k: v for k, v in out.items() if v is not None}


def item_row(legacy: list[str], t: dict, newest_ms: int, now: int, n, tr: dict) -> str:
    """legacy: the five legacy fields, already rendered. tr: house_defaults()."""
    c = item_code(t)
    lo = t["lo"]
    if lo and lo[-1:].isalpha() and lo[-1:] == tr.get("dt"):
        lo = lo[:-1]
    if lo in ("0", "0.0") and legacy[2] in ("0", ""):
        lo = ""                                   # no sales seen: lo80 is 0 too
    cf = pct(t["conf"])
    ag = ""
    if t["observed_at"] is not None and t["observed_at"] != newest_ms:
        ag = str(max(0, now - t["observed_at"]) // 60_000)
    ext = ["" if c == tr.get("c") else (c or "L"), lo, "" if cf == tr.get("cf") else str(cf),
           "" if t["days"] == tr.get("days") else str(t["days"] or 0), ag,
           "" if t["rs"] == t["mv"] else (n(t["rs"]) or "0")]
    while ext and ext[-1] == "":
        ext.pop()
    return ",".join(legacy + ext)


def cart_trust(svc, cart: list[dict], market_ids: dict[str, str], now: int) -> dict[int, dict]:
    """Row trust for cart entries bought at an AH (index -> fields): the buy quote where it's bought."""
    from ..market.quote import TrustModel
    models: dict[str, TrustModel] = {}
    out: dict[int, dict] = {}
    for i, c in enumerate(cart):
        m = market_ids.get(c.get("from") or "")
        if not m:
            continue
        tm = models.setdefault(m, TrustModel(svc.repo, svc.h, m, now))
        from ..cartcheck import line_key
        q = tm.buy_price(line_key(c))         # a variant line: that variant's price (TAB-APPB-008)
        if q.value is None:
            # nothing current and no median: the last price seen, as the cart line is priced (cartcheck.price_now),
            # so the badge says "last seen", not "no price" next to a price (TAB-APPC-014, TAB-GAMEA-012)
            q2 = tm.buy_price(line_key(c), last_seen_alone=True)
            if q2.value is not None:
                q = q2
        f = row_fields({"conf": q.confidence, "age": q.age_s, "basis": q.basis, "flags": list(q.flags)})
        if q.value is not None and int(c.get("max") or 0) and q.value > int(c["max"]):
            f["fl"] += "o" if "o" not in f["fl"] else ""          # over your max: the cheapest now costs more
        out[i] = f
    return out


def market_ids(repo, today: int) -> dict[str, str]:
    """House kind (horde/alliance/neutral) -> market id, as the data file names them."""
    from .datafile import file_markets
    return {kind: m for kind, m, _ in file_markets(repo, today)}
