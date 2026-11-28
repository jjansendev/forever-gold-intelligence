"""Profession leveling planner: cheapest expected route from current to target skill.

Skill-up chance model (stated, not verified for Forever): the long-standing classic community
formula — orange 100%; between yellow and grey: chance = (grey - skill) / (grey - yellow);
grey 0%. Recipes without known yellow/grey thresholds are excluded *with a reason* rather than
guessed. With no one-time learn costs each skill point is an independent choice, so picking the
cheapest expected cost per point at every level is optimal for expected total cost. One-time recipe
costs break that (ENG-010): the levelling guide (levelguide.choose_learnables) compares route totals
with and without each recipe worth learning.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .profit import Recipe

MODEL_NOTE = ("skill-up chance uses the classic community formula (grey-skill)/(grey-yellow); "
              "unverified for Forever")


@dataclass(frozen=True)
class SkillBands:
    orange: int      # learnable / guaranteed from here
    yellow: int
    green: int
    grey: int

    def chance(self, skill: int) -> float:
        if skill < self.orange or skill >= self.grey:
            return 0.0
        if skill < self.yellow:
            return 1.0
        return max(0.0, (self.grey - skill) / (self.grey - self.yellow))


@dataclass
class Step:
    skill_from: int
    skill_to: int
    recipe_id: int
    recipe_name: str
    expected_crafts: float
    expected_cost: int
    cost_per_craft: int
    reagents: dict[int, float] = field(default_factory=dict)   # item_id -> expected quantity


@dataclass
class Plan:
    start: int
    target: int
    reachable: bool
    steps: list[Step]
    total_expected_cost: int | None
    shopping_list: dict[int, float]
    excluded: dict[int, str]
    assumptions: list[str]
    blocked_at: int | None = None


def plan(recipes: list[Recipe], bands: dict[int, SkillBands], craft_cost: dict[int, int | None], *,
         current: int, target: int, known: set[int] | None = None, credit: dict[int, int] | None = None) -> Plan:
    """craft_cost: recipe_id -> material cost per craft (None if unpriced).
    credit: optional recipe_id -> value recovered per craft (e.g. vendor or AH net of the output);
    default none (conservative)."""
    if target <= current:
        raise ValueError("target must be above current skill")
    excluded: dict[int, str] = {}
    usable: list[tuple[Recipe, SkillBands, int]] = []
    for r in recipes:
        if known is not None and r.recipe_id not in known:
            excluded[r.recipe_id] = "not known by this character"
        elif r.recipe_id not in bands:
            excluded[r.recipe_id] = "skill thresholds (yellow/grey) unknown"
        elif craft_cost.get(r.recipe_id) is None:
            excluded[r.recipe_id] = "no trusted price for one or more reagents"
        else:
            net = craft_cost[r.recipe_id] - (credit or {}).get(r.recipe_id, 0)
            usable.append((r, bands[r.recipe_id], max(0, net)))
    steps: list[Step] = []
    shopping: dict[int, float] = {}
    total = 0.0
    for s in range(current, target):
        best = None
        for r, b, cost in usable:
            p = b.chance(s)
            if p <= 0:
                continue
            exp = cost / p
            if best is None or exp < best[0]:
                best = (exp, r, p, cost)
        if best is None:
            for st in steps:
                st.expected_crafts = round(st.expected_crafts, 1)
            return Plan(current, target, False, steps, None, {k: round(v, 1) for k, v in shopping.items()}, excluded,
                        [MODEL_NOTE, "no priced, known recipe gives skill-ups at this level"], blocked_at=s)
        exp, r, p, cost = best
        crafts = 1 / p
        total += exp
        if steps and steps[-1].recipe_id == r.recipe_id and steps[-1].skill_to == s:
            st = steps[-1]
            st.skill_to = s + 1
            st.expected_crafts += crafts
            st.expected_cost += round(exp)
        else:
            st = Step(s, s + 1, r.recipe_id, r.name, crafts, round(exp), cost)
            steps.append(st)
        for rg in r.reagents:
            st.reagents[rg.item_id] = st.reagents.get(rg.item_id, 0) + rg.quantity * crafts
            shopping[rg.item_id] = shopping.get(rg.item_id, 0) + rg.quantity * crafts
    for st in steps:
        st.expected_crafts = round(st.expected_crafts, 1)
    assumptions = [MODEL_NOTE, "costs are expected values; actual crafts vary with luck"]
    if credit:
        assumptions.append("output value recovered per craft is subtracted (sale not guaranteed)")
    return Plan(current, target, True, steps, round(total), {k: round(v, 1) for k, v in shopping.items()},
                excluded, assumptions)
