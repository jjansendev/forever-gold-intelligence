"""Profession levelling guide: the cheapest expected route from one skill to another, over every
recipe of the profession (not only the ones a character knows), so you can plan a profession you
haven't picked up yet.

Per skill point it picks the recipe with the lowest expected cost for that point:
  (material cost - what the item it makes is worth to you) / chance of a skill-up
plus, for a recipe not learned yet, its learning cost (recipe item price, or the trainer's fee when
the addon has seen it) spread over the points that recipe can still give. Skill-up chance: orange
(and below yellow) 100%; from yellow to grey (grey - skill) / (grey - yellow); grey 0%. That's the
long-standing Classic formula; Forever's own thresholds come from its client data.

A recipe whose learn skill isn't known (trainer recipes the client data doesn't carry) is assumed
learnable from `yellow - (grey - yellow)`, flagged, until the addon sees the trainer.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .leveling import SkillBands

# Classic rank caps: you must train the next rank before going past each (trainer, at the skill
# and character level shown). Forever may differ; shown as a reminder, not enforced.
RANKS = [(75, "Journeyman", 50, 10), (150, "Expert", 125, 20), (225, "Artisan", 200, 35)]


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


def route(cands: list[Candidate], current: int, target: int) -> dict:
    if target <= current:
        raise ValueError("target must be above the current skill")
    learned: set[int] = {c.recipe_id for c in cands if c.learn in ("known", "auto")}
    legs: list[Leg] = []
    shopping: dict[int, float] = {}
    total, learn_total, blocked = 0.0, 0, None
    for s in range(current, target):
        best = None
        for c in cands:
            p = c.bands.chance(s)
            if p <= 0:
                continue
            per = max(0, c.cost - c.credit) / p
            if c.recipe_id not in learned and c.learn_cost:
                per += c.learn_cost / max(1, c.bands.grey - s)
            if best is None or per < best[0]:
                best = (per, c, p)
        if best is None:
            blocked = s
            break
        _, c, p = best
        crafts = 1 / p
        point_cost = max(0, c.cost - c.credit) * crafts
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
        else:
            leg = Leg(s, s + 1, c.recipe_id, c.name, colour(c.bands, s), crafts, round(point_cost), c.cost,
                      c.learn, c.learn_cost if new_learn else 0, c.learn_note, c.orange_estimated,
                      (c.bands.orange, c.bands.yellow, c.bands.green, c.bands.grey))
            legs.append(leg)
        for item, q in c.reagents:
            leg.reagents[item] = leg.reagents.get(item, 0) + q * crafts
            shopping[item] = shopping.get(item, 0) + q * crafts
    for leg in legs:
        leg.expected_crafts = round(leg.expected_crafts, 1)
        leg.reagents = {k: round(v, 1) for k, v in leg.reagents.items()}
    ranks = [{"cap": cap, "rank": name, "train_at": at, "level": lvl}
             for cap, name, at, lvl in RANKS if current < cap + 1 and target > cap]
    return {"start": current, "target": target, "reachable": blocked is None, "blocked_at": blocked,
            "legs": [leg.__dict__ for leg in legs], "materials_cost": round(total), "learn_cost": learn_total,
            "total_cost": round(total) + learn_total, "shopping": {k: round(v, 1) for k, v in shopping.items()},
            "ranks": ranks}
