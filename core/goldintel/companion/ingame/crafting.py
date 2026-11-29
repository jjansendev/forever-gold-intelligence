"""In-game Crafting & planner tab (P5-04; contract: docs/INGAME_TABS.md): GoldIntelData.ext.crafting.

Two parts, both straight from the services the dashboard pages call, so the same id shows the same
numbers in both UIs:

* houses[kind]: the most profitable crafts per profession at each house, from `svc.crafting(market)`
  (the Crafting Profits page with no character picked; the same call the file's `markets[kind].recipes`
  uses). Capped per character and profession: every character's best PER_PROFESSION recipes of each
  profession it knows, plus the best of each profession overall (the tab says "top N of M"). Each row
  lists who knows it (`k`, indexes into `chars`) so the tab can show "my recipes" for the character
  logged in. `prof` per house is the page's "Recipes by profession" card (why a profession has no rows:
  unprofitable, or missing prices), `miss` the prices most often missing.
* plans: the Profession Planner (`svc.leveling`) for each character and profession it has, from its
  skill to the next rank cap, at the character's own house: steps (recipe, expected crafts, materials,
  what the made item is worth sold to a vendor / on the AH / disenchanted, the credit counted, net) and
  the shopping list (each line with its price basis and age).

Row ids (the dashboard's own keys): crafts "craft:<recipe id>" (/api/crafting rows by recipe_id), plan
steps "lv:<character id>:<profession>:<recipe id>:<skill from>" (a /api/leveling leg), shopping lines
"lvbuy:<character id>:<profession>:<item id>" (a /api/leveling shopping line).

Nothing here computes a price or a profit: every number is copied from the service's row. Two things are
presentation only: the cart price limit for a craft's materials (the dashboard's craftEntries rule: the
vendor price, else 5% over the price the page used) and the trust of a plan step (the weakest of its
materials' shopping lines, through market/quote.combine, as the planner's Route table shows it).
"""
from __future__ import annotations

import math

NAME = "crafting"
VERSION = 1
BUDGET = 64 * 1024

PER_PROFESSION = (10, 6, 3)     # crafts per character x profession (and per profession overall); smaller if over budget
MAX_PLANS = 8                   # character x profession plans
MAX_LEGS = (40, 20)             # steps per plan
MAX_SHOP = (30, 15)             # shopping lines per plan
MISSING = 5                     # most often missing prices per house
CREDIT = "best"                 # made items: the best of vendor, AH (after the cut) and disenchant (planner "Best of these")
OBJECTIVE = "gold"              # planner route: cheapest
CAPS = (75, 150, 225, 300)      # profession rank caps: a plan goes to the next one
HEADROOM = 1.05                 # cart price limit over the page's AH price (web/app.js craftEntries)
COLOUR = {"red": "r", "orange": "o", "yellow": "y", "green": "g", "grey": "x"}
USED = {"vendor": "v", "ah": "a", "de": "d"}


def _i(v) -> int:
    return round(v or 0)


def _trust(ctx, row: dict) -> dict:
    """ctx.trust with the planner's 'crafted_cost' basis (a part you make) written as 'crafted'."""
    if row.get("basis") == "crafted_cost":
        row = {**row, "basis": "crafted"}
    return ctx.trust(row) if "conf" in row else {}


# ── characters ───────────────────────────────────────────────────────────────
def _characters(repo) -> list[dict]:
    return repo.query("SELECT character_id, name, realm, faction, home_market_id, guid FROM character ORDER BY name, character_id")


def _house_of(ch: dict, houses: dict) -> str | None:
    """The house kind a character's plan is priced at: its home market, else its faction's house."""
    for kind, mid in houses.items():
        if mid and mid == ch.get("home_market_id"):
            return kind
    for kind in (ch.get("faction"), "neutral"):
        if kind in houses:
            return kind
    return next(iter(houses), None)


# ── crafts ───────────────────────────────────────────────────────────────────
def _mats(r: dict) -> list[list[int]]:
    """{item, qty, price limit, how}: how 0 = AH, 1 = vendor, 2 = make it yourself first (a part)."""
    out = []
    for x in r.get("reagents") or []:
        if x.get("unit_cost") is None:
            continue
        how = 1 if x.get("method") == "vendor" else 2 if x.get("method") == "crafted_cost" else 0
        cap = int(x["unit_cost"]) if how == 1 else math.ceil(x["unit_cost"] * HEADROOM)
        out.append([int(x["item_id"]), int(x["quantity"]), cap, how])
    return out


def craft_row(ctx, r: dict, who: list[int], names: dict) -> dict:
    out_id = int((r.get("outputs") or [{}])[0].get("item_id") or 0)
    row = {"id": f"craft:{int(r['recipe_id'])}", "rid": int(r["recipe_id"]), "n": r.get("name") or "",
           "pr": r.get("profession") or "", "c": _i(r.get("material_cost")), "r": _i(r.get("net_revenue")),
           "p": _i(r.get("profit")), "m": _mats(r), **_trust(ctx, r)}
    if out_id:
        row["item"] = out_id
        if names.get(str(out_id)):
            row["on"] = names[str(out_id)]
    if r.get("roi") is not None:
        row["roi"] = _i(r["roi"] * 100)
    if r.get("liquidity_units_per_day") is not None:
        row["d"] = round(float(r["liquidity_units_per_day"]), 1)
    if r.get("est_days_to_sell") is not None:
        row["dts"] = round(float(r["est_days_to_sell"]), 1)
    if who:
        row["k"] = who
    if any(c.get("level") == "block" for c in r.get("checks") or []):
        row["uv"] = 1                       # unverified sell price (the page's price-check mark)
    if r.get("known") is False:
        row["nk"] = 1                       # no character of yours knows it (the shared recipe database)
    return row


def _crafts(ctx, market_id: str, knows: dict, per: int, res: dict | None = None) -> dict:
    if res is None:
        res = ctx.svc.crafting(market_id, catalog=True)    # with the shared recipe database (rows say nk)
    names = res.get("item_names") or {}
    done = sorted((r for r in res.get("all") or [] if r.get("complete") and r.get("profit") is not None),
                  key=lambda r: (-(r["profit"] or 0), r["recipe_id"]))
    keep: dict[int, dict] = {}
    seen: dict[tuple, int] = {}
    for r in done:
        rid = r["recipe_id"]
        groups = [(None, r["profession"])] + [(c, r["profession"]) for c in knows.get(rid, [])]
        for g in groups:
            if seen.get(g, 0) < per:
                seen[g] = seen.get(g, 0) + 1
                keep[rid] = r
    rows = [craft_row(ctx, r, knows.get(r["recipe_id"], []), names) for r in done if r["recipe_id"] in keep]
    out: dict = {"rows": rows}
    if len(done) > len(rows):
        out["total"] = len(done)
    out["prof"] = [{"pr": p["profession"], "n": p["recipes"], "ok": p["profitable"], "bad": p["unprofitable"],
                    "miss": p["missing_prices"]} for p in res.get("by_profession") or []]
    out["miss"] = [{"item": int(m["item_id"]), "n": m.get("name") or "", "c": int(m["recipes"])}
                   for m in (res.get("missing_items") or [])[:MISSING]]
    out["rc"] = int(res.get("recipes_considered") or 0)
    return out


# ── plans ────────────────────────────────────────────────────────────────────
class _Q:
    """A shopping line's price as market/quote.combine reads a PriceQuote."""

    def __init__(self, line: dict) -> None:
        q = line.get("quote") or {}
        self.basis = "crafted" if line.get("basis") == "crafted_cost" else (line.get("basis") or "none")
        self.confidence = float(line.get("conf") or 0)
        self.age_s = line.get("age")
        self.flags = list(line.get("flags") or [])
        self.observed_at = q.get("observed_at")
        self._d = q or {"basis": self.basis}

    def to_dict(self) -> dict:
        return dict(self._d)


def next_cap(skill: int) -> int | None:
    return next((c for c in CAPS if c > skill), None)


def leg_row(ctx, cid: int, prof: str, leg: dict, shop: dict) -> dict:
    from ...market.quote import combine
    row = {"id": f"lv:{cid}:{prof}:{int(leg['recipe_id'])}:{int(leg['skill_from'])}", "rid": int(leg["recipe_id"]),
           "n": leg.get("recipe_name") or "", "s0": int(leg["skill_from"]), "s1": int(leg["skill_to"]),
           "col": COLOUR.get(str(leg.get("colour") or ""), "")}
    if leg.get("kind") == "gather":
        row["gt"] = 1
        if leg.get("learn_note"):
            row["ln"] = leg["learn_note"]
        return row
    row.update(x=round(float(leg.get("expected_crafts") or 0), 1), c=_i(leg.get("cost_per_craft")),
               g=_i(leg.get("gross_cost")), cr=_i(leg.get("credit_total")), p=_i(leg.get("expected_cost")),
               l=leg.get("learn") or "", b=[int(x) for x in leg.get("bands") or []],
               m=[[int(i), round(float(q), 1)] for i, q in (leg.get("reagents") or {}).items()])
    if leg.get("learn_cost"):
        row["lc"] = int(leg["learn_cost"])
    if leg.get("learn_note"):
        row["ln"] = leg["learn_note"]
    if leg.get("orange_estimated"):
        row["est"] = 1
    if leg.get("alt"):
        row["alt"] = leg["alt"]
    made = leg.get("made")
    if made:
        row["item"] = int(made["item_id"])
        row["on"] = made.get("name") or ""
        if (made.get("qty") or 1) != 1:
            row["mq"] = made["qty"]
        for key, k in (("vendor", "mv"), ("ah", "ma")):
            if (made.get(key) or {}).get("value"):
                row[k] = _i(made[key]["value"])
        de = made.get("de") or {}
        if de.get("eligible") and de.get("value"):
            row["md"] = _i(de["value"])
            if not de.get("credited"):
                row["mdx"] = 1                        # shown, not credited (no Enchanting on the account)
        if de.get("needs"):
            row["dn"] = de["needs"]
        if made.get("used"):
            row["u"] = USED.get(made["used"], "")
        row["cp"] = _i(made.get("counted"))           # credit counted per craft
    lines = [shop[int(i)] for i in (leg.get("reagents") or {}) if int(i) in shop]
    if lines:
        row.update(_trust(ctx, combine([_Q(x) for x in lines])))
    return row


def shop_row(ctx, cid: int, prof: str, s: dict) -> dict:
    row = {"id": f"lvbuy:{cid}:{prof}:{int(s['item_id'])}", "item": int(s["item_id"]), "n": s.get("name") or "",
           "q": round(float(s.get("qty") or 0), 1), "b": int(s.get("buy") or 0), "h": int(s.get("have") or 0),
           "u": _i(s.get("unit")), "c": _i(s.get("cost")),
           "src": {"vendor": "v", "craft it": "c"}.get(str(s.get("source") or ""), "a"), **_trust(ctx, s)}
    if s.get("listed_now") is not None:
        row["ln"] = int(s["listed_now"])
    if s.get("estimate"):
        row["est"] = 1
    if s.get("max_unit"):
        row["mx"] = int(s["max_unit"])
    return row


def plan(ctx, ch: dict, idx: int, prof: dict, kind: str, legs_cap: int, shop_cap: int,
         memo: dict | None = None) -> dict | None:
    skill = int(prof.get("skill") or 1)
    target = next_cap(skill)
    if target is None:
        return None
    cid, pname = int(ch["character_id"]), prof["name"]
    key = (ctx.houses[kind], cid, pname, target)
    d = memo.get(key) if memo is not None else None
    if d is None:              # the shorter plans of an over-budget file reuse the planner's answer (GB-183)
        d = ctx.svc.leveling(ctx.houses[kind], cid, pname, target, credit=CREDIT, objective=OBJECTIVE)
        if memo is not None:
            memo[key] = d
    out = {"id": f"lv:{cid}:{pname}", "ch": idx, "pr": pname, "h": kind, "s0": int(d.get("current") or skill),
           "s1": target, "cr": CREDIT, "ob": OBJECTIVE}
    p = d.get("plan")
    if not p:
        out["note"] = d.get("note") or "No plan."
        return out
    shop = {int(s["item_id"]): s for s in d.get("shopping") or []}
    out.update(ok=1 if p.get("reachable") else 0, x=round(float(p.get("crafts") or 0), 1),
               tot=_i(p.get("total_cost")), mat=_i(p.get("materials_cost")), lc=_i(p.get("learn_cost")),
               gr=_i(p.get("gross_cost")), cd=_i(p.get("credit_total")), net=_i(p.get("net_cost")),
               legs=ctx.cap([leg_row(ctx, cid, pname, leg, shop) for leg in p.get("legs") or []], legs_cap),
               shop=ctx.cap([shop_row(ctx, cid, pname, s) for s in d.get("shopping") or []], shop_cap))
    if p.get("blocked_at") is not None:
        out["bl"] = int(p["blocked_at"])
    if p.get("ranks"):
        out["rk"] = [f"{r['rank']} (cap {r['cap']}, train from {r['train_at']}, level {r['level']})" for r in p["ranks"]]
    if d.get("profession_note"):
        out["pn"] = d["profession_note"]
    if d.get("excluded"):
        out["xn"] = len(d["excluded"])
    return out


def _plans(ctx, chars: list[dict], legs_cap: int, shop_cap: int, memo: dict | None = None) -> list[dict]:
    allowed = {p.lower() for p in getattr(ctx.svc, "LEVEL_PROFESSIONS", [])}
    out: list = []
    for idx, ch in enumerate(chars, 1):
        kind = _house_of(ch, ctx.houses)
        if kind is None:
            continue
        for prof in sorted(ctx.svc.repo.character_professions(ch["character_id"]), key=lambda p: p["name"]):
            if prof["name"].lower() not in allowed or len(out) >= MAX_PLANS:
                continue
            p = plan(ctx, ch, idx, prof, kind, legs_cap, shop_cap, memo)
            if p:
                out.append(p)
    return out


def _size(v) -> int:
    from ..datafile import to_lua
    return len(to_lua(v, 1).encode("utf-8"))


def build(ctx):
    if not any(ctx.houses.values()):
        return None                  # no house priced in the file yet: nothing to price crafts or plans at
    repo = ctx.svc.repo
    chars = _characters(repo)
    index = {int(c["character_id"]): i for i, c in enumerate(chars, 1)}
    knows: dict[int, list[int]] = {}
    for r in repo.query("SELECT recipe_id, character_id FROM character_recipe ORDER BY character_id"):
        if r["character_id"] in index:
            knows.setdefault(int(r["recipe_id"]), []).append(index[r["character_id"]])
    lv: dict = {}
    plans = _plans(ctx, chars, MAX_LEGS[0], MAX_SHOP[0], lv)
    # one crafting result per house, whatever the size budget asks for below (GB-183: it was rebuilt up to
    # 3x per house)
    res = {kind: ctx.svc.crafting(mid, catalog=True) for kind, mid in ctx.houses.items() if mid}
    houses = {kind: _crafts(ctx, mid, knows, PER_PROFESSION[0], res[kind]) for kind, mid in ctx.houses.items() if mid}
    # g: the GUID, so the game tells its own character apart from a "Name Surname" (GB-031)
    out = {"chars": [{"n": c["name"], **({"r": c["realm"]} if c.get("realm") else {}),
                      **({"g": c["guid"]} if c.get("guid") else {})} for c in chars],
           "houses": houses, "plans": plans, "cr": CREDIT}
    # over the size budget: fewer crafts per profession, then shorter plans (the tab shows "top N of M")
    for per in PER_PROFESSION[1:]:
        if _size(out) <= BUDGET:
            break
        out["houses"] = {kind: _crafts(ctx, mid, knows, per, res[kind]) for kind, mid in ctx.houses.items() if mid}
    if _size(out) > BUDGET:
        out["plans"] = _plans(ctx, chars, MAX_LEGS[1], MAX_SHOP[1], lv)
    return out
