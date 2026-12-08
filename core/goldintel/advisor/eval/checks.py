"""The evaluation's own number check, independent of the advisor's grounding code (so a change to the grounding
cannot make its own measurement look better): every money amount, percentage and gold-per-hour figure in an
answer must be traceable to a number in this turn's tool results or in the question.

Lenient on purpose about WHICH field a number comes from (any numeric value in the results counts) and about
display rounding; strict about invented numbers."""
from __future__ import annotations

import re
from typing import Any

_MONEY = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k\s*)?(/\s*)?(g|gold|s|silver|c|copper)\b", re.I)
_PCT = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*%")
AGE_RE = re.compile(r"(\d+(?:\.\d+)?\s*(min|minutes?|h|hours?|days?)\s*(old|ago))|stale|age unknown|"
                    r"data age|observed|not the current", re.I)


def money_amounts(text: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    i = 0
    while True:
        m = _MONEY.search(text, i)
        if not m:
            return out
        total, start, end = 0.0, m.start(), m.end()
        cur: re.Match | None = m
        while cur:
            unit = cur.group(4).lower()[0]
            total += float(cur.group(1).replace(",", "")) * (1000 if cur.group(2) else 1) * {"g": 10000, "s": 100, "c": 1}[unit]
            end = cur.end()
            nxt = _MONEY.match(text, end + (1 if end < len(text) and text[end] == " " else 0))
            cur = nxt if nxt and nxt.group(4).lower()[0] != unit else None
        out.append((text[start:end], int(round(total))))
        i = end


def percentages(text: str) -> list[tuple[str, float]]:
    return [(m.group(0), float(m.group(1))) for m in _PCT.finditer(text)]


def numbers_in(obj: Any, acc: set[float] | None = None) -> set[float]:
    acc = set() if acc is None else acc
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        acc.add(float(obj))
        acc.add(abs(float(obj)))                  # "a loss of 3s 17c" = profit -317
    elif isinstance(obj, dict):
        for v in obj.values():
            numbers_in(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            numbers_in(v, acc)
    elif isinstance(obj, str):
        for m in money_amounts(obj):          # amounts already written out in a tool's text ("8s 43c")
            acc.add(float(m[1]))
    return acc


def _money_ok(c: int, nums: set[float]) -> bool:
    for n in nums:
        if abs(c - n) <= max(1, 0.005 * abs(n)):
            return True
        for step in (10000, 100):
            if c % step == 0 and abs(n - c) < step and abs(n - c) <= 0.1 * abs(n):
                return True
    return False


def _pct_ok(p: float, nums: set[float]) -> bool:
    return any(abs(p / 100 - n) <= 0.006 or abs(p - n) <= 0.51 or abs(p - n * 100) <= 0.6 for n in nums)


def untraceable(answer: str, results: list[Any], question: str = "") -> tuple[int, list[str]]:
    """(numbers checked, the ones not found in the results or the question)."""
    nums = numbers_in(results)
    qnums = {float(c) for _, c in money_amounts(question)} | {p for _, p in percentages(question)}
    checked, bad = 0, []
    for span, c in money_amounts(answer):
        checked += 1
        if c not in qnums and not _money_ok(c, nums):
            bad.append(span)
    for span, p in percentages(answer):
        checked += 1
        if p not in qnums and not _pct_ok(p, nums):
            bad.append(span)
    return checked, bad
