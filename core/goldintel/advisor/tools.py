"""The advisor's read-only tools: each wraps an existing service, never SQL, files or the shell.

Every tool
- declares a JSON schema that is ENFORCED (validate_args): types, enums, `limit` clamped to 1..20, unknown
  arguments refused with a clear message, returned to the model as data (never a traceback);
- returns plain JSON-able data; an error is data too ({"error": ...});
- tags every market row with the trust fields (A4): observed_at, data_age (words), basis/source, confidence and
  `stale: true` when the data behind it is stale;
- respects the selected character (A6): recipes it can't craft are left out (and counted), rows costing more than
  its observed gold are marked `over_your_gold`, farms recorded above its level `above_your_level`; when an
  attribute was never recorded the tool says so (`missing`) instead of guessing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..flipping.engine import CapitalRules
from ..market.history import DAY_MS, NEWEST_SCAN_MAX_MS
from .grounding import INJECTION_REMOVED, age_words, looks_like_instruction
from .prefs import load_prefs

SUPPORTED, SPECULATIVE = "supported by current data", "speculative"      # evidence labels a data row can carry

PROFILES = {
    "low_risk": {"strategy": "conservative", "risk": "low"},
    "balanced": {"strategy": "balanced", "risk": "medium"},
    "high_risk": {"strategy": "aggressive", "risk": "high"},
    "max_profit": {"strategy": "aggressive", "risk": "high"},
    "minimal_time": {"strategy": "commodity", "risk": "medium"},
    "no_capital": {"strategy": "conservative", "risk": "low"},
}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 20}
ITEM = {"type": "string", "maxLength": 100}
STALE_S = NEWEST_SCAN_MAX_MS // 1000          # a price older than the newest-scan window isn't "now"
COMPARE_KINDS = ("flip", "cross", "craft", "farm", "vendor")
_RISK_RANK = {"low": 0, "medium": 1, "high": 2}
_KB_CATEGORIES = ("ah_trading", "crafting", "gathering", "intelligence", "capital")      # strategy_kb.CATEGORIES
_KB_STATUSES = ("hypothesis", "unverified", "plausible", "verified", "data-supported", "inapplicable")


class ToolInputError(ValueError):
    """The model passed arguments the tool's schema doesn't allow."""


@dataclass
class Tool:
    name: str
    description: str
    params: dict
    fn: Callable[..., Any]
    required: list[str] = field(default_factory=list)

    def spec(self) -> dict:
        schema: dict = {"type": "object", "properties": self.params, "additionalProperties": False}
        if self.required:
            schema["required"] = list(self.required)
        return {"name": self.name, "description": self.description, "input_schema": schema}


def validate_args(tool: Tool, args: Any) -> dict:
    """The arguments as the schema allows them, or ToolInputError with a message the model can act on."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolInputError(f"{tool.name}: arguments must be a JSON object")
    unknown = sorted(str(k) for k in args if k not in tool.params)
    if unknown:
        allowed = ", ".join(tool.params) or "no arguments"
        raise ToolInputError(f"{tool.name}: unknown argument(s) {', '.join(unknown)}; it accepts: {allowed}")
    out: dict = {}
    for k, v in args.items():
        sch = tool.params[k]
        if v is None:
            continue
        t = sch.get("type")
        if t == "integer":
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            elif isinstance(v, str) and re.fullmatch(r"\s*-?\d{1,15}\s*", v):
                v = int(v)
            if isinstance(v, bool) or not isinstance(v, int):
                raise ToolInputError(f"{tool.name}: {k} must be a whole number")
            if sch.get("minimum") is not None:
                v = max(int(sch["minimum"]), v)
            if sch.get("maximum") is not None:
                v = min(int(sch["maximum"]), v)
        elif t == "string":
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                v = str(v)
            if not isinstance(v, str):
                raise ToolInputError(f"{tool.name}: {k} must be text")
            v = v.strip()[:int(sch.get("maxLength", 100))]
            if not v:
                continue
            if "enum" in sch and v not in sch["enum"]:
                raise ToolInputError(f"{tool.name}: {k} must be one of: {', '.join(sch['enum'])}")
        elif t == "array" and (sch.get("items") or {}).get("type") == "object":
            # a list of {item, qty}: "Linen Cloth:20, Silk Cloth:5" is read the same way
            if isinstance(v, str):
                v = [dict(zip(("item", "qty"), (x.rsplit(":", 1) + ["1"])[:2])) for x in v.split(",") if x.strip()]
            if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
                raise ToolInputError(f"{tool.name}: {k} must be a list of objects like {{item, qty}}")
            rows = []
            for x in v[:int(sch.get("maxItems", 25))]:
                name, qty = x.get("item"), x.get("qty")
                if isinstance(qty, str) and re.fullmatch(r"\s*\d{1,9}\s*", qty):
                    qty = int(qty)
                if not isinstance(name, (str, int)) or isinstance(name, bool) or not str(name).strip():
                    raise ToolInputError(f"{tool.name}: every {k} entry needs an item")
                if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= 100000:
                    raise ToolInputError(f"{tool.name}: every {k} entry needs a qty from 1 to 100000")
                rows.append({"item": str(name).strip()[:100], "qty": qty})
            v = rows
        elif t == "array":
            if isinstance(v, str):
                v = [x.strip() for x in v.split(",") if x.strip()]
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ToolInputError(f"{tool.name}: {k} must be a list of text values")
            enum = (sch.get("items") or {}).get("enum")
            bad = [x for x in v if enum and x not in enum]
            if bad:
                raise ToolInputError(f"{tool.name}: {k} values must be from: {', '.join(enum or [])}")
            v = list(dict.fromkeys(v))[:10]
        elif t == "boolean":
            if not isinstance(v, bool):
                raise ToolInputError(f"{tool.name}: {k} must be true or false")
        out[k] = v
    missing = [r for r in tool.required if r not in out]
    if missing:
        raise ToolInputError(f"{tool.name}: missing required argument(s): {', '.join(missing)}")
    return out


def trust(now: int, *, observed_at: Any = None, age_s: Any = None, conf: Any = None, basis: Any = None,
          flags: Any = None, source: Any = None) -> dict:
    """The trust fields every market row carries (A4)."""
    if age_s is None and isinstance(observed_at, (int, float)) and observed_at:
        age_s = max(0, (now - int(observed_at)) // 1000)
    if isinstance(age_s, bool) or not isinstance(age_s, (int, float)):
        age_s = None
    codes = [f if isinstance(f, str) else f.get("code") for f in (flags or []) if isinstance(f, (str, dict))]
    stale = "stale" in codes or (age_s is not None and age_s > STALE_S)
    out = {"observed_at": observed_at if isinstance(observed_at, (int, float)) and observed_at else None,
           "data_age": age_words(age_s), "basis": basis or source or None,
           "confidence": None if conf is None or isinstance(conf, (dict, str)) else round(float(conf), 3)}
    if stale:
        out["stale"] = True
    # the evidence label (A-EV): fresh, rated data supports a row; stale, unrated or weak data makes it speculative
    c = out["confidence"]
    weak = (stale or age_s is None or not isinstance(c, float) or c < 0.4
            or bool({"theoretical", "provisional"} & set(codes)))
    out["evidence"] = SPECULATIVE if weak else SUPPORTED
    return out


def speculative(row: dict) -> dict:
    """Cap a row's evidence label at 'speculative' (a forecast, or a strategy not verified on Forever)."""
    row["evidence"] = SPECULATIVE
    return row


def sanitize(obj: Any) -> tuple[Any, int]:
    """Retrieved text is data: a string in a tool result that reads like an instruction to the model (an item
    name, an event note, a guide summary...) is replaced, and counted. Returns (clean result, strings removed)."""
    n = 0

    def walk(o: Any) -> Any:
        nonlocal n
        if isinstance(o, str):
            if looks_like_instruction(o):
                n += 1
                return INJECTION_REMOVED
            return o
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [walk(v) for v in o]
        return o
    out = walk(obj)
    if n and isinstance(out, dict):
        out["untrusted_text_removed"] = n
    return out, n


def _add_trust(row: dict, now: int, ts_keys: tuple[str, ...] = ("data_as_of", "observed_at")) -> dict:
    q: dict = row["quote"] if isinstance(row.get("quote"), dict) else {}
    ts = next((row.get(k) for k in ts_keys if row.get(k)), None) or q.get("observed_at")
    age = row.get("age") if isinstance(row.get("age"), (int, float)) else q.get("age_s")
    conf = row.get("conf", row.get("confidence", q.get("confidence")))
    row.update(trust(now, observed_at=ts, age_s=age, conf=conf, basis=row.get("basis") or q.get("basis"),
                     flags=list(row.get("flags") or []) + list(q.get("flags") or []), source=row.get("source")))
    return row


def _slim(r: dict, keys: tuple[str, ...]) -> dict:
    return {k: r[k] for k in keys if k in r}


def slim_demand(d: dict | None) -> dict | None:
    """A sales estimate as the advisor shows it: the rate, its 80% range and trust, demand.explain's sentence and
    the caveat codes. When relisting is suspected (cancel-and-relist looks like a sale in Blizzard's data) it says
    so and `size_on_per_day` is the adjusted low end (sales_adj_lo): size on that, never on the raw rate."""
    if not d:
        return None
    from ..market import demand as dm
    if "caveats" not in d:
        d = dm.annotate(dict(d)) or d
    out: dict = {"per_day": d.get("units_per_day"), "range80": d.get("range80"), "trust": d.get("trust") or d.get("label"),
                 "explain": dm.explain(d), "caveats": [c["code"] for c in d.get("caveats") or []] or None}
    if d.get("churn_suspect"):
        out.update(churn_suspect=True, caveat="relisting suspected: part of these 'sales' may be cancel-and-relist",
                   sales_adj=d.get("sales_adj"), sales_adj_lo=d.get("sales_adj_lo"),
                   size_on_per_day=d.get("sales_adj_lo"))
    else:
        out["size_on_per_day"] = dm.sizing(d)
    out.update(dm.external_keys(d))          # demand_method / demand_external, only when TSM's figures shaped it
    return out


XS_NOTE = "figures from TradeSkillMaster via Umbral Market; credit them if quoted"


def credit_external(out: Any) -> Any:
    """A tool result that carries third-party figures (any dict in it with demand_external set) gets the
    provider credits (`credits`) and a note the model sees (`external_note`), once, at its top level.
    Anything else is returned unchanged."""
    if not isinstance(out, dict):
        return out
    kinds: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            k = o.get("demand_external")
            if isinstance(k, str):
                kinds.append(k)
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(out)
    if not kinds:
        return out
    from ..market.demand import external_credits
    cr = external_credits(kinds)
    if cr:
        out["credits"] = cr
        out["external_note"] = XS_NOTE
    return out


_STOP_KEYS = {"max_buy": ("value", "now", "basis"), "min_sell": ("value", "now", "notes", "basis"),
              "expires": ("value", "expired", "basis"), "queue": ("value", "basis")}


def _stops(st: dict | None) -> dict:
    st = st or {}
    out = {k: _slim(st[k], keys) for k, keys in _STOP_KEYS.items() if isinstance(st.get(k), dict)}
    if st.get("unknown"):
        out["unknown"] = st["unknown"]
    return out


def build_tools(svc, market_id: str | None, character_id: int | None, profile: str) -> dict[str, Tool]:
    prof = PROFILES.get(profile, PROFILES["balanced"])
    m = market_id or svc.default_market()
    now = svc.clock()
    memo: dict = {}

    def need_market() -> str:
        if not m:
            raise ValueError("no market data imported yet")
        return m

    def prefs() -> dict:
        if "prefs" not in memo:
            memo["prefs"] = load_prefs(svc.repo)
        return memo["prefs"]

    def char() -> dict | None:
        if "char" not in memo:
            memo["char"] = (next((x for x in svc.characters() if x["character_id"] == character_id), None)
                            if character_id else None)
        return memo["char"]

    def eligibility(row: dict, cost: Any) -> dict:
        c = char()
        if isinstance(cost, (int, float)) and c is not None and c.get("gold") is not None and cost > c["gold"]:
            row["over_your_gold"] = True
        lim = prefs().get("capital_limit")
        if isinstance(cost, (int, float)) and lim and cost > lim:
            row["over_capital_limit"] = True
        return row

    def demand_of(key: Any) -> dict | None:
        """The sales estimate of one item at this house, as slim_demand shows it (memoised per turn)."""
        if key is None or not m:
            return None
        k = str(key)
        dm_memo = memo.setdefault("demand", {})
        if k not in dm_memo:
            from ..market import demand as dm
            try:
                dm_memo[k] = slim_demand(dm.estimate(svc.repo, m, k, now))
            except Exception:  # noqa: BLE001 - no demand tables: unknown, never zero
                dm_memo[k] = None
        return dm_memo[k]

    def with_demand(row: dict, key: Any) -> dict:
        d = demand_of(key)
        if d is not None:
            row["demand"] = d
            if d.get("churn_suspect"):
                speculative(row)                     # a rate that may be relisting supports no recommendation
        return row

    def resolve_item(item: str) -> tuple[str | None, str | None]:
        mk = need_market()
        if re.fullmatch(r"\d{1,10}(:[\w:]+)?", item):
            return item, None
        hits = svc.search_items(mk, item, limit=5)
        exact = [h for h in hits if (h.get("name") or "").lower() == item.lower()]
        if exact or hits:
            h = (exact or hits)[0]
            return h["item_key"], h.get("name")
        return None, None

    # ── market ──────────────────────────────────────────────────────────────────────────────────────
    def get_item_market(item: str):
        mk = need_market()
        key, _ = resolve_item(item)
        if key is None:
            return {"found": False, "query": item, "missing": f"no item named '{item}' with market data at this house"}
        d = svc.item_detail(mk, key, days=30)
        a = d["analysis"]
        slimq = lambda q: {k: q.get(k) for k in ("value", "basis", "label", "confidence", "age_s", "flags", "last_seen",  # noqa: E731
                                                 "last_seen_at", "median")} if q else None
        sq = d.get("sell_quote") or {}
        out = {"buy_quote": slimq(d.get("buy_quote")), "sell_quote": slimq(sq),
               "item_key": key, "name": a["name"], "market_value": a["market_value"], "live": a["live"],
               "source": a["source"], "median_30d": a["hist_median_30d"],
               "avg_30d": a["hist_avg_30d"], "days_of_history": a["days_of_history"], "trends": a["trends"],
               "volatility_30d": a["volatility_30d"], "units_listed": a["units"],
               "demand": slim_demand(a["demand"]), "flags": [f.get("code") if isinstance(f, dict) else f for f in a["flags"]],
               "flag_details": [f.get("detail") for f in a["flags"] if isinstance(f, dict)], "signal": d["signal"]}
        conf = a["confidence"].get("score") if isinstance(a["confidence"], dict) else a["confidence"]
        out.update(trust(now, observed_at=a["observed_at"], conf=conf, basis=sq.get("basis") or a["source"],
                         flags=a["flags"] + list(sq.get("flags") or [])))
        if a["market_value"] is None:
            out["missing"] = "no current price at this house"
        return out

    def get_item_history(item: str, days: int = 14):
        mk = need_market()
        key, name = resolve_item(item)
        if key is None:
            return {"found": False, "query": item, "missing": f"no item named '{item}' with price history here"}
        today = now // DAY_MS
        rows = svc.repo.price_daily(mk, key, today - days, today) if hasattr(svc.repo, "price_daily") else []
        import datetime as _dt
        out_rows = [{"date": _dt.datetime.fromtimestamp(r["day"] * 86400, _dt.timezone.utc).strftime("%Y-%m-%d"),
                     "min_unit": r.get("min_unit"), "median_unit": r.get("median_unit"),
                     "market_value": r.get("market_value"), "units_listed": r.get("units_listed"),
                     "snapshots": r.get("snapshots"), "confidence": r.get("confidence")} for r in rows][-days:]
        res = {"item_key": key, "name": name or svc.names([key]).get(key), "days_requested": days,
               "days_with_data": len(out_rows), "rows": out_rows,
               "basis": "daily rollups of your AH scans (one row per day with data)"}
        if len(out_rows) < 5:
            res["missing"] = f"only {len(out_rows)} day(s) of prices: too short a history to trust a trend"
        last = rows[-1] if rows else None
        seen = svc.repo.latest_snapshot_time(mk, key, now) if hasattr(svc.repo, "latest_snapshot_time") else None
        res.update(trust(now, observed_at=seen, conf=(last or {}).get("confidence"), basis="daily rollup"))
        return res

    def list_flips(strategy: str | None = None, limit: int = 5):
        f = svc.flips(need_market(), strategy or prof["strategy"])
        keys = ("item_key", "name", "buy_below", "units_available", "acquisition_cost", "expected_resale_unit",
                "expected_net_profit", "roi", "est_days_to_sell", "liquidity", "risk", "confidence", "data_as_of",
                "provisional", "conf", "age", "basis", "flags")
        rows = [eligibility(_add_trust(_slim(o, keys), now), o.get("acquisition_cost"))
                for o in f["opportunities"][:limit]]
        return {"strategy": f["strategy"]["name"], "opportunities": rows, "evaluated": f["evaluated"], "fees": f["fees"]}

    def list_cross_ah_flips(limit: int = 5):
        d = svc.cross_ah(need_market())
        keys = ("item_key", "name", "direction", "buy_market", "sell_market", "buy_below", "units", "cost", "sell_unit",
                "cut_rate", "profit", "profit_per_unit", "roi", "risk", "liquidity", "confidence", "buy_observed_at",
                "sell_observed_at", "conf", "age", "basis", "flags")
        rows = [eligibility(_add_trust(_slim(o, keys), now, ("buy_observed_at", "sell_observed_at")), o.get("cost"))
                for o in d["opportunities"][:limit]]
        return {"houses": d["pairs"], "opportunities": rows, "evaluated": d["evaluated"],
                "skipped_reasons": d["rejection_reasons"], "cut_rate": d["fees"]["cut_rate"]}

    def list_vendor_flips(limit: int = 5):
        v = svc.vendor_flips_both(need_market())
        to_ah = [eligibility(_add_trust(_slim(r, ("item_id", "name", "vendor_price", "ah_value", "profit_per_unit", "roi",
                                                  "sold_per_day", "demand_method", "demand_external", "profit_per_day", "suggest_units", "warn",
                                                  "observed_at", "basis", "conf")), now),
                             (r.get("vendor_price") or 0) * (r.get("suggest_units") or 1)) for r in v["vendor_to_ah"][:limit]]
        to_v = [eligibility(_add_trust(_slim(r, ("item_id", "name", "units", "cost", "cheapest", "max_unit", "vendor_sell",
                                                 "profit", "conf")), now), r.get("cost"))
                for r in v["ah_to_vendor"][:limit]]
        for r in to_v:
            r.update(trust(now, observed_at=v.get("scan_at"), conf=r.get("conf"), basis="your latest full scan"))
        out = {"vendor_to_ah": to_ah, "ah_to_vendor": to_v, "scan_age_h": v.get("scan_age_h"),
               "scan_stale": v.get("scan_stale"), "cut_rate": v.get("cut_rate"), "notes": v.get("notes")}
        if not to_ah and not to_v:
            out["missing"] = "no vendor flip passes right now" + (" (your latest full scan is stale)" if v.get("scan_stale") else "")
        return out

    def list_swing_trades(limit: int = 5):
        s = svc.swing(need_market())
        rows = [speculative(eligibility(_add_trust(_slim(o, ("item_key", "name", "units", "buy_below", "expected_sell",
                                                             "cost", "expected_profit", "prob_profit", "horizon_days",
                                                             "conf", "age", "basis", "flags", "observed_at")), now),
                                        o.get("cost"))) for o in s.get("opportunities", [])[:limit]]   # a forecast
        out = {"horizon_days": s.get("horizon_days"), "opportunities": rows, "evaluated": s.get("evaluated"),
               "skipped": s.get("skipped", [])[:5], "near_misses": s.get("near_misses", [])[:3],
               "basis": "forecast checked against past days; an estimate"}
        if not rows:
            out["missing"] = "no swing trade passes the filters right now (see skipped)"
        return out

    def act_row(r: dict) -> dict:
        """One opportunity-layer row: its numbers, why it ranks where it does, its stop conditions."""
        o = r.get("opp") or {}
        out = _slim(r, ("id", "kind", "name", "plan", "qty", "cost", "profit", "p10", "days", "gpd", "conf", "score",
                        "score_rank", "profession", "recipe_id", "funding"))
        out["rank_reason"] = o.get("rank_reason")
        out["stops"] = _stops(r.get("stops"))
        el = r.get("eligibility") or {}
        out["eligibility"] = {k: el.get(k) for k in ("ok", "reasons", "not_applied") if el.get(k) not in (None, [])}
        # the one confidence every surface shows (services/opportunities.freshen): conf aged to now
        out.update(trust(now, observed_at=o.get("observed_at"), age_s=o.get("age_s"), conf=r.get("conf_effective", r.get("conf")),
                         basis="Opportunities board (opportunity layer)", flags=o.get("flags")))
        if r.get("kind") in ("swing", "disenchant"):
            speculative(out)
        sell = next((x.get("item_key") for x in o.get("items") or [] if x.get("role") == "sell"), None)
        return eligibility(with_demand(out, sell), r.get("cost"))

    def best_actions(kind, limit, risk, objective, capital, id):  # noqa: A002
        from ..services import opportunities as opp
        mk = need_market()
        if id:
            b = opp.layered_board(svc, mk, rank="score", risk=risk, objective=objective, capital=capital, now=now,
                                  store=False)     # read-only: the same build the board serves, never stored here
            rows = b["rows"] + list(b.get("needs_recipe") or [])
            q = id.lower()
            hit = next((r for r in rows if r["id"].lower() == q), None) or \
                next((r for r in rows if q in (r.get("name") or "").lower() or q in r["id"].lower()), None)
            if hit is None:
                return {"found": False, "query": id, "missing": f"no opportunity '{id}' on the board right now"}
            out = act_row(hit)
            sp = hit.get("score_parts") or {}
            out["score_parts"] = _slim(sp, ("objective", "unit", "risk", "ev", "p10", "risk_haircut", "ce", "t",
                                            "t_basis", "conf", "delivered_basis", "q", "score", "unranked"))
            out["opportunity_cost"] = hit.get("opportunity_cost")
            if hit.get("needs_recipe") or "score_if_learned" in hit:
                out["score_if_learned"] = hit.get("score_if_learned")
            out["prefs"] = _slim(b.get("prefs") or {}, ("risk", "objective", "max_days", "min_conf"))
            out["capital"] = b.get("capital")
            return out
        b = opp.best_actions(svc, mk, n=limit if not kind else 50, risk=risk, objective=objective, capital=capital)
        acts = [a for a in b["actions"] if not kind or a.get("kind") == kind][:limit]
        out = {"actions": [act_row(a) for a in acts], "eligible": b.get("eligible"), "score_unit": b.get("score_unit"),
               "prefs": _slim(b.get("prefs") or {}, ("risk", "objective", "max_days", "min_conf")),
               "capital": b.get("capital"),
               "ineligible": [_slim(x, ("kind", "name", "cost", "profit", "reasons")) for x in (b.get("ineligible") or [])[:5]],
               "needs_recipe": len(b.get("needs_recipe") or []), "errors": b.get("errors") or None,
               "measure": "score = risk-adjusted expected profit per unit of time x data quality; p10 = a worse case"}
        if not acts:
            out["missing"] = b.get("empty_reason") or "no eligible opportunity right now"
        return out

    def get_opportunities(kind: str | None = None, limit: int = 5, risk: str | None = None,
                          objective: str | None = None, capital: int | None = None, id: str | None = None):  # noqa: A002
        from ..services import opportunities as opp
        if id or risk or objective or capital is not None:
            return best_actions(kind, limit, risk, objective, capital, id)
        mk = need_market()
        # the dashboard's board (stored while current, else built: read-only, not stored), aged to now
        board = opp.board_for(svc, mk, now, store=False)
        rows = [r for r in board.get("rows", []) if not kind or r.get("kind") == kind]
        c = char()
        excluded = 0
        if c is not None:
            known = set(svc.repo.known_recipe_ids(c["character_id"]))
            keep = []
            for r in rows:
                if r.get("kind") in ("craft", "shuffle") and r.get("recipe_id") and r["recipe_id"] not in known:
                    excluded += 1
                    continue
                keep.append(r)
            rows = keep
        scan = svc.newest_snapshot_at(mk) if hasattr(svc, "newest_snapshot_at") else None
        out_rows = []
        for r in rows[:limit]:
            o = _slim(r, ("id", "kind", "label", "name", "plan", "qty", "cost", "profit", "roi", "gpd", "days", "p10",
                          "buy_at", "sell_at", "profession", "recipe_id"))
            cb = r.get("conf_basis") or {}
            o["conf"] = r.get("conf_effective", r.get("conf"))     # the figure the dashboard shows, aged to now
            o.update(trust(now, observed_at=cb.get("observed_at") or scan, conf=r.get("conf_effective", r.get("conf")),
                           basis="Opportunities board"))
            if r.get("kind") in ("swing", "disenchant"):          # a forecast / yields unconfirmed on Forever
                speculative(o)
            out_rows.append(eligibility(o, r.get("cost")))
        out = {"rows": out_rows, "total": len(rows), "counts": board.get("counts"),
               "measure": "gpd = expected profit per day the gold is tied up; p10 = a worse-case profit",
               "errors": board.get("errors") or None}
        if excluded:
            out["excluded_not_your_recipes"] = excluded
        if not out_rows:
            out["missing"] = "nothing on the board" + (f" of kind {kind}" if kind else "")
        return out

    def get_shared_sales(item: str | None = None, limit: int = 8):
        from ..sources import shared_sales as ss
        mk = need_market()
        v = ss.items_view(svc.repo, mk, ss.DAYS, now)
        rows = v.get("rows", [])
        if item:
            rows = [r for r in rows if item.lower() in str(r.get("name") or r.get("item_key") or "").lower()]
        rows = [_slim(r, ("item_key", "name", "units", "median_unit", "low_unit", "high_unit", "sellers",
                          "days_with_sales", "contributors", "your_units", "current")) for r in rows[:limit]]
        for r in rows:
            r.update(trust(now, observed_at=v.get("fetched_at"), basis="other players' shared sales"))
        out = {"rows": rows, "days": v.get("days"), "items": v.get("items"), "fetched_at": v.get("fetched_at"),
               "using_shared_sales": v.get("use"), "note": v.get("note")}
        if not rows:
            out["missing"] = ("no shared sales downloaded for this house" if not v.get("fetched_at")
                              else "no shared sales match" + (f" '{item}'" if item else ""))
        return out

    def get_track_record():
        from ..services import track_record
        t = track_record.summary(svc.repo, now)
        recent = t["recent"][:5]
        names = svc.names([str(r["item_id"]) for r in recent]) if recent else {}
        out = {"strategies": t["strategies"], "recent": [{**_slim(r, ("strategy", "item_id", "predicted", "realised",
                                                                     "units_sold", "added_at")),
                                                          "name": names.get(str(r["item_id"]))} for r in recent],
               "min_resolved": t["min_resolved"], "notes": t["notes"][:2]}
        if not any(s.get("resolved") for s in t["strategies"]):
            out["missing"] = "no prediction has an outcome yet: nothing to measure accuracy on"
        return out

    # ── crafting ────────────────────────────────────────────────────────────────────────────────────
    def craft_scan(kind: str, limit: int, offset: int, profession: str | None):
        """Cooldown crafts (Services.cooldown_crafts) or the whole-catalogue scan (Services.catalog_scan, paged)."""
        mk = need_market()
        keys = ("recipe_id", "name", "profession", "material_cost", "net_revenue", "profit", "roi", "known", "known_by",
                "needs_recipe", "caveats", "missing_text", "est_days_to_sell", "conf", "age", "basis", "flags",
                "data_as_of", "confidence", "thin_market", "suspect_margin", "gear")

        def row(r: dict, out_item: Any) -> dict:
            o = _slim(r, keys)
            if kind == "cooldown":
                o.update(cooldown_h=r.get("cooldown_h"), profit_per_24h=r.get("profit_per_24h"))
            o = eligibility(_add_trust(o, now), r.get("material_cost"))
            if r.get("needs_recipe"):
                o["needs_recipe"] = True
            if (r.get("suspect_margin") or r.get("thin_market") or r.get("caveats") or r.get("profit") is None
                    or r.get("complete") is False):
                speculative(o)
            return with_demand(o, out_item)
        if kind == "cooldown":
            d = svc.cooldown_crafts(mk)
            rows = [r for r in d["rows"] if not profession or r.get("profession") == profession]
            sel = rows[offset:offset + limit]
            out: dict[str, Any] = {"kind": "cooldown", "rows": [row(r, (r.get("output") or {}).get("item_id")) for r in sel],
                                   "total": len(rows), "counts": d.get("counts"), "notes": d.get("notes"),
                                   "basis": d.get("basis"), "cut_rate": d.get("cut_rate")}
            if not d["rows"]:
                out["missing"] = ("no recipe with a cooldown of 1 h or more in the recipe database at this house "
                                  "(the shared recipe database may not be imported)")
            return out
        d = svc.catalog_scan(mk, limit=limit, offset=offset, profession=profession)
        out = {"kind": "catalog", "offset": offset, "basis": d.get("basis"), "filtered": d.get("filtered"),
               "professions": d.get("professions"), "cut_rate": d.get("cut_rate")}
        for part in ("can_craft", "needs_recipe"):
            pg = d.get(part) or {}
            out[part] = {"total": pg.get("total"), "rows": [row(r, r.get("output_item")) for r in pg.get("rows") or []]}
        if not (out["can_craft"]["total"] or out["needs_recipe"]["total"]):
            out["missing"] = "no profitable, fully priced recipe in the catalogue scan right now"
        return out

    def list_crafts(limit: int = 5, kind: str | None = None, offset: int = 0, profession: str | None = None):
        if kind in ("cooldown", "catalog"):
            return craft_scan(kind, limit, offset, profession)
        c = svc.crafting(need_market(), character_id=character_id)
        keys = ("recipe_id", "name", "profession", "material_cost", "net_revenue", "profit", "roi", "data_as_of",
                "confidence", "est_days_to_sell", "basis", "age", "flags", "conf")
        out = {"best": [eligibility(_add_trust(_slim(r, keys), now), r.get("material_cost"))
                        for r in c["best_immediate"][:limit]],
               "unprofitable_count": len(c["unprofitable"]), "incomplete_count": len(c["incomplete"]),
               "incomplete": [_slim(r, ("name", "profession", "missing")) for r in c["incomplete"][:3]],
               "undervalued_materials": c["undervalued_materials"][:limit],
               "recipes_considered": c["recipes_considered"], "item_names": c["item_names"]}
        ch = char()
        if character_id and ch is not None:
            out["for_character"] = ch["name"]
            if not ch.get("professions"):
                out["missing"] = (f"no professions recorded for {ch['name']}: open each profession window in game "
                                  "so the addon records them")
        elif not character_id:
            out["note"] = "no character selected: recipes known by any of your characters"
        return out

    def get_recipe(recipe: str):
        mk = need_market()
        names = svc.recipe_names()
        rid = int(recipe) if recipe.isdigit() else None
        hit = next((r for r in names if r["recipe_id"] == rid or r["name"].lower() == recipe.lower()), None) or \
            next((r for r in names if recipe.lower() in r["name"].lower()), None)
        if hit is None:
            return {"found": False, "query": recipe, "missing": f"no recipe named '{recipe}' in your recipe data"}
        rid = hit["recipe_id"]
        sl = svc.shopping_list(mk, [(rid, 1)], use_held=False)
        nm = sl.get("names", {})
        mats = []
        for b in sl.get("buy", []):
            row = {"item_id": b["item"], "name": nm.get(str(b["item"])), "qty": b["qty"], "source": b.get("source"),
                   "total": b.get("total"), "unit_price": b.get("ah_price") if b.get("source") == "AH" else b.get("vendor_price")}
            if b.get("total") is None:
                row["missing"] = "no price"
            q = b.get("quote") if isinstance(b.get("quote"), dict) else {}
            row.update(trust(now, observed_at=q.get("observed_at"), age_s=b.get("age"), conf=b.get("conf"),
                             basis=b.get("basis") or q.get("basis"), flags=b.get("flags")))
            mats.append(row)
        crow = next((r for r in svc.crafting(mk).get("all", []) if r.get("recipe_id") == rid), None)
        known_by = [c["known_by"] for c in sl.get("crafts", []) if c.get("recipe_id") == rid and c.get("known_by")]
        out = {"recipe_id": rid, "name": hit["name"], "profession": hit.get("profession"), "materials": mats,
               "material_cost": sl.get("total_cost"), "output_value": sl.get("produce_value"),
               "output_net_after_cut": sl.get("produce_net"), "cut_rate": sl.get("cut_rate"),
               "intermediate_crafts": [_slim(c, ("recipe", "profession", "crafts", "known_by"))
                                       for c in sl.get("crafts", []) if c.get("kind") == "intermediate"],
               "complete": sl.get("complete"), "known_by": known_by or None}
        if crow:
            out.update({"expected_profit": crow.get("profit"), "roi": crow.get("roi"),
                        "est_days_to_sell": crow.get("est_days_to_sell"),
                        "profit_basis": "after the AH cut and the expected unsold share (the Crafting page)"})
            out.update(trust(now, observed_at=crow.get("data_as_of"), age_s=crow.get("age"),
                             conf=crow.get("conf", crow.get("confidence")), basis=crow.get("basis"), flags=crow.get("flags")))
        else:
            out["expected_profit"] = sl.get("expected_profit")
            out["profit_basis"] = "after the AH cut, if every craft sells"
            q = sl.get("quote") if isinstance(sl.get("quote"), dict) else {}
            out.update(trust(now, observed_at=q.get("observed_at"), conf=q.get("confidence"), basis="shopping list"))
        if not sl.get("complete"):
            unpriced = [r["name"] or str(r["item_id"]) for r in mats if r.get("total") is None]
            out["missing"] = (f"no price for {', '.join(unpriced)}: the material cost is incomplete"
                              if unpriced else "part of the materials can't be priced")
            out["expected_profit"] = None
        ch = char()
        if character_id and ch is not None:
            knows = rid in set(svc.repo.known_recipe_ids(character_id))
            profs = {p["name"]: p for p in ch.get("professions") or []}
            p = profs.get(hit.get("profession") or "")
            out["you"] = {"character": ch["name"], "knows_recipe": knows,
                          "has_profession": None if not profs else p is not None,
                          "profession_skill": p.get("skill") if p else None}
            if not profs:
                out["you"]["missing"] = f"no professions recorded for {ch['name']}"
            elif not knows:
                out["you"]["note"] = (f"{ch['name']} doesn't know this recipe" +
                                      ("" if p else f" and has no {hit.get('profession')} recorded"))
        return out

    # ── farming, character, money ───────────────────────────────────────────────────────────────────
    def farm_session(session: int):
        mk = need_market()
        try:
            r = svc.farming_realised(mk, session)
        except ValueError as e:
            return {"found": False, "query": session, "missing": str(e)}
        s_ = r["session"]
        g = r["gph"]
        out = {"session": _slim(s_, ("session_id", "zone", "hours", "coin", "units_looted", "units_sold", "ah_sales",
                                     "vendor_sales", "consumables", "unsold_units", "unknown_units", "realized_total")),
               "estimate_gph": g.get("gph_theoretical"), "estimate_label": g.get("theoretical_label"),
               "realised_gph_so_far": g.get("gph_realised_so_far"), "realised_label": g.get("realised_label"),
               "realised_status": g.get("realised_status"), "realised_note": g.get("realised_note"),
               "projected_gph": g.get("gph_realised_projected"), "projected_reason": g.get("projected_reason"),
               "sold_share": g.get("sold_share"), "match_confidence": g.get("confidence_label"),
               "sales": [_slim(a, ("name", "units", "proceeds", "rule")) for a in r.get("sales") or []][:5],
               "items": [_slim(i, ("name", "looted", "sold", "unsold", "proceeds")) for i in r.get("items") or []][:5],
               "note": "realised = what actually came in; estimate = loot at today's prices: never add them up"}
        if g.get("gph_realised_so_far") is None:
            out["missing"] = g.get("realised_note") or "no realised income recorded for this session"
        return out

    def list_farms(limit: int = 5, session: int | None = None):
        if session is not None:
            return farm_session(session)
        f = svc.farming(need_market())
        ch = char()
        lvl = ch.get("level") if ch else None
        rows = []
        for z in f["rankings"]["highest_gph"][:limit]:
            r = _add_trust(dict(z), now)
            levels = [x for x in (z.get("levels") or []) if isinstance(x, int)]
            if lvl is not None and levels and lvl < min(levels):
                r["above_your_level"] = True
                r["recorded_at_level"] = min(levels)
            rows.append(r)
        sess = [{"session_id": x.get("session_id"), "zone": x.get("zone"),
                 "estimate_gph": (x.get("gph") or {}).get("gph_theoretical"),
                 "realised_gph_so_far": (x.get("gph") or {}).get("gph_realised_so_far"),
                 "realised_status": (x.get("gph") or {}).get("realised_status")} for x in f["sessions"][:limit]]
        out = {"top": rows, "note": f["rankings"]["note"], "sessions_recorded": len(f["sessions"]), "sessions": sess,
               "basis": "estimate: recorded sessions, loot valued at today's prices after the AH cut; "
                        "realized_gph = coin + your matched AH sales + vendor sales during the session - consumables (actual)"}
        if ch is not None:
            out["your_level"] = lvl
        if not rows:
            out["missing"] = "no farming sessions recorded: use /gi start and /gi stop in game"
        return out

    def list_gold_guides(topic: str | None = None, limit: int = 6):
        d = svc.guides(m, category=topic or None)
        gs = d["guides"]
        solo = prefs().get("solo")
        if solo:                                     # you play alone (your preference): no group content
            gs = [g for g in gs if g.get("category") != "dungeon"]
        out = {"guides": [{k: g.get(k) for k in ("guide_id", "title", "creator", "category", "level_min", "level_max",
                                                 "status", "claimed_gph", "claim_note", "summary", "url")}
                          for g in gs[:limit]],
               "note": "summaries are Gold Intel's paraphrase; gold/hour figures are the creators' claims, not verified"}
        if solo:
            out["filtered"] = "dungeon guides left out (your preference: solo)"
        return out

    def get_character():
        if not character_id:
            return {"selected": False, "missing": "no character selected",
                    "characters": [{"id": c["character_id"], "name": c["name"], "level": c["level"]}
                                   for c in svc.repo.characters()]}
        c = char()
        if not c:
            return {"selected": False, "missing": "the selected character isn't in your data"}
        out = {k: c.get(k) for k in ("character_id", "name", "level", "faction", "class", "gold", "gold_observed_at",
                                     "professions", "known_recipes", "sessions", "income_30d")}
        missing = [w for w, ok in (("level", c.get("level") is not None), ("gold", c.get("gold") is not None),
                                   ("professions", bool(c.get("professions"))),
                                   ("inventory", bool(c.get("inventory")))) if not ok]
        if missing:
            out["missing"] = missing
        p = prefs()
        if any(p.get(k) for k in ("capital_limit", "solo", "focus")) or p.get("risk"):
            out["your_preferences"] = p
        return out

    def get_inventory(limit: int = 15):
        if not character_id:
            return {"missing": "no character selected: pick one to see its bags and bank"}
        c = char()
        if not c:
            return {"missing": "the selected character isn't in your data"}
        if not c.get("inventory"):
            return {"character": c["name"], "recorded": False,
                    "missing": f"no bags or bank recorded for {c['name']}: log in with the addon and open your bank"}
        mi = svc.my_items(m) if m else {"items": []}
        tag = f"{c['name']} · "
        rows = []
        for it in mi.get("items", []):
            here = {k.split(" · ", 1)[1]: v for k, v in (it.get("where") or {}).items() if k.startswith(tag)}
            if not here:
                continue
            q = it.get("quote") if isinstance(it.get("quote"), dict) else {}
            r = {"item_id": it["item_id"], "name": it.get("name"), "quantity": sum(here.values()), "where": here,
                 "unit_value": it.get("unit_value"), "value_basis": it.get("basis"), "verdict": it.get("verdict"),
                 "net_each": it.get("net_each"), "days_to_sell": it.get("days_to_sell")}
            r.update(trust(now, observed_at=q.get("observed_at"), age_s=q.get("age_s"), conf=q.get("confidence"),
                           basis=q.get("basis"), flags=q.get("flags")))
            rows.append(r)
        rows.sort(key=lambda r: -((r.get("unit_value") or 0) * r["quantity"]))
        snap = max((x["observed_at"] for x in c["inventory"]), default=None)
        out = {"character": c["name"], "recorded": True, "items": rows[:limit], "item_count": len(rows),
               "snapshot": trust(now, observed_at=snap, basis="addon bag/bank snapshot")}
        locs = {x["location"] for x in c["inventory"]}
        if "bank" not in locs:
            out["missing"] = "bank never recorded (open your bank once with the addon)"
        return out

    def ledger_summary(days: int = 7):
        lg = svc.ledger(days, character_id)
        return {"range": lg["range"], "balances": lg["balances"], "farming_gph_observed_raw": lg["farming_gph_observed_raw"]}

    def capital_plan(bankroll: int, reserve: int = 0):
        plan = svc.capital_plan(need_market(), prof["strategy"],
                                CapitalRules(bankroll=int(bankroll), reserve=int(reserve), risk_tolerance=prof["risk"]))
        allocs = plan.get("allocations", [])
        names = svc.names([a["item_key"] for a in allocs]) if allocs else {}
        plan = {**plan, "allocations": [_add_trust({**a, "name": names.get(a["item_key"])}, now) for a in allocs]}
        ch = char()
        if ch is not None and ch.get("gold") is not None and bankroll > ch["gold"]:
            plan = {**plan, "over_your_gold": True, "your_gold": ch["gold"]}
        return plan

    # ── comparison (A8) ─────────────────────────────────────────────────────────────────────────────
    def compare_strategies(kinds: list | None = None, per_kind: int = 2):
        want = [k for k in COMPARE_KINDS if not kinds or k in kinds]
        p = prefs()
        ch = char()
        rows: list[dict] = []
        missing: dict[str, str] = {}

        def row(kind, name, profit, capital, gph, risk, conf, req, src):
            r = {"strategy": kind, "name": name, "profit": profit, "gold_per_hour": gph, "capital": capital,
                 "requirements": req, "risk": risk or ("low" if (conf or 0) >= 0.7 else "medium" if (conf or 0) >= 0.4 else "high"),
                 **{k: src.get(k) for k in ("observed_at", "data_age", "basis", "confidence", "stale", "evidence",
                                            "over_your_gold", "over_capital_limit", "above_your_level",
                                            "recorded_at_level") if src.get(k) is not None}}
            rows.append(r)

        def take(kind, fn):
            try:
                got = fn()
            except Exception as e:  # noqa: BLE001 - one strategy's failure is data, the rest still compare
                missing[kind] = str(e)
                return
            if isinstance(got, str):
                missing[kind] = got
        if "flip" in want:
            def flips():
                d = list_flips(limit=per_kind)
                for o in d["opportunities"]:
                    row("flip", o.get("name") or o["item_key"], o.get("expected_net_profit"), o.get("acquisition_cost"),
                        None, o.get("risk"), o.get("confidence"), ["AH at this house"], o)
                return None if d["opportunities"] else "no flip passes the filters"
            take("flip", flips)
        if "cross" in want:
            def cross():
                d = list_cross_ah_flips(limit=per_kind)
                for o in d["opportunities"]:
                    row("cross", o.get("name") or o["item_key"], o.get("profit"), o.get("cost"), None, o.get("risk"),
                        o.get("confidence"), [f"travel between houses ({o.get('direction')})"], o)
                return None if d["opportunities"] else "no Neutral/faction flip passes"
            take("cross", cross)
        if "craft" in want:
            def crafts():
                d = list_crafts(limit=per_kind)
                for o in d["best"]:
                    row("craft", o["name"], o.get("profit"), o.get("material_cost"), None, None, o.get("confidence"),
                        [f"{o.get('profession')} (recipe known)"], o)
                return None if d["best"] else d.get("missing") or "no profitable, fully priced recipe"
            take("craft", crafts)
        if "farm" in want:
            def farms():
                d = list_farms(limit=per_kind)
                for o in d["top"]:
                    req = [f"recorded at level {min(o['levels'])}+"] if o.get("levels") else []
                    row("farm", o["zone"], None, 0, o.get("median_net_gph"), "low", o.get("conf"), req, o)
                return None if d["top"] else d.get("missing")
            take("farm", farms)
        if "vendor" in want:
            def vendor():
                d = list_vendor_flips(limit=per_kind)
                for o in d["vendor_to_ah"]:
                    row("vendor", o.get("name"), (o.get("profit_per_unit") or 0) * (o.get("suggest_units") or 1),
                        (o.get("vendor_price") or 0) * (o.get("suggest_units") or 1), None, None, o.get("conf"),
                        ["a vendor that sells it"], o)
                for o in d["ah_to_vendor"]:
                    row("vendor", o.get("name"), o.get("profit"), o.get("cost"), None, None, o.get("conf"),
                        ["a vendor to sell to"], o)
                return None if d["vendor_to_ah"] or d["ah_to_vendor"] else d.get("missing")
            take("vendor", vendor)
        focus = p.get("focus")
        fk = {"flips": "flip", "cross_ah": "cross", "crafting": "craft", "farming": "farm", "vendor": "vendor"}.get(focus or "")
        low = p.get("risk") == "low" or prof["risk"] == "low"
        rows.sort(key=lambda r: (0 if fk and r["strategy"] == fk else 1,
                                 _RISK_RANK.get(r["risk"], 1) if low else 0,
                                 bool(r.get("over_your_gold") or r.get("over_capital_limit") or r.get("above_your_level")),
                                 COMPARE_KINDS.index(r["strategy"]), -(r["profit"] or r["gold_per_hour"] or 0)))
        out: dict[str, Any] = {"rows": rows, "missing": missing or None,
               "columns": "profit = expected net profit of the batch (copper); gold_per_hour only where recorded "
                          "(farming); capital = gold tied up; all estimates",
               "ranking": ("your focus first; " if fk else "") + ("lowest risk first; " if low else "") +
                          "rows you can't afford or reach last"}
        if ch is not None:
            out["you"] = {"name": ch["name"], "level": ch.get("level"), "gold": ch.get("gold")}
        return out


    # ── signals, depth, timing, events, stock, lists you keep, knowledge ─────────────────────────────
    def get_market_signals(kind: str | None = None, limit: int = 5):
        mk = need_market()
        out: dict[str, Any] = {"basis": "estimates from this house's snapshots; a signal is not a sale"}
        if kind in (None, "shortage"):
            d = svc.signals_shortage(mk)
            rows = [_add_trust(_slim(x, ("item_key", "name", "listed_now", "typical_listed", "price_now", "price_typical",
                                         "price_change", "sold_per_day", "demand_trust", "demand_method", "demand_external", "days_of_cover", "out_of_stock",
                                         "conf", "age", "basis", "flags")), now) for x in d["items"][:limit]]
            for r in rows:                           # low supply alone is no shortage: it needs proven sales
                if r.get("demand_trust") in ("rough", "poor", None):
                    speculative(r)
                with_demand(r, r.get("item_key"))
            out["shortage"] = rows
            if not rows:
                out["shortage_missing"] = "no item is short right now by the shortage watch (low supply AND proven sales)"
        if kind in (None, "dips"):
            d = svc.signals_dips(mk)
            out["dips"] = [_add_trust({**_slim(x, ("item_key", "name", "price_now", "below_average",
                                                   "rebound_margin_after_cut", "sold_per_day", "demand_trust", "demand_method", "demand_external", "days",
                                                   "conf", "age", "basis", "flags")), "usual_price": x.get("average")},
                                      now) for x in d["items"][:limit]]
            for r in out["dips"]:
                with_demand(r, r.get("item_key"))
            out["dips_left_out_declining"] = d.get("excluded_declining")
            if d.get("excluded_breaks"):
                out["dips_left_out_breaks"] = d["excluded_breaks"]
            if d.get("rough"):
                out["dips_note"] = "short history: the dips are rough"
            if not out["dips"]:
                out["dips_missing"] = "no item is dipping below its average right now"
        if kind in (None, "flow"):
            d = svc.signals_flow(mk)
            rows = []
            for x in d["items"][:limit]:
                r = _slim(x, ("item_key", "name", "inflow_per_day", "sold_est_per_day", "net_per_day", "listed_now",
                              "market_value", "pairs", "conf", "age", "basis"))
                r["flow_flags"] = x.get("flow_flags")
                r["flags"] = x.get("trust_flags")
                rows.append(_add_trust(r, now))
            out["flow"] = rows
            out["flow_counts"] = d.get("counts")
            if not rows:
                out["flow_missing"] = "no supply flow measured (it needs consecutive snapshots of this house)"
        if kind == "demand_jumps":
            d = svc.signals_demand_jumps(mk)
            rows = []
            for x in d["items"][:limit]:
                r = _add_trust(_slim(x, ("item_key", "name", "sold_per_day_recent", "sold_per_day_before", "ratio",
                                         "price_recent", "price_before", "price_change", "price_state", "units_listed",
                                         "demand_trust", "demand_method", "demand_external", "conf", "age", "basis", "flags")), now)
                rows.append(with_demand(speculative(r), x["item_key"]))     # a sales signal is not a price forecast
            out["demand_jumps"] = rows
            out["demand_jumps_caveat"] = d.get("caveat")
            out["demand_jumps_basis"] = d.get("basis")
            if not rows:
                out["demand_jumps_missing"] = "no item's estimated sales rate jumped (" + str(d.get("basis"))[:120] + ")"
        if kind == "gaps":
            d = svc.signals_gaps(mk)
            rows = []
            for x in (d["items"] + d["unconfirmed"])[:limit]:
                r = _add_trust(_slim(x, ("item_key", "name", "units", "avg_cost", "cost", "next_price", "jump",
                                         "profit_if_resold_at_next", "median", "status", "days_of_sales",
                                         "demand_trust", "demand_method", "demand_external", "conf", "age", "basis", "flags", "observed_at")), now)
                rows.append(with_demand(speculative(r), x["item_key"]))     # always speculative (market/gaps.py)
            out["gaps"] = rows
            out["gaps_label"] = d.get("label")
            if not rows:
                out["gaps_missing"] = "no price-gap layer right now (" + ", ".join(
                    f"{k} {v}" for k, v in (d.get("skipped") or {}).items()) + ")"
        if kind == "breaks":
            d = svc.signals_dips(mk)
            rows = [_add_trust(_slim(x, ("item_key", "name", "price_now", "prior_median", "fall", "units_now",
                                         "usual_units", "supply_vs_usual", "why", "conf", "age", "basis", "flags",
                                         "observed_at")), now) for x in (d.get("breaks") or [])[:limit]]
            out["breaks"] = [speculative(r) for r in rows]
            out["breaks_basis"] = d.get("breaks_basis")
            if not rows:
                out["breaks_missing"] = "no structural break (price halved with 3x the usual supply) right now"
        return out

    def get_listing_depth(item: str):
        mk = need_market()
        key, _ = resolve_item(item)
        if key is None:
            return {"found": False, "query": item, "missing": f"no item named '{item}' with listings at this house"}
        d = svc.item_detail(mk, key, days=30)
        a = d["analysis"]
        depth = d.get("depth") or {}
        out = {"item_key": key, "name": a["name"], "units_listed": depth.get("available"),
               "cost_to_buy": {n: v for n, v in depth.items() if n != "available"},
               "cheapest_listings": d.get("listings", [])[:8], "held_units": d.get("held_units"),
               "note": "cost_to_buy N = total, average and dearest unit price for the cheapest N units of the latest "
                       "scan; null = fewer than N listed"}
        conf = a["confidence"].get("score") if isinstance(a["confidence"], dict) else a["confidence"]
        out.update(trust(now, observed_at=a["observed_at"], conf=conf, basis="latest scan's listings", flags=a["flags"]))
        if not d.get("listings"):
            out["missing"] = "no listings of it in a scan of this house"
        elif out.get("stale"):
            out["missing"] = "the listings are from an old scan: not what is listed now"
        return out

    def get_timing(item: str):
        from ..market.hours import item_profile
        mk = need_market()
        key, name = resolve_item(item)
        if key is None:
            return {"found": False, "query": item, "missing": f"no item named '{item}' with price history here"}
        p = item_profile(svc.repo, mk, key, now)
        w = svc.weekday_profile(mk, key)
        hours: dict[str, Any] = {"available": bool(p.get("available")), "tz": p.get("tz"), "days": p.get("days"),
                                 "snapshots": p.get("snapshots"), "basis": p.get("basis")}
        if p.get("available"):
            hours["best"] = {k: v for k, v in (p.get("best") or {}).items() if v}
            hours["pattern_confidence"] = {k: (p.get(k) or {}).get("confidence") for k in ("price", "supply", "sales")}
        else:
            hours["missing"] = p.get("note") or "not enough hourly snapshots"
        days: dict[str, Any] = {"available": bool(w.get("available"))}
        if w.get("available"):
            lab = w["labels"]
            days.update(cheapest_day=lab[w["cheapest_day"]], dearest_day=lab[w["dearest_day"]],
                        relative_by_day=dict(zip(lab, w["relative"])), days_of_history=w.get("days"),
                        basis="average daily price per weekday relative to the item's average (0.05 = 5% dearer)")
        else:
            days["missing"] = w.get("note")
        out = {"item_key": key, "name": name or svc.names([key]).get(key), "hours": hours, "weekdays": days,
               "note": "a pattern from past prices: an estimate of when, never a price forecast"}
        seen = svc.repo.latest_snapshot_time(mk, key, now) if hasattr(svc.repo, "latest_snapshot_time") else None
        out.update(speculative(trust(now, observed_at=seen, basis="hourly snapshots and daily prices")))
        if not hours["available"] and not days["available"]:
            out["missing"] = "no reliable hour-of-day or weekday pattern for it yet: no best time can be given"
        return out

    def list_events(limit: int = 5):
        rows = []
        notes = {e["event_id"]: e for e in svc.content_events()}
        for e in svc.upcoming_events(limit):
            src = notes.get(e["event_id"]) or {}
            r = {**e, "event_note": src.get("note"), "event_source": src.get("source"),
                 "categories": src.get("categories")}
            r.pop("day", None)
            r.update(trust(now, observed_at=src.get("created_at"), basis="event calendar"))
            r.pop("evidence", None)                   # one label for the list (below), not one per event
            rows.append(r)
        out: dict[str, Any] = {"events": rows, "evidence": SPECULATIVE,
                               "note": "dates are calendar entries; what an event does to prices is an estimate"}
        facts: dict = {}
        try:                                         # the briefing's line: the nearest raid event with a playbook
            svc._briefing_event(now, facts, [], [], {})
        except Exception:  # noqa: BLE001 - the calendar stands without the playbook line
            facts = {}
        up = facts.get("upcoming_event")
        if up:
            out["playbook"] = {"event": up.get("name"), "days_until": up.get("days_until"), "watch": up.get("watch"),
                               "basis": "past raid releases (playbook): an estimate, not a guarantee",
                               "evidence": SPECULATIVE}
        if not rows:
            out["missing"] = "no upcoming event in the calendar"
        return out

    def get_stock_health(limit: int = 8):
        from ..inventory_health import inventory_health
        h = inventory_health(svc, m)
        keys = ("item_id", "name", "qty", "on_ah", "unit_value", "value", "value_basis", "days_of_cover_you",
                "overstocked", "no_demand_seen")

        def row(e: dict) -> dict:
            r = _slim(e, keys)
            r.update(trust(now, observed_at=e.get("held_recorded_at"), basis=e.get("value_basis")))
            # what you hold is your own record: supported when the snapshot is fresh and the item has a price
            r["evidence"] = SUPPORTED if not r.get("stale") and e.get("unit_value") is not None \
                and e.get("held_recorded_at") else SPECULATIVE
            if e.get("unit_value") is None:
                r["missing"] = "no price"
            return r
        over = [row(e) for e in h["items"] if e.get("overstocked")][:limit]
        dead = [row(e) for e in h["items"] if e.get("no_demand_seen") and not e.get("overstocked")][:limit]
        aged = [_slim(a, ("source", "item_id", "name", "qty", "cost", "days_held", "expected_profit", "on_ah"))
                for a in h["aged"] if a.get("aged")][:limit]
        sm = h["summary"]
        out = {"summary": {**_slim(sm, ("items", "value", "unvalued_items", "overstocked_items", "overstocked_value",
                                        "aged_positions", "aged_cost", "open_cost")),
                           **trust(now, observed_at=sm.get("held_recorded_at"), basis="addon bag/bank/auction snapshot")},
               "overstocked": over, "no_demand_seen": dead, "aged": aged,
               "returns": [_slim(x, ("strategy", "trades", "units", "cost", "proceeds", "profit", "roi", "avg_days_held"))
                           for x in h["strategies"] if x.get("trades")],
               "rules": f"overstocked = over {h['overstock_days']} days of sales at your share; aged = an unsold flip or "
                        f"craft held over {h['aged_days']} days"}
        if not sm.get("items"):
            out["missing"] = "no bags, bank or auctions recorded for characters at this house"
        elif sm.get("unvalued_items"):
            out["missing"] = f"{sm['unvalued_items']} held item(s) have no price"
        return out

    def list_disenchants(limit: int = 5):
        d = svc.disenchant_finder(need_market())
        keys = ("item_key", "name", "item_level", "kind", "skill", "units", "cost", "buy_below", "de_value", "de_net",
                "profit", "roi", "vendor_better", "rates", "rates_source", "conf", "age", "basis", "flags")
        rows = []
        for o in d["rows"][:limit]:
            r = eligibility(_add_trust(_slim(o, keys), now), o.get("cost"))
            if o.get("rates_source") != "yours":      # yields on Forever are unconfirmed unless they are your own
                speculative(r)
            rows.append(r)
        out = {"rows": rows, "table": d.get("table"), "has_enchanter": d.get("has_enchanter"),
               "cut_rate": d.get("cut_rate"), "deposit_note": d.get("deposit_note"),
               "basis": "average outcome of one disenchant, materials at their market value after the cut; an estimate"}
        out.update(trust(now, observed_at=d.get("scan_at"), basis="your latest full scan"))
        out.pop("evidence", None)
        if not rows:
            out["missing"] = d.get("note") or "nothing listed is worth buying to disenchant right now"
        return out

    def list_shuffles(limit: int = 5):
        d = svc.shuffles(need_market(), character_id=character_id)
        nm = d.get("names") or {}
        rows = []
        for f in d["shuffles"][:limit]:
            r = {"start_item": f["start_item"], "name": nm.get(str(f["start_item"])), "steps": f.get("steps"),
                 "professions": f.get("professions"), "needs_enchanting": f.get("needs_enchanting"),
                 "spend_per_run": round(f["spend_per_run"]), "profit_per_run": round(f["profit_per_run"]),
                 "roi": f.get("roi"), "sells": [{"name": nm.get(str(x["item"])), "how": x.get("how")} for x in f["sells"]],
                 "conf": f.get("conf"), "age": f.get("age"), "basis": f.get("basis"), "flags": f.get("flags")}
            r = eligibility(_add_trust(r, now), f.get("spend_per_run"))
            if f.get("uses_disenchant_data"):
                speculative(r)
            rows.append(r)
        out = {"shuffles": rows, "recipes_known": d.get("recipes_known"), "cut_rate": d.get("cut_rate"),
               "basis": "buy, convert with recipes you know, sell: profit per run after the cut; an estimate"}
        if not rows:
            out["missing"] = ("no recipes recorded for your characters at this house" if not d.get("recipes_known")
                              else "no profitable conversion with the recipes you know right now")
        return out

    def get_watchlist():
        rows = []
        for w in svc.watchlist_rows():
            pv = svc.h.live_price(w["market_id"], w["item_key"], now)
            r = {"item_key": w["item_key"], "name": svc.names([w["item_key"]]).get(w["item_key"]),
                 "market_id": w["market_id"], "value": pv.value, "live": pv.is_live}
            r.update(trust(now, observed_at=pv.observed_at, basis="live scan" if pv.is_live else "last price seen"))
            r.pop("evidence", None)                   # a list you keep, not a recommendation
            if pv.value is None:
                r["missing"] = "no price at that house"
            rows.append(r)
        out: dict[str, Any] = {"watchlist": rows}
        if not rows:
            out["missing"] = "your watchlist is empty"
        return out

    def get_alerts(limit: int = 8):
        pa = [{**_slim(a, ("item_key", "name", "market_id", "direction", "active", "last_value")),
               "threshold_price": a.get("threshold"),
               **trust(now, observed_at=a.get("last_triggered_at"), basis="your price alert")}
              for a in svc.price_alerts()[:limit]]
        d = svc.deal_alerts(limit)
        deals = [{"kind": x.get("kind"), "alert": x.get("title"), "alert_detail": x.get("detail"),
                  "seen": x.get("seen_at") is not None,
                  **trust(now, observed_at=x.get("created_at"), basis="deal alert when it fired")} for x in d["deals"]]
        for r in pa + deals:
            r.pop("evidence", None)                   # lists you keep, not recommendations
        out: dict[str, Any] = {"price_alerts": pa, "deals": deals, "deals_unseen": d.get("unseen"),
                               "note": "a deal alert describes the market when it fired, not now"}
        if not pa and not deals:
            out["missing"] = "no price alerts set and no deal alerts recorded"
        return out

    def get_vendor_price(item: str):
        from ..market import vendor_check
        iid: int | None = None
        key = None
        if m:
            key, _ = resolve_item(item)
        if key is not None:
            iid = int(str(key).split(":")[0])
        else:
            hits = svc.item_names(item, m, limit=5)
            exact = [h for h in hits if (h.get("name") or "").lower() == item.lower()]
            iid = (exact or hits)[0]["item_id"] if (exact or hits) else None
        if iid is None:
            return {"found": False, "query": item, "missing": f"no item named '{item}' in your data"}
        it = svc.repo.items([iid]).get(iid) or {}
        vs = it.get("vendor_sell")
        out: dict[str, Any] = {"item_id": iid, "name": it.get("name")}
        if not vs:
            out.update(vendor_sell=None, verification="unknown", evidence=SPECULATIVE,
                       missing="no vendor sell price recorded for it")
            return out
        row = {"item_id": iid, "vendor_sell": vs, "units": 0}
        if m:
            v = svc.vendor_flips_both(m)             # the Vendor Flips page's own check, when it lists the item
            row = next((dict(r) for r in list(v.get("ah_to_vendor") or []) + list(v.get("ah_to_vendor_doubtful") or [])
                        if r.get("item_id") == iid and "vendor_basis" in r), row)
        if "vendor_basis" not in row:
            vendor_check.check(svc.repo, m or "", [row], now)
        ok = row.get("vendor_basis") == "client" and not row.get("vendor_doubt")
        out.update(vendor_sell=vs, verification="verified" if ok else "unverified", vendor_basis=row.get("vendor_basis"),
                   doubt=row.get("vendor_doubt"))
        out.update(trust(now, observed_at=row.get("vendor_checked_at"),
                         basis="your WoW client" if row.get("vendor_basis") == "client" else "game files (catalogue)"))
        if ok:
            out["evidence"] = "verified on Forever"
            out["note"] = "confirmed by your game client; a hotfix can still change it"
        else:
            out["evidence"] = SPECULATIVE
            out["note"] = ("UNVERIFIED vendor price: it cannot support a recommendation (no AH-to-vendor trade) until "
                           "your game client confirms it")
        return out

    # ── Umbral Market and Forever AH (stored by the hourly downloads; nothing is requested here unless named) ──
    def _credits(umb: bool, fah: bool) -> list[dict]:
        from ..sources.external_read import CREDITS
        return ([dict(CREDITS["umbral"])] if umb else []) + ([dict(CREDITS["foreverah"])] if fah else [])

    def get_item_across_houses(item: str, days: int = 30):
        """Umbral Market's (and Forever AH's, when on) latest numbers for one item at every house you follow, a
        cross-check of the two, and the stored daily market value at this house."""
        from ..sources import forever_ah as fa
        from ..sources import umbral_market as um
        key, _ = resolve_item(item)
        if key is None or not key.isdigit():
            return {"found": False, "query": item, "missing": f"no item named '{item}'"}
        iid = int(key)
        uv = um.item_view(svc.repo, iid, now, days)
        fv = fa.item_view(svc.repo, iid, m or "", now) if fa.is_on(svc.repo) else None
        fah = {r["market_id"]: r for r in (fv["houses"] if fv else [])}
        houses = []
        for h in uv["houses"]:
            f = fah.get(h["market_id"])
            houses.append({"market_id": h["market_id"], "lowest": h["minp"], "market_value": h["mkt"], "median": h["med"],
                           "units": h["qty"], "auctions": h["n"], "change_24h_pct": h["chg24"], "change_7d_pct": h["chg7"],
                           "change_30d_pct": h["chg30"], "sold_per_day_est": h["sold_per_day"],
                           "scanned_at": h["scanned_at"], "stale": h["stale"],
                           "forever_ah": None if f is None else {"lowest": f["min_unit"], "p10": f["p10_unit"],
                                                                  "median": f["median_unit"], "units": f["quantity"],
                                                                  "snapshot_at": f["snapshot_at"],
                                                                  "vs_umbral": f.get("vs_umbral")}})
        for mid, f in fah.items():
            if not any(x["market_id"] == mid for x in houses):
                houses.append({"market_id": mid, "forever_ah": {"lowest": f["min_unit"], "p10": f["p10_unit"],
                               "median": f["median_unit"], "units": f["quantity"], "snapshot_at": f["snapshot_at"]}})
        here: list = next((x["points"] for x in uv["history"] if x["market_id"] == m), [])
        out = {"item_id": iid, "name": svc.names([key]).get(key), "houses": houses,
               "history_here": [{"day": p[0], "lowest": p[1], "market_value": p[2], "units": p[3]} for p in here[-days:]],
               "natures": {"observed": "lowest, units, auctions", "calculated": "market_value, median, changes",
                           "estimate": "sold_per_day_est (TradeSkillMaster via Umbral Market)"},
               "credits": _credits(bool(uv["houses"] or uv["history"]), bool(fah)),
               "basis": uv["basis"]}
        if not houses and not here:
            out["missing"] = ("no Umbral Market or Forever AH row for it at your houses: the source is off, or the item "
                              "isn't listed")
        return out

    def get_deals_and_movers(kind: str = "deals_market", limit: int = 10):
        """Forever AH's deals at this house (under market value / under vendor price) with Gold Intel's own net after
        the cut, or the biggest 24 h movers. From the stored hourly download."""
        from ..fees import cut_rate
        from ..sources import forever_ah as fa
        mk = need_market()
        if not fa.is_on(svc.repo):
            return {"found": False, "missing": "Forever AH is off (Settings → Sync & sharing)"}
        if kind == "movers":
            mv = fa.movers(svc.repo, mk, now, limit=limit)
            keep: tuple[str, ...] = ("item_id", "name", "median_unit", "prev_median_unit", "median_chg", "quantity",
                                     "sold_per_day")
            out = {"risers": [_slim(r, keep) for r in mv["risers"]], "fallers": [_slim(r, keep) for r in mv["fallers"]],
                   "snapshot_at": mv["snapshot_at"], "stale": mv["stale"], "basis": mv["basis"]}
        else:
            d = fa.deals(svc.repo, mk, "vendor" if kind == "deals_vendor" else "market", now,
                         cut_rate(svc.house_type(mk)), limit=limit)
            keep = ("item_id", "name", "quantity", "unit_buyout", "market_value", "vendor_sell", "net_unit", "net_total",
                    "sold_per_day", "days_to_sell", "time_left")
            out = {"deals": [_slim(r, keep) for r in d["rows"]], "snapshot_at": d["snapshot_at"], "stale": d["stale"],
                   "cut": d["cut"], "basis": d["basis"]}
        out["credits"] = _credits(False, True)
        if out.get("stale"):
            out["missing"] = "Forever AH's snapshot is over 3 hours old: check the auction house before acting"
        return out

    def price_shopping_list(items: list):
        """What buying each item in the quantity asked costs from the cheapest listings of the latest scan at this
        house: total, average and dearest unit, and any shortfall (fewer listed than asked: that part has no price)."""
        mk = need_market()
        lines, total, short = [], 0, False
        for want in items[:25]:
            name, qty = str(want.get("item") or "")[:100], int(want.get("qty") or 0)
            if qty <= 0:
                lines.append({"query": name, "missing": "quantity must be at least 1"})
                continue
            key, _ = resolve_item(name)
            if key is None:
                lines.append({"query": name, "missing": f"no item named '{name}'"})
                short = True
                continue
            d = svc.item_detail(mk, key, days=1)
            left, cost, dearest = qty, 0, None
            for lv in d.get("listings") or []:
                take = min(left, int(lv["quantity"] or 0))
                if take <= 0:
                    continue
                cost += take * int(lv["unit"])
                dearest = int(lv["unit"])
                left -= take
                if left == 0:
                    break
            got = qty - left
            row = {"item_key": key, "name": d["analysis"]["name"], "qty": qty, "priced_units": got,
                   "cost": cost if got else None, "avg_unit": round(cost / got) if got else None, "dearest_unit": dearest}
            if left:
                row["missing"] = f"only {got} of {qty} listed in the latest scan: the other {left} have no price"
                short = True
            row.update(trust(now, observed_at=d["analysis"]["observed_at"], basis="latest scan's listings"))
            total += cost
            lines.append(row)
        return {"lines": lines, "total_priced": total, "complete": not short,
                "note": "total_priced covers only the units with a listing; an incomplete list is not the full cost"}

    def get_strategy_knowledge(id: str | None = None, category: str | None = None, status: str | None = None):  # noqa: A002
        from .. import strategy_kb as kb
        try:
            doc = kb.load()
        except kb.StrategyKBError as e:
            return {"available": False, "missing": f"strategy knowledge base unavailable ({e}); no strategy can be "
                                                   "called verified without it"}
        if id and kb.get(doc, id) is None:
            return {"found": False, "query": id, "missing": f"no strategy '{id}' in the knowledge base",
                    "known_ids": ", ".join(s["id"] for s in doc["strategies"])}
        hits = kb.find(doc, id=id, category=category, status=status)
        base = {"updated": doc["updated"], "labels": "evidence = the label to use; never upgrade it"}
        if not id:                                   # an index (all, or by category / status); details by id
            out = {**base, "strategies": {s["id"]: f"{s['status']}: {kb.evidence_class(s)}" for s in hits},
                   "count": len(hits), "note": "ask with an id for the mechanics, risks and sources"}
            if not hits:
                out["missing"] = "no strategy matches that filter"
            return out
        rows = []
        for s in hits:
            rows.append({"id": s["id"], "strategy": s["name"], "category": s["category"], "status": s["status"],
                         "evidence": kb.evidence_class(s), "explanation": s["explanation"],
                         "mechanics": [f"{x['name']} [{x['status']}]: {x['evidence']}" for x in s["mechanics"]],
                         "risks": s["risks"], "data_required": s["data_required"], "capital": s["capital"],
                         "professions": s["professions"], "last_verified": s["last_verified"],
                         "verified_by": s["verified_by"], "tool": kb.DETECTOR_TOOL.get(s["detector"] or ""),
                         "sources": [kb.source_text(x) for x in s["sources"]]})
        out = {**base, "strategies": rows, "count": len(rows)}
        if not rows:
            out["missing"] = "no strategy matches that filter"
        return out

    def get_data_health(kind: str = "pipeline"):
        """Read-only reports: the shared-data pipeline (sources/pipeline_health) or the Blizzard house mapping
        (sources/house_match.houses). The advisor never confirms or undoes a mapping."""
        if kind == "houses":
            from ..sources import house_match
            hs = house_match.houses(svc.repo, now)
            rows = [_slim(h, ("house", "status", "market", "candidate", "runner_up", "faction", "disputed", "text"))
                    for h in hs[:20]]
            out: dict[str, Any] = {"houses": rows, "read_only": True,
                                   "note": "read only: the advisor cannot confirm or undo a mapping; that is your decision "
                                           "(Settings, Blizzard houses)"}
            if not rows:
                out["missing"] = "no Blizzard house is recorded yet (the shared data repo lists none, or it was never synced)"
            return out
        from ..sources import pipeline_health
        h = pipeline_health.health(svc.repo, now)
        out = {"status": h.get("status"), "reasons": (h.get("reasons") or [])[:6], "unknown": h.get("unknown") or None,
               "sync": _slim(h.get("sync") or {}, ("state", "at", "error")),
               "freshness": _slim(h.get("freshness") or {}, ("state", "newest_snapshot_at")),
               "import": (h.get("import") or {}).get("state"),
               "parity": (h.get("parity") or {}).get("demand_classifier"),
               "note": "unknown is never healthy: a check without an answer is reported as unknown"}
        if h.get("status") in ("unknown", "off"):
            out["missing"] = "; ".join((h.get("reasons") or [])[:3]) or "the pipeline's state is unknown"
        return out

    def build_gold_plan(target: int, days: int | None = None, capital: int | None = None,
                        no_professions: bool = False, max_minutes_per_day: int | None = None, risk: str | None = None):
        from ..planning import build_gold_plan as plan
        mk = need_market()
        basis = None
        if capital is None:
            c = char()
            if c is not None and c.get("gold") is not None:
                capital, basis = int(c["gold"]), f"{c['name']}'s gold"
        p = plan(svc, mk, int(target), days, {"capital": capital, "no_professions": no_professions,
                                             "max_minutes_per_day": max_minutes_per_day, "risk": risk or "balanced"})
        if basis and p.get("capital_basis") == "the gold you entered":
            p["capital_basis"] = basis
        p.pop("constraints", None)
        p["constraints"] = {k: v for k, v in (("no_professions", no_professions), ("max_minutes_per_day", max_minutes_per_day),
                                              ("risk", risk)) if v}
        for st in p.get("stages") or []:
            for x in st.get("positions") or []:
                x.update(trust(now, observed_at=x.pop("observed_at", None), conf=x.get("conf"), basis="best actions row"))
                x.pop("evidence", None)
        return p

    tools = (
        Tool("get_item_market", "Current price, 30-day median/average, trend, volatility, listings and signal for one "
             "item (name or item key), with confidence and data age.", {"item": ITEM}, get_item_market, ["item"]),
        Tool("get_item_history", "Daily prices of one item (min, median, market value, units listed), newest last.",
             {"item": ITEM, "days": {"type": "integer", "minimum": 1, "maximum": 60}}, get_item_history, ["item"]),
        Tool("list_flips", "Same-house flips after the AH cut for a strategy.",
             {"strategy": {"type": "string", "enum": ["conservative", "balanced", "aggressive",
                                                      "commodity", "rare", "long_term"]},
              "limit": LIMIT}, list_flips),
        Tool("list_cross_ah_flips", "Buy at the Neutral house, sell at the faction house (or the reverse), after each "
             "house's cut; with each scan's age.", {"limit": LIMIT}, list_cross_ah_flips),
        Tool("list_vendor_flips", "Vendor -> AH and AH -> vendor flips.", {"limit": LIMIT}, list_vendor_flips),
        Tool("list_swing_trades", "Buy now, sell in a few days (forecast-checked).", {"limit": LIMIT}, list_swing_trades),
        Tool("get_opportunities", "Opportunities by gold/day (p10 = worse case). risk/objective/capital: best "
             "actions by score, gates, stops; id: explain one.",
             {"kind": {"type": "string", "enum": ["flip", "cross", "craft", "disenchant", "vendor_ah", "ah_vendor",
                                                  "swing", "shuffle"]}, "limit": LIMIT,
              "risk": {"type": "string", "enum": ["bold", "balanced", "cautious"]},
              "objective": {"type": "string", "enum": ["gold_per_day", "capital", "time"]},
              "capital": {"type": "integer", "minimum": 0}, "id": ITEM}, get_opportunities),
        Tool("compare_strategies", "One table across flips, Neutral/faction, crafts, farming, vendor flips: profit, "
             "gold/hour, capital, requirements, risk, confidence, age.",
             {"kinds": {"type": "array", "items": {"type": "string", "enum": list(COMPARE_KINDS)}},
              "per_kind": {"type": "integer", "minimum": 1, "maximum": 5}}, compare_strategies),
        Tool("list_crafts", "Crafts: best the character knows; cooldown (profit/24h); catalog (whole recipe "
             "database, paged by offset).",
             {"limit": LIMIT, "kind": {"type": "string", "enum": ["best", "cooldown", "catalog"]},
              "offset": {"type": "integer", "minimum": 0}, "profession": ITEM}, list_crafts),
        Tool("get_recipe", "One recipe: materials with prices, cost, output value after the cut, profit, and whether "
             "the selected character knows it.", {"recipe": ITEM}, get_recipe, ["recipe"]),
        Tool("list_farms", "Farming zones by gold/hour from your sessions (ESTIMATE; realized_gph = what came "
             "in); session: one session's realised income.",
             {"limit": LIMIT, "session": {"type": "integer", "minimum": 1, "maximum": 10**9}}, list_farms),
        Tool("list_gold_guides", "Gold-making guides by WoW: Forever creators; claims unverified; status "
             "'exploit_banned' means avoid.",
             {"topic": {"type": "string", "enum": ["farming", "dungeon", "gathering", "fishing", "crafting", "flipping",
                                                   "auction_house", "vendor_flip", "strategy", "warning"]},
              "limit": LIMIT}, list_gold_guides),
        Tool("get_character", "Selected character: level, faction, gold, professions; what was never recorded.", {},
             get_character),
        Tool("get_inventory", "Bags and bank of the selected character, valued at today's prices.", {"limit": LIMIT},
             get_inventory),
        Tool("get_shared_sales", "Other players' pooled AH sales at this house (a floor of the market's sales).",
             {"item": ITEM, "limit": LIMIT}, get_shared_sales),
        Tool("get_track_record", "How past predictions turned out per strategy (predicted vs realised).", {},
             get_track_record),
        Tool("ledger_summary", "Observed income, expenses and balances over N days.",
             {"days": {"type": "integer", "minimum": 1, "maximum": 365}}, ledger_summary),
        Tool("capital_plan", "Split a bankroll (copper) across current flips with risk caps.",
             {"bankroll": {"type": "integer", "minimum": 0, "maximum": 10**12},
              "reserve": {"type": "integer", "minimum": 0, "maximum": 10**12}}, capital_plan, ["bankroll"]),
        Tool("get_market_signals", "Shortages, price dips, supply flow, sales-rate jumps, price gaps, structural "
             "breaks. Estimates.",
             {"kind": {"type": "string", "enum": ["shortage", "dips", "flow", "demand_jumps", "gaps", "breaks"]},
              "limit": LIMIT}, get_market_signals),
        Tool("get_listing_depth", "One item's listings: cost of the cheapest 5/20/100 units, price levels.",
             {"item": ITEM}, get_listing_depth, ["item"]),
        Tool("get_timing", "Best hour and weekday to buy or sell one item, when its pattern is reliable.",
             {"item": ITEM}, get_timing, ["item"]),
        Tool("list_events", "Upcoming events and the playbook items to watch (estimate).", {"limit": LIMIT}, list_events),
        Tool("get_stock_health", "Your stock: overstocked, no demand seen, aged unsold positions, realised returns.",
             {"limit": LIMIT}, get_stock_health),
        Tool("list_disenchants", "AH gear worth buying to disenchant (yields unconfirmed on Forever).",
             {"limit": LIMIT}, list_disenchants),
        Tool("list_shuffles", "Buy, convert with known recipes, sell: profit per run.", {"limit": LIMIT}, list_shuffles),
        Tool("get_watchlist", "Your watchlist with current prices.", {}, get_watchlist),
        Tool("get_alerts", "Your price alerts and recent deal alerts.", {"limit": LIMIT}, get_alerts),
        Tool("get_vendor_price", "What a vendor pays for one item and whether your client verified it; unverified "
             "= no basis for a recommendation.", {"item": ITEM}, get_vendor_price, ["item"]),
        Tool("get_strategy_knowledge", "Which strategies are verified on Forever: status, evidence label, mechanics, "
             "risks, sources. No filter = index.",
             {"id": {"type": "string", "maxLength": 64}, "category": {"type": "string", "enum": list(_KB_CATEGORIES)},
              "status": {"type": "string", "enum": list(_KB_STATUSES)}}, get_strategy_knowledge),
        Tool("get_item_across_houses", "One item at each of your houses (Umbral Market, Forever AH): prices, "
             "changes, cross-check, daily history. Credit sources.",
             {"item": ITEM, "days": {"type": "integer", "minimum": 1, "maximum": 90}}, get_item_across_houses, ["item"]),
        Tool("get_deals_and_movers", "Forever AH deals under market/vendor price (net after cut) or 24h movers.",
             {"kind": {"type": "string", "enum": ["deals_market", "deals_vendor", "movers"]}, "limit": LIMIT},
             get_deals_and_movers),
        Tool("price_shopping_list", "Cost to buy items from current listings; shortfalls unpriced.",
             {"items": {"type": "array", "maxItems": 25, "items": {"type": "object", "required": ["item", "qty"],
              "properties": {"item": {"type": "string"}, "qty": {"type": "integer"}}}}},
             price_shopping_list, ["items"]),
        Tool("get_data_health", "Shared-data pipeline health, or Blizzard house mapping status (read only).",
             {"kind": {"type": "string", "enum": ["pipeline", "houses"]}}, get_data_health),
        Tool("build_gold_plan", "Staged plan to a gold target (copper): positions, expected/worse gold per "
             "checkpoint, shortfall chance.",
             {"target": {"type": "integer", "minimum": 1}, "days": {"type": "integer", "minimum": 1, "maximum": 60},
              "capital": {"type": "integer", "minimum": 0}, "no_professions": {"type": "boolean"},
              "max_minutes_per_day": {"type": "integer", "minimum": 1, "maximum": 1440},
              "risk": {"type": "string", "enum": ["bold", "balanced", "cautious"]}}, build_gold_plan, ["target"]),
    )
    return {t.name: t for t in tools}
