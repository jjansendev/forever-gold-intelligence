"""Profession skill bands and the skill-up chance model (the route planner is crafting/levelguide.py;
the old greedy `plan()` here was never called and was removed, GB-143).

Skill-up chance model (stated, not verified for Forever): the long-standing classic community
formula — orange 100%; between yellow and grey: chance = (grey - skill) / (grey - yellow);
grey 0%. Recipes without known yellow/grey thresholds are excluded *with a reason* rather than
guessed. With no one-time learn costs each skill point is an independent choice, so picking the
cheapest expected cost per point at every level is optimal for expected total cost. One-time recipe
costs break that (ENG-010): the levelling guide (levelguide.choose_learnables) compares route totals
with and without each recipe worth learning.
"""
from __future__ import annotations

from dataclasses import dataclass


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
