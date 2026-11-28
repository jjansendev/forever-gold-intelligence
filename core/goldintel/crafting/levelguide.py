"""Profession levelling guide: the cheapest expected route from one skill to another, over every
recipe of the profession (not only the ones a character knows), so you can plan a profession you
haven't picked up yet.

Per skill point it picks the recipe with the lowest expected cost for that point:
  (material cost - what the item it makes is worth to you) / chance of a skill-up
among the recipes worth learning: a recipe not learned yet is learned only when the route's total cost
(materials + its one-time recipe item price or trainer fee) is lower with it (choose_learnables,
ENG-010). The "crafts" and "balanced" objectives still spread a learn cost over the points it can give. Skill-up chance: orange
(and below yellow) 100%; from yellow to grey (grey - skill) / (grey - yellow); grey 0%. That's the
long-standing Classic formula; Forever's own thresholds come from its client data.

A recipe whose learn skill isn't known (trainer recipes the client data doesn't carry) is assumed
learnable from yellow (never earlier), flagged, until the addon sees the trainer.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .leveling import SkillBands

# Classic rank caps: you must train the next rank before going past each (trainer, at the skill
# and character level shown). Forever may differ; shown as a reminder, not enforced.
RANKS = [(75, "Journeyman", 50, 10), (150, "Expert", 125, 20), (225, "Artisan", 200, 35)]

# Mining levels mostly by mining nodes; smelting gives points only in a few ranges of Forever's data.
# Node skill requirements are the STANDARD CLASSIC values (warcraft.wiki.gg "Mining"), not Forever's
# client data (the recipe database has no gathering nodes), with the Classic colour rule: orange from
# the requirement, yellow +25, green +50, grey +100. Shown as guidance where no smelt gives points.
MINING_NODES_SOURCE = "standard Classic node skills (warcraft.wiki.gg), not Forever's client data"
MINING_NODES = [("Copper Vein", 1), ("Tin Vein", 65), ("Silver Vein", 75), ("Iron Deposit", 125),
                ("Gold Vein", 155), ("Mithril Deposit", 175), ("Truesilver Deposit", 230),
                ("Small Thorium Vein", 245), ("Rich Thorium Vein", 275)]

OBJECTIVES = ("gold", "crafts", "balanced")


@dataclass
class Candidate:
    recipe_id: int
    name: str
    bands: SkillBands
    cost: int                         # materials per craft, copper
    credit: int = 0                   # what the item made is worth to you per craft (vendor / AH)
    learn: str = "trainer"            # trainer | auto | item | known
    learn_cost: int = 0               # one-time: recipe item / trainer fee (0 when known or unknown)
    learn_note: str | None = None
    orange_estimated: bool = False
    reagents: tuple = ()              # ((item_id, qty), ...)
    makes: tuple | None = None        # (item_id, qty)
    kind: str = "craft"               # craft | gather (mining nodes: no materials, no crafts)


@dataclass
class Leg:
    skill_from: int
    skill_to: int
    recipe_id: int
    recipe_name: str
    colour: str
    expected_crafts: float
    expected_cost: int
    cost_per_craft: int
    learn: str
    learn_cost: int
    learn_note: str | None
    orange_estimated: bool
    bands: tuple
    reagents: dict = field(default_factory=dict)
    kind: str = "craft"               # craft | gather
    alt: str | None = None            # Mining: the node that also gives points here ("or mine ...")
    credit_per_craft: int = 0         # what each craft's product is worth to you (the plan's choice)
    gross_cost: int = 0               # materials for the expected crafts, before that credit
    credit_total: int = 0             # credit counted: gross_cost - expected_cost (never above the materials)


def colour(b: SkillBands, s: int) -> str:
    if s < b.orange:
        return "red"
    if s < b.yellow:
        return "orange"
    if s < b.green:
        return "yellow"
    if s < b.grey:
        return "green"
    return "grey"


def mining_nodes() -> list[Candidate]:
    """Mining nodes as gathering steps (standard Classic values, see MINING_NODES)."""
    return [Candidate(-(i + 1), f"Mine {name}s", SkillBands(req, req + 25, req + 50, req + 100), 0, learn="gather",
                      learn_note=MINING_NODES_SOURCE, kind="gather")
            for i, (name, req) in enumerate(MINING_NODES)]


def _best_gather(gather: list[Candidate], s: int):
    """The node with the best skill-up chance at s; ties go to the higher node (better ore)."""
    best = None
    for g in gather:
        p = g.bands.chance(s)
        if p > 0 and (best is None or (p, g.bands.orange) > (best[1], best[0].bands.orange)):
            best = (g, p)
    return best


def _point_cost(c: Candidate, s: int) -> float | None:
    p = c.bands.chance(s)
    return max(0, c.cost - c.credit) / p if p > 0 else None


def choose_learnables(cands: list[Candidate], current: int, target: int, learned: set[int]) -> set[int]:
    """Which recipes to learn for the cheapest route (ENG-010). Spreading a one-time learn cost over
    the points a recipe can still give (the old greedy) isn't optimal: it paid a 500c trainer fee to save
    10c a point over 30 points. Here the route's TOTAL cost is compared with and without each recipe that
    costs something to learn: start from the free ones (known, auto, no fee) and add, one at a time, the
    recipe that lowers the total most (materials + fees), until none does. Points no chosen recipe can
    give count as unaffordable, so a recipe that is the only way past a skill is always taken."""
    big = 1e15
    free = {c.recipe_id for c in cands if c.recipe_id in learned or not c.learn_cost}
    paid = [c for c in cands if c.recipe_id not in free]
    pts = range(current, target)
    costs = {c.recipe_id: [_point_cost(c, s) for s in pts] for c in cands}
    reachable = [any(costs[c.recipe_id][i] is not None for c in cands) for i in range(len(pts))]

    def total(allowed: set[int]) -> float:
        best = [big] * len(pts)
        for rid in allowed:
            for i, v in enumerate(costs[rid]):
                if v is not None and v < best[i]:
                    best[i] = v
        t = sum(b for b, r in zip(best, reachable) if r)
        # a paid recipe's fee counts once, and only if some point uses it
        for c in cands:
            if c.recipe_id in allowed and c.recipe_id not in free and any(
                    v is not None and v <= best[i] for i, v in enumerate(costs[c.recipe_id])):
                t += c.learn_cost
        return t
    chosen = set(free)
    cur = total(chosen)
    while True:
        best_r, best_t = None, cur
        for c in paid:
            if c.recipe_id in chosen:
                continue
            t = total(chosen | {c.recipe_id})
            if t < best_t - 1e-9:
                best_r, best_t = c.recipe_id, t
        if best_r is None:
            return chosen
        chosen.add(best_r)
        cur = best_t


def route(cands: list[Candidate], current: int, target: int, *, objective: str = "gold",
          gather: list[Candidate] | None = None, ranks: list | None = None) -> dict:
    """objective: "gold" = cheapest expected cost per point; "crafts" = fewest expected crafts per point
    (cost breaks ties); "balanced" = per point, each option's cost relative to the cheapest option plus
    its crafts relative to the fewest, lowest sum wins. gather: steps used where no recipe gives a point
    (Mining nodes), and named as the alternative beside smelting legs."""
    if target <= current:
        raise ValueError("target must be above the current skill")
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {', '.join(OBJECTIVES)}")
    gather = gather or []
    learned: set[int] = {c.recipe_id for c in cands if c.learn in ("known", "auto")}
    legs: list[Leg] = []
    shopping: dict[int, float] = {}
    total, learn_total, blocked, gross = 0.0, 0, None, 0.0
    allowed = choose_learnables(cands, current, target, learned) if objective == "gold" else None
    for s in range(current, target):
        opts = []
        for c in cands:
            p = c.bands.chance(s)
            if p <= 0:
                continue
            if allowed is not None and c.recipe_id not in allowed:
                continue                       # gold: only the recipes worth learning (fees counted once)
            per = max(0, c.cost - c.credit) / p
            if allowed is None and c.recipe_id not in learned and c.learn_cost:
                per += c.learn_cost / max(1, c.bands.grey - s)
            opts.append((per, 1 / p, c, p))
        g = _best_gather(gather, s)
        if not opts:
            if g is None:
                blocked = s
                break
            gc, gp = g
            if legs and legs[-1].recipe_id == gc.recipe_id and legs[-1].skill_to == s:
                legs[-1].skill_to = s + 1
            else:
                legs.append(Leg(s, s + 1, gc.recipe_id, gc.name, colour(gc.bands, s), 0, 0, 0, "gather", 0,
                                gc.learn_note, False, (gc.bands.orange, gc.bands.yellow, gc.bands.green, gc.bands.grey),
                                kind="gather"))
            continue
        if objective == "gold":
            best = min(opts, key=lambda o: (o[0], o[1]))
        elif objective == "crafts":
            best = min(opts, key=lambda o: (round(o[1], 6), o[0]))
        else:
            lo_cost, lo_crafts = max(1.0, min(o[0] for o in opts)), min(o[1] for o in opts)
            best = min(opts, key=lambda o: (o[0] / lo_cost + o[1] / lo_crafts, o[0]))
        _, _, c, p = best
        crafts = 1 / p
        point_cost = max(0, c.cost - c.credit) * crafts
        point_gross = c.cost * crafts
        gross += point_gross
        if c.recipe_id not in learned:
            learned.add(c.recipe_id)
            learn_total += c.learn_cost
            new_learn = True
        else:
            new_learn = False
        total += point_cost
        if legs and legs[-1].recipe_id == c.recipe_id and legs[-1].skill_to == s:
            leg = legs[-1]
            leg.skill_to = s + 1
            leg.expected_crafts += crafts
            leg.expected_cost += round(point_cost)
            leg._gross = getattr(leg, "_gross", 0.0) + point_gross
        else:
            leg = Leg(s, s + 1, c.recipe_id, c.name, colour(c.bands, s), crafts, round(point_cost), c.cost,
                      c.learn, c.learn_cost if new_learn else 0, c.learn_note, c.orange_estimated,
                      (c.bands.orange, c.bands.yellow, c.bands.green, c.bands.grey), credit_per_craft=c.credit)
            leg._gross = point_gross
            if g is not None:
                leg.alt = f"or {g[0].name[0].lower()}{g[0].name[1:]} ({colour(g[0].bands, s)} at {s})"
            legs.append(leg)
        for item, q in c.reagents:
            leg.reagents[item] = leg.reagents.get(item, 0) + q * crafts
            shopping[item] = shopping.get(item, 0) + q * crafts
    for leg in legs:
        if hasattr(leg, "_gross"):
            leg.gross_cost = round(leg.__dict__.pop("_gross"))
            leg.credit_total = max(0, leg.gross_cost - leg.expected_cost)
        leg.expected_crafts = round(leg.expected_crafts, 1)
        leg.reagents = {k: round(v, 1) for k, v in leg.reagents.items()}
    ranks = [{"cap": cap, "rank": name, "train_at": at, "level": lvl}
             for cap, name, at, lvl in (RANKS if ranks is None else ranks) if current < cap + 1 and target > cap]
    crafted = [leg for leg in legs if leg.kind == "craft"]
    return {"start": current, "target": target, "reachable": blocked is None, "blocked_at": blocked,
            "objective": objective, "crafts": round(sum(leg.expected_crafts for leg in crafted), 1),
            "gather_points": sum(leg.skill_to - leg.skill_from for leg in legs if leg.kind == "gather"),
            "legs": [leg.__dict__ for leg in legs], "materials_cost": round(total), "learn_cost": learn_total,
            "total_cost": round(total) + learn_total,
            "gross_cost": round(gross), "credit_total": max(0, round(gross) - round(total)), "net_cost": round(total), "shopping": {k: round(v, 1) for k, v in shopping.items()},
            "ranks": ranks}
