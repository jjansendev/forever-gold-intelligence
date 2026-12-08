"""Grounding: every figure in an answer must come from this turn's data.

Checked claims
- money        '12g 5s', '3,400c', '1.5k gold', '150/c', '37g/h' (gold per hour is money per hour): equal to a
               money-typed number in the tool results (display rounding allowed, GB-168).
- percentages  'ROI 72%', '-15%': a ratio in the data x 100 (roi 0.7165 -> 72%), a percentage-typed number, or a
               percentage the tools already wrote out in their text, within half a percentage point.
- quantities   'buy 450 units', '20x', 'x20', '12 stacks': a count-typed number in the data.
Not checked (no false positives): levels, skill points, day and hour counts, list numbering, and any number that
appears in the user's own question. The AH cut rates are facts of the game (fees.py) and always allowed.

Unmatched claims are flagged '[unverified]'; a suggestion (block) that relies on one is removed when most of the
answer survives (advisor._enforce_grounding).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..fees import CUT_RATES
from ..money import format_copper

# ── money ─────────────────────────────────────────────────────────────────────────────────────────────
_MONEY = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k\s*)?(/\s*)?(g|gold|s|silver|c|copper)\b", re.I)


@dataclass
class Amount:
    start: int
    end: int
    span: str
    copper: int
    per_unit: bool      # written like '150/c' -> a price per item


def find_amounts(text: str) -> list[Amount]:
    out = []
    i = 0
    while i < len(text):
        m = _MONEY.search(text, i)
        if not m:
            break
        # merge sequences like '12g 5s 3c'
        total, span_start, end, per_unit = 0.0, m.start(), m.end(), bool(m.group(3))
        cur: re.Match | None = m
        while cur:
            num = float(cur.group(1).replace(",", "")) * (1000 if cur.group(2) else 1)
            unit = cur.group(4).lower()[0]
            total += num * {"g": 10000, "s": 100, "c": 1}[unit]
            end = cur.end()
            nxt = _MONEY.match(text, end + (1 if end < len(text) and text[end] == " " else 0))
            cur = nxt if nxt and nxt.group(4).lower()[0] != unit else None
        out.append(Amount(span_start, end, text[span_start:end], int(round(total)), per_unit))
        i = end
    return out


def extract_amounts(text: str) -> list[tuple[str, int]]:
    return [(a.span, a.copper) for a in find_amounts(text)]


# GB-168: only money-typed fields ground an amount. A count, a day, a limit or an item id is not a price, and
# "1g" used to be "grounded" by any number from 1 to 19,999 in the tool results.
_MONEY_KEY = re.compile(r"(price|cost|value|profit|net|gross|cut|deposit|buy|sell|median|min|max|avg|mean|fee|income|"
                        r"expense|gold|copper|spend|budget|money|total|paid|proceeds|revenue|worth|floor|cheapest|"
                        r"ask|bid|unit|each|loss|lost|resale|entry|amount|balance|bankroll|capital|gph|earn|"
                        r"salvage|vendor|market|usual|reserve|allocated|invest|p10|gpd|_c$)", re.I)
_NOT_MONEY_KEY = re.compile(r"(_id$|^id$|_ids$|_at$|_ms$|_s$|_h$|day|count|qty|quantit|units|listing|share|pct|"
                            r"percent|roi|conf|rate|level|skill|rank|pairs|hours|age|limit|points|snapshot|"
                            r"version|ratio|prob|margin|_n$|^n$|score|weight|crafts|sold_per|stack|"
                            r"expir|index|evaluated|days|gpd_k)", re.I)
_RATIO_KEY = re.compile(r"(roi|margin|pct|percent|share|rate|ratio|prob|conf|chance|trend|change|vol|impact|"
                        r"discount|deviation|delivered|hit|skill|coverage|sold|drop|p$|_p_)", re.I)
_COUNT_KEY = re.compile(r"(units|qty|quantit|count|crafts|listed|listings|sessions|stack|available|^n$|_n$|"
                        r"total|need|held|sold|buyers|predictions|resolved|items|evaluated|max|bought)", re.I)


def _money_key(key: Any) -> bool:
    return isinstance(key, str) and bool(_MONEY_KEY.search(key)) and not _NOT_MONEY_KEY.search(key)


def _numbers(obj: Any, acc: set[int], key: Any = None) -> set[int]:
    """The money amounts in tool results: numbers under a money-typed key (a list inherits its key)."""
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        if _money_key(key):
            acc.add(int(round(obj)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _numbers(v, acc, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers(v, acc, key)
    return acc


def _matches(copper: int, n: int) -> bool:
    """An amount is grounded if it equals a tool amount (0.5% slack for 'k' abbreviations), or is that amount
    rounded for display to whole gold or whole silver, with the rounding no more than 10% of the value
    (GB-168: relative slack; '1g' no longer matches 1c..1g 99s 99c)."""
    if abs(copper - n) <= max(1, 0.005 * abs(n)):
        return True
    for step in (10000, 100):
        if copper % step == 0 and abs(n - copper) < step and abs(n - copper) <= 0.1 * abs(n):
            return True
    return False


def _grounded(copper: int, nums) -> bool:
    money = nums.money if isinstance(nums, Facts) else nums
    return any(_matches(copper, n) for n in money)


# ── percentages and quantities ───────────────────────────────────────────────────────────────────────
_PCT = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s*%")
_QTY = re.compile(r"(?<![\w.])(?:(\d[\d,]*)\s*(?:x\b|×)|(?:x|×)\s*(\d[\d,]*)\b|(\d[\d,]*)\s+(?:units?|items?|pieces?|"
                  r"stacks?|crafts?)\b)", re.I)


@dataclass(eq=False)
class Facts:
    """The numbers this turn's data can ground, by kind."""
    money: set[int] = field(default_factory=set)
    ratios: set[float] = field(default_factory=set)       # 0.72 -> '72%'
    pcts: set[float] = field(default_factory=set)         # already a percentage: 72 -> '72%'
    counts: set[int] = field(default_factory=set)
    allowed: set[float] = field(default_factory=set)      # numbers from the question
    check_other: bool = True                               # False: money only (a bare set of amounts)

    def __iter__(self):                                    # `for n in facts` / `x in facts` = the money amounts
        return iter(self.money)

    def __contains__(self, x) -> bool:
        return x in self.money

    def __len__(self) -> int:
        return len(self.money)

    def __eq__(self, other) -> bool:                       # facts == {..} compares the money amounts (old API)
        if isinstance(other, (set, frozenset)):
            return self.money == other
        if isinstance(other, Facts):
            return (self.money, self.ratios, self.pcts, self.counts) == (other.money, other.ratios, other.pcts, other.counts)
        return NotImplemented

    __hash__ = None  # type: ignore[assignment]


def _collect(obj: Any, f: Facts, key: Any = None) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        k = key if isinstance(key, str) else ""
        if _money_key(k):
            f.money.add(int(round(obj)))
            f.money.add(abs(int(round(obj))))            # a loss of 3s 17c is a profit of -317
        if _RATIO_KEY.search(k) or (isinstance(obj, float) and abs(obj) <= 10 and obj != int(obj)):
            f.ratios.add(float(obj))
        if re.search(r"pct|percent", k, re.I):
            f.pcts.add(float(obj))
        if isinstance(obj, int) or float(obj).is_integer():
            if _COUNT_KEY.search(k) or not _money_key(k):
                f.counts.add(int(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _collect(v, f, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect(v, f, key)
    elif isinstance(obj, str) and len(obj) < 4000:
        for m in _PCT.finditer(obj):                     # 'ROI 24%' in a tool's own explanation
            f.pcts.add(float(m.group(1)))
        for a in find_amounts(obj):                      # '8s 43c of materials each' in a tool's own text
            f.money.add(a.copper)
        for m in _QTY.finditer(obj):                     # 'Craft 4x ...' in a tool's own plan
            f.counts.add(int(next(g for g in m.groups() if g).replace(",", "")))


def tool_numbers(results: list[Any], question: str = "") -> Facts:
    f = Facts()
    for r in results:
        _collect(r, f)
    for rate in CUT_RATES.values():                      # the game's AH cuts (fees.py) are facts, not claims
        f.pcts.add(round(rate * 100, 2))
        f.ratios.add(rate)
    f.pcts.add(100.0)
    if question:
        for a in find_amounts(question):
            f.money.add(a.copper)
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", question):
            f.allowed.add(float(m.group(0).replace(",", "")))
    return f


def _as_facts(nums) -> Facts:
    if isinstance(nums, Facts):
        return nums
    return Facts(money={int(n) for n in nums}, check_other=False)


def _pct_ok(p: float, f: Facts) -> bool:
    if p in f.allowed:
        return True
    return any(abs(p - r * 100) <= 0.51 for r in f.ratios) or any(abs(p - x) <= 0.51 for x in f.pcts)


def _qty_ok(q: int, f: Facts) -> bool:
    return q in f.allowed or q in f.counts


@dataclass
class Claim:
    start: int
    end: int
    span: str
    kind: str              # money | pct | qty
    value: float
    per_unit: bool = False


def find_claims(text: str) -> list[Claim]:
    out = [Claim(a.start, a.end, a.span, "money", a.copper, a.per_unit) for a in find_amounts(text)]
    taken = [(c.start, c.end) for c in out]

    def free(s: int, e: int) -> bool:
        return all(e <= a or s >= b for a, b in taken)
    for m in _PCT.finditer(text):
        if free(m.start(), m.end()):
            out.append(Claim(m.start(), m.end(), m.group(0), "pct", float(m.group(1))))
    for m in _QTY.finditer(text):
        num = next(g for g in m.groups() if g)
        if free(m.start(), m.end()):
            out.append(Claim(m.start(), m.end(), m.group(0), "qty", int(num.replace(",", ""))))
    return sorted(out, key=lambda c: c.start)


def claim_ok(c: Claim, f: Facts) -> bool:
    if c.kind == "money":
        return _grounded(int(c.value), f)
    if not f.check_other:
        return True
    if c.kind == "pct":
        return _pct_ok(c.value, f)
    return _qty_ok(int(c.value), f)


def unverified_claims(text: str, nums) -> list[Claim]:
    f = _as_facts(nums)
    return [c for c in find_claims(text) if not claim_ok(c, f)]


def ground(text: str, tool_results: list[Any], question: str = "") -> tuple[str, list[str]]:
    f = tool_numbers(tool_results, question)
    unverified = [c.span for c in unverified_claims(text, f)]
    for span in sorted(set(unverified), key=len, reverse=True):
        text = text.replace(span, f"{span} [unverified]")
    return text, unverified


def render_amounts(text: str, nums) -> tuple[str, list[str]]:
    """Rewrite every money amount in one consistent style ('1s 50c each', '16g') and mark every claim (money,
    percentage, quantity) that isn't in the data with '[unverified]'."""
    f = _as_facts(nums)
    out, unverified, pos = [], [], 0
    for c in find_claims(text):
        if c.start < pos:
            continue
        out.append(text[pos:c.start])
        if c.kind == "money":
            shown = format_copper(int(c.value))
            if c.per_unit and not re.match(r"\s*(each|per|/|a piece|apiece)", text[c.end:c.end + 12], re.I):
                shown += " each"
        else:
            shown = c.span
        out.append(shown)
        if not claim_ok(c, f):
            out.append(" [unverified]")
            unverified.append(shown)
        pos = c.end
    out.append(text[pos:])
    return "".join(out), unverified


_SECTION_START = re.compile(r"^(#{1,6}\s|\*{0,2}\d+[.)]\s|\*\*[^*\n]{2,80}\*\*:?\s*$)")
_CONTINUATION = re.compile(r"^(\s|[-*•]\s|\*\*)")


def split_blocks(text: str) -> list[str]:
    """Split an answer into suggestions: numbered items / headings with everything under them,
    otherwise paragraphs."""
    blocks: list[list[str]] = []
    cur: list[str] = []
    in_section = blank = False
    for line in text.split("\n"):
        if _SECTION_START.match(line):
            if cur:
                blocks.append(cur)
            cur, in_section, blank = [line], True, False
            continue
        if not line.strip():
            blank = True
            cur.append(line)
            continue
        if blank and not (in_section and _CONTINUATION.match(line)):
            if any(x.strip() for x in cur):
                blocks.append(cur)
            cur, in_section = [], False
        blank = False
        cur.append(line)
    if cur:
        blocks.append(cur)
    return ["\n".join(b).strip("\n") for b in blocks if any(x.strip() for x in b)]


def prune_unverified(text: str, nums) -> tuple[str, int]:
    """Drop every suggestion (block) that contains a figure not found in the data."""
    f = _as_facts(nums)
    kept, removed = [], 0
    for b in split_blocks(text):
        if unverified_claims(b, f):
            removed += 1
        else:
            kept.append(b)
    return "\n\n".join(kept), removed


# ── trust words (P3-03, GI-109 part) ───────────────────────────────────────
BASIS_WORDS = {"live": "live scan", "last_seen": "last price seen", "median": "median", "vendor": "vendor price",
               "user": "your cost", "crafted": "crafted cost", "sessions": "your recorded sessions", "none": "no price"}
FLAG_WORDS = {"stale": "stale: not the current AH price", "diverging": "last seen and median disagree",
              "thin": "few listings", "lone_high": "only a few listed", "provisional": "short history",
              "falling": "falling market", "short_depth": "not enough listed", "not_listed": "not listed now",
              "no_price": "part unpriced", "estimate": "estimate", "rough": "rough data",
              "theoretical": "theoretical: no demand evidence"}


def conf_level(c: float | None) -> str:
    return "unrated" if c is None else "high" if c >= 0.7 else "medium" if c >= 0.4 else "low"


def age_words(age_s: float | None) -> str:
    if age_s is None:
        return "data age unknown"
    h = max(0.0, float(age_s)) / 3600
    return f"data {h * 60:.0f} min old" if h < 2 else f"data {h:.1f} h old" if h < 48 else f"data {h / 24:.0f} days old"


def trust_words(r: dict, now: int, ts_key: str = "data_as_of") -> str:
    """'confidence 0.62 (medium), data 40 min old, from the live scan; flags: stale' for one row: the shared
    trust fields (conf/age/basis/flags, market/quote.py), falling back to confidence / a timestamp."""
    c = r.get("conf", r.get("confidence"))
    c = None if c is None or isinstance(c, (dict, str)) else float(c)
    a = r.get("age_s") if isinstance(r.get("age_s"), (int, float)) else r.get("age")
    if not isinstance(a, (int, float)) or isinstance(a, bool):
        a = None
    if a is None and r.get(ts_key):
        a = max(0, (now - int(r[ts_key])) // 1000)
    age = age_words(a)
    b = r.get("quote_basis") or r.get("trust_basis") or r.get("basis")
    bw = BASIS_WORDS.get(b) if isinstance(b, str) else None
    if b == "median" and isinstance(r.get("quote"), dict) and r["quote"].get("days"):
        bw = f"{r['quote']['days']}-day median"
    fl = [FLAG_WORDS[f] for f in (r.get("trust_flags") or r.get("flags") or []) if isinstance(f, str) and f in FLAG_WORDS]
    if r.get("stale") is True and FLAG_WORDS["stale"] not in fl:
        fl.append(FLAG_WORDS["stale"])
    if r.get("theoretical") and FLAG_WORDS["theoretical"] not in fl:
        fl.append(FLAG_WORDS["theoretical"])
    out = (f"confidence {c:.2f} ({conf_level(c)})" if c is not None else "confidence unrated") + f", {age}"
    if bw:
        out += f", from {'' if bw.startswith('your') else 'the '}{bw}"
    if fl:
        out += "; " + ", ".join(fl)
    return out
