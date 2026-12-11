"""Cart lines: the price each line was planned on, how old that price is, the expected profit, and a
re-check against the latest data.

Every entry may carry (all optional, older carts have none of them):
  price   copper per unit the plan expected to pay (what the page saw), or filled in from the latest
          market value of the house you buy at when the line was saved
  seen    when that price was observed (ms)
  added   when the line went into the cart (ms)
  profit  expected profit per unit, from the page that added it (a shuffle puts its whole profit on its
          main input). Without it, an estimate from `sell` and `price` after the AH cut is shown, marked so.
  market  the market the page was showing when the line was added (to find the house to re-price at)
  var     the item variant (random suffix: "sfx:1203", "bz:...") the line was added for: two variants of
          one item are two lines, each priced as its own variant (TAB-APPB-008). Without it: the plain item.

A re-check never changes what you planned: it stores its result next to the cart ("cart.check") so the
page can flag lines whose price moved more than the threshold, went over the price limit, or whose
data is stale. Nothing is made up: a line without data says so."""
from __future__ import annotations
import logging
import re
log = logging.getLogger(__name__)

HOUSES = ("neutral", "alliance", "horde")
from .fees import cut_rate as _cut, kind_cuts
CUT = kind_cuts()                 # the one table (fees.py)
DEFAULT_THRESHOLD = 0.10          # flag a line whose price moved more than 10%
STALE_H = 12                      # ... or whose newest price is older than this (Blizzard snapshots come every 4-10 h)


VAR_RE = re.compile(r"^[a-z]{1,8}:[0-9A-Za-z.;=,:\-]{0,72}$")


def clean_var(v) -> str | None:
    """A posted line's variant ("" / None: the plain item); raises ValueError for one that isn't a variant key."""
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not VAR_RE.match(v):
        raise ValueError("bad variant")
    return v


def line_key(it: dict) -> str:
    """The item key a cart line is priced at: its variant's when it has one (TAB-APPB-008)."""
    v = it.get("var")
    return f"{int(it['id'])}|{v}" if isinstance(v, str) and v else str(int(it["id"]))


def _int_or_none(v, lo=None):
    if v is None or v == "":
        return None
    try:
        x = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return None if lo is not None and x < lo else x


def clean_extra(w: dict) -> dict:
    """The optional fields of one posted cart entry, validated."""
    out = {}
    p = _int_or_none(w.get("profit"))
    if p is not None and abs(p) < 10**10:
        out["profit"] = p
    for k in ("price", "seen", "added"):
        v = _int_or_none(w.get(k), 1 if k == "price" else 0)
        if v is not None:
            out[k] = v
    m = w.get("market")
    if isinstance(m, str) and m and len(m) <= 60:
        out["market"] = m
    rc = _conf_or_none(w.get("rconf"))
    if rc is not None:
        # the recommendation's own confidence as the page showed it (conf_effective), for the calibration of
        # confidence against realised trades (services/calibration.py); absent stays absent, never 0
        out["rconf"] = rc
    return out


def _conf_or_none(v) -> float | None:
    """A confidence in [0, 1] (rounded to 3 places), else None."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, 3) if 0.0 <= x <= 1.0 else None


def buy_market(svc, it: dict, fallback: str | None = None) -> str | None:
    """The market id of the house this line buys at, or None when it can't be told."""
    frm = it.get("from")
    if frm not in HOUSES:
        return None
    for m in (it.get("market"), fallback):
        if not m:
            continue
        mk = svc.repo.get_market(m)
        if not mk:
            continue
        if mk.faction == frm:
            return m
        if it.get("group", "cross") != "cross":
            return m                      # bought "here": the market the page was showing
        for a, b in svc.house_pairs(m):
            for x in (a, b):
                xm = svc.repo.get_market(x)
                if xm and xm.faction == frm:
                    return x
    return None


def price_now(svc, market_id: str, item_id: int | str, now: int) -> dict:
    """The latest price of a line, with the shared buy-side quote (market/quote.py): `buy` is what buying
    costs by the trust model (live listings; not current: the higher of the median and the last price
    seen, flagged), `quote` its basis, age, confidence and flags."""
    pv = svc.h.live_price(market_id, str(item_id), now)
    from .market.quote import TrustModel
    tm = TrustModel(svc.repo, svc.h, market_id, now)
    q = tm.buy_price(str(item_id))
    if q.value is None and pv.last_value:
        # nothing current and no median: the last price seen is all there is. Its quote says so (basis
        # last_seen, its age and confidence) rather than "no price" next to a price (TAB-APPC-014)
        q2 = tm.buy_price(str(item_id), last_seen_alone=True)
        if q2.value is not None:
            q = q2
    return {"value": pv.value if pv.is_live else None, "last": pv.last_value, "observed_at": pv.observed_at,
            "live": pv.is_live, "source": pv.source, "buy": q.value, "quote": q}


def fill_prices(svc, items: list[dict], prev: dict[str, dict], market_hint: str | None, now: int) -> None:
    """Keep what an entry already had; give new AH lines the price and age of the latest data."""
    for it in items:
        old = prev.get(it["k"])
        same = (old is not None and int(old.get("id", -1)) == it["id"] and old.get("from") == it["from"]
                and (old.get("var") or None) == (it.get("var") or None)
                and it.get("added") in (None, old.get("added")))      # a new "added" = added again: price it again
        for k in ("added", "price", "seen", "market", "profit", "basis", "conf"):
            if k not in it and same and old.get(k) is not None:
                it[k] = old[k]
        it.setdefault("added", now)
        if market_hint and "market" not in it:
            it["market"] = market_hint
        if "price" in it or it["from"] not in HOUSES:
            continue
        try:                       # pricing is a nicety: it must never stop the cart saving or sending
            m = buy_market(svc, it, market_hint)
            if not m:
                continue
            p = price_now(svc, m, line_key(it), now)
        except Exception as e:  # noqa: BLE001
            log.warning("cart: couldn't price %s at %s: %s", it.get("id"), it.get("from"), e)
            continue
        q = p["quote"]
        v = p["value"] or q.value or p["last"]
        if v:
            # the trust model's buy price: never a median below the last price seen (GI-002)
            it["price"], it["seen"] = int(v), (p["observed_at"] if p["value"] else q.observed_at or p["observed_at"])
            it["basis"], it["conf"] = q.basis, q.confidence
            if not p["value"] and not q.value:
                # priced from the last price seen alone, too old even for a last-seen quote: say so
                it["basis"], it["conf"] = "last_seen", 0.0


def profit_of(it: dict) -> tuple[int | None, str | None]:
    """(expected profit per unit, how it was worked out)."""
    if it.get("profit") is not None:
        return int(it["profit"]), "from the page that added it"
    sell, price = it.get("sell") or 0, it.get("price")
    if it.get("from") == "vendor" and not price:
        price = it.get("max")
    if not sell or not price:
        return None, None
    to = it.get("to") or ""
    if to in HOUSES:
        return round(sell * (1 - _cut(to)) - price), f"estimate: sell {sell}c less the {to} AH cut, minus price {price}c"
    if to == "vendor":
        return round(sell - price), f"estimate: vendor pays {sell}c, minus price {price}c"
    if it.get("group") == "item" and it.get("from") in HOUSES:
        return (round(sell * (1 - _cut(it["from"])) - price),
                f"estimate: 30-day median {sell}c less the AH cut, minus price {price}c")
    return round(sell - price), f"estimate: worth {sell}c, minus price {price}c"


def recheck(svc, items: list[dict], *, market_hint: str | None, now: int,
            threshold: float = DEFAULT_THRESHOLD, stale_h: float = STALE_H) -> dict[str, dict]:
    """Re-price every AH line from the latest data. Returns {cart key: result}."""
    out: dict[str, dict] = {}
    memo: dict[tuple[str, str], dict] = {}
    for it in items:
        r: dict = {"at": now, "flags": []}
        out[it["k"]] = r
        if it.get("from") == "vendor":
            r["flags"].append("vendor")
            r["note"] = "vendor price: buy from the merchant"
            continue
        m = buy_market(svc, it, market_hint)
        if not m:
            r["flags"].append("no_data")
            r["note"] = "can't tell which market to price this house at"
            continue
        key = (m, line_key(it))
        if key not in memo:
            memo[key] = price_now(svc, m, key[1], now)
        p = memo[key]
        r["market"] = m
        r["seen"] = p["observed_at"]
        r["now"] = p["value"]
        r["last"] = p["last"]
        q = p.get("quote")
        if q is not None:                                 # the shared trust fields (market/quote.py)
            r.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, basis=q.basis, buy_now=q.value,
                     trust_flags=list(q.flags))
        if not p["observed_at"]:
            r["flags"].append("no_data")
            r["note"] = "no observations of this item at this house"
            continue
        age_h = (now - p["observed_at"]) / 3_600_000
        r["age_h"] = round(age_h, 1)
        if not p["live"] or age_h > stale_h:
            r["flags"].append("stale")
        # compare like with like (GB-167): a line fill_prices priced from the trust model's buy price
        # (not live: max(median, last seen); it then carries `basis`) is compared with that same buy price,
        # not with the raw last price; a line the page priced itself with the raw prices, as before
        quote_buy = q.value if q is not None else None
        if p["value"]:
            cur = p["value"]
        elif it.get("basis") and quote_buy:
            cur = quote_buy
        else:
            cur = p["last"] or quote_buy
        r["cmp"] = cur
        was = it.get("price")
        if cur and was:
            ch = (cur - was) / was
            r["change"] = round(ch, 4)
            if abs(ch) > threshold:
                r["flags"].append("moved_up" if ch > 0 else "moved_down")
            prof, _ = profit_of(it)
            if prof is not None:
                r["profit_now"] = round(prof - (cur - was))     # the buy side re-priced; the sale price as planned
        if cur and it.get("max") and cur > it["max"]:
            r["flags"].append("over_limit")
        r["threshold"] = threshold
    return out
