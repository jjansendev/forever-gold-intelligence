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
from .grounding import age_words
from .prefs import load_prefs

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
    return out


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
               "demand_estimate": a["demand"], "flags": [f.get("code") if isinstance(f, dict) else f for f in a["flags"]],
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
                                                  "sold_per_day", "profit_per_day", "suggest_units", "warn",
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
        rows = [eligibility(_add_trust(_slim(o, ("item_key", "name", "units", "buy_below", "expected_sell", "cost",
                                                 "expected_profit", "prob_profit", "horizon_days", "conf", "age",
                                                 "basis", "flags", "observed_at")), now), o.get("cost"))
                for o in s.get("opportunities", [])[:limit]]
        out = {"horizon_days": s.get("horizon_days"), "opportunities": rows, "evaluated": s.get("evaluated"),
               "skipped": s.get("skipped", [])[:5], "near_misses": s.get("near_misses", [])[:3],
               "basis": "forecast checked against past days; an estimate"}
        if not rows:
            out["missing"] = "no swing trade passes the filters right now (see skipped)"
        return out

    def get_opportunities(kind: str | None = None, limit: int = 5):
        from ..services import opportunities as opp
        mk = need_market()
        board = opp.load(svc.repo, mk)
        if not board or board.get("data_key") != opp.data_key(svc.repo):
            board = opp.build(svc, mk)               # read-only: built, not stored (the page stores its own)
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
            o = _slim(r, ("kind", "label", "name", "plan", "qty", "cost", "profit", "roi", "gpd", "days", "conf", "p10",
                          "buy_at", "sell_at", "profession", "recipe_id"))
            o.update(trust(now, observed_at=r.get("observed_at") or scan, conf=r.get("conf"), basis="Opportunities board"))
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
    def list_crafts(limit: int = 5):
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
    def list_farms(limit: int = 5):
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
        out = {"top": rows, "note": f["rankings"]["note"], "sessions_recorded": len(f["sessions"]),
               "basis": "estimate: recorded sessions, loot valued at today's prices after the AH cut; "
                        "realized_gph = coin + your matched AH sales - consumables (actual)"}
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
                 **{k: src.get(k) for k in ("observed_at", "data_age", "basis", "confidence", "stale",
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
        Tool("get_opportunities", "The Opportunities board: every strategy ranked by gold per day (gpd), with a "
             "worse-case profit (p10).",
             {"kind": {"type": "string", "enum": ["flip", "cross", "craft", "disenchant", "vendor_ah", "ah_vendor",
                                                  "swing", "shuffle"]}, "limit": LIMIT}, get_opportunities),
        Tool("compare_strategies", "One table across flips, Neutral/faction, crafts, farming and vendor flips: profit, "
             "gold/hour where recorded, capital, requirements, risk, confidence, freshness.",
             {"kinds": {"type": "array", "items": {"type": "string", "enum": list(COMPARE_KINDS)}},
              "per_kind": {"type": "integer", "minimum": 1, "maximum": 5}}, compare_strategies),
        Tool("list_crafts", "Most profitable crafts the selected character knows; undervalued materials.",
             {"limit": LIMIT}, list_crafts),
        Tool("get_recipe", "One recipe: materials with prices, cost, output value after the cut, profit, and whether "
             "the selected character knows it.", {"recipe": ITEM}, get_recipe, ["recipe"]),
        Tool("list_farms", "Farming zones by gold/hour from your recorded sessions (an ESTIMATE; realized_gph is what "
             "actually came in).", {"limit": LIMIT}, list_farms),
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
    )
    return {t.name: t for t in tools}
