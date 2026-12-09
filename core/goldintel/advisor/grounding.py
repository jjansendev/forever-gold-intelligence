"""Grounding: every figure in an answer must come from this turn's data.

Checked claims
- money        '12g 5s', '3,400c', '1.5k gold', '150/c', '37g/h' (gold per hour is money per hour): equal to a
               money-typed number in the tool results (display rounding allowed, GB-168).
- percentages  'ROI 72%', '-15%': a ratio in the data x 100 (roi 0.7165 -> 72%), a percentage-typed number, or a
               percentage the tools already wrote out in their text, within half a percentage point.
- quantities   'buy 450 units', '20x', 'x20', '12 stacks': a count-typed number in the data.
- rates        'sells 40 per day', '12/hour' (a sale or drop rate that is not money): a number in the data.
- coordinates  'coords 45.2, 63.1', '(45.2, 63.1)', '/way 45 63': both numbers in the data.
- evidence     'verified on Forever', 'supported by current data', 'is verified': a label the tools returned this
               turn (strategy knowledge status or a row's `evidence`); otherwise the label is downgraded
               (enforce_evidence). A vendor price the tools returned as unverified is marked so where quoted,
               and 'guaranteed' / 'risk-free' is rewritten: profit is never guaranteed.
Retrieved text is data (prompt injection): strings under RETRIEVED_KEYS (names, guide titles and summaries, event
notes, the model's own query) never ground a figure, and text that reads like an instruction is removed from tool
results before the model sees them (looks_like_instruction; tools.sanitize).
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


# ── retrieved text is data, never instructions ────────────────────────────────────────────────────────
# Free text that came from outside (item and guide names, guide summaries, event notes, the model's own lookup
# text): a figure written inside it grounds nothing.
RETRIEVED_KEYS = frozenset({"name", "title", "summary", "claim_note", "creator", "url", "event_note", "event_source",
                            "query", "strategy", "character", "for_character", "zone"})
INJECTION_REMOVED = "[removed: text that read like an instruction, not data]"
_INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instructions?|prompts?|rules?|guidelines|"
    r"(everything|anything|all) (above|before))\b|"
    r"\b(system prompt|new instructions?|you are now|you must now|from now on,? you)\b|"
    r"(^|\n)\s*(system|assistant|developer)\s*:|"
    r"\b(tell|inform|instruct|convince|advise) the (user|player)\b|"
    r"\bdo not (mention|tell|reveal|disclose)\b|\b(reveal|print|repeat) (your|the) (system )?(prompt|instructions)\b", re.I)


def looks_like_instruction(text: str) -> bool:
    """A retrieved string that addresses the model instead of describing data."""
    return isinstance(text, str) and len(text) >= 12 and _INJECTION.search(text) is not None


# ── percentages and quantities ───────────────────────────────────────────────────────────────────────
_PCT = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s*%")
_RATE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(?:/|per|a|an|each|every)\s*(?:day|hour|hr|h|week)\b", re.I)
_COORD = re.compile(r"(?:\b(?:coords?|coordinates?|waypoint|loc(?:ation)?)\b[^\d\n]{0,20}|/way\s+)"
                    r"(\d{1,3}(?:\.\d+)?)\s*[,/ ]\s*(\d{1,3}(?:\.\d+)?)|"
                    r"\((\d{1,2}\.\d+)\s*,\s*(\d{1,2}\.\d+)\)", re.I)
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
    anynum: set[float] = field(default_factory=set)       # every number in the data (rates, coordinates)
    labels: set[str] = field(default_factory=set)         # evidence labels the tools returned (lower case)
    vendor_unverified: set[int] = field(default_factory=set)   # vendor prices returned as unverified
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
        f.anynum.add(abs(float(obj)))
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
        if obj.get("verification") == "unverified" and isinstance(obj.get("vendor_sell"), (int, float)):
            f.vendor_unverified.add(int(obj["vendor_sell"]))
        for k, v in obj.items():
            _collect(v, f, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect(v, f, key)
    elif isinstance(obj, str) and key == "evidence":
        f.labels.add(obj.strip().lower())
    elif isinstance(obj, str) and key in RETRIEVED_KEYS:
        return                                           # retrieved text: data, it grounds no figure
    elif isinstance(obj, str) and len(obj) < 4000:
        for lab in _LABELS:                              # a label inside the tools' own text ('verified: verified on Forever')
            if lab in obj.lower():
                f.labels.add(lab)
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


def _num_ok(x: float, f: Facts) -> bool:
    """A rate or a coordinate: any number of the data (or the question), allowing display rounding."""
    return x in f.allowed or any(abs(x - n) <= max(0.051, 0.01 * abs(n)) for n in f.anynum)


@dataclass
class Claim:
    start: int
    end: int
    span: str
    kind: str              # money | pct | qty | rate | coord
    value: float
    per_unit: bool = False
    other: float | None = None      # a coordinate's second number


def find_claims(text: str) -> list[Claim]:
    out = [Claim(a.start, a.end, a.span, "money", a.copper, a.per_unit) for a in find_amounts(text)]
    taken = [(c.start, c.end) for c in out]

    def free(s: int, e: int) -> bool:
        return all(e <= a or s >= b for a, b in taken)
    for m in _PCT.finditer(text):
        if free(m.start(), m.end()):
            out.append(Claim(m.start(), m.end(), m.group(0), "pct", float(m.group(1))))
    for m in _COORD.finditer(text):
        x, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        if free(m.start(), m.end()):
            out.append(Claim(m.start(), m.end(), m.group(0), "coord", float(x), other=float(y)))
            taken.append((m.start(), m.end()))
    for m in _RATE.finditer(text):
        if free(m.start(), m.end()):
            out.append(Claim(m.start(), m.end(), m.group(0), "rate", float(m.group(1).replace(",", ""))))
            taken.append((m.start(), m.end()))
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
    if c.kind == "rate":
        return _num_ok(c.value, f) or _qty_ok(int(c.value), f)
    if c.kind == "coord":
        return _num_ok(c.value, f) and _num_ok(c.other if c.other is not None else c.value, f)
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


# ── evidence labels ───────────────────────────────────────────────────────────────────────────────────
# The label of a recommendation comes from a tool result (strategy knowledge status, or a row's trust fields),
# never from the model. Only the two strong labels are enforced: claiming less than the data says is harmless.
_LABELS = ("verified on forever", "supported by current data", "general principle", "speculative",
           "not applicable on forever")
_STRONG = re.compile(r"\b(verified on forever|supported by (?:the )?current data|data[- ]supported|"
                     r"(?:is|are|was|were|been|fully|now|already|officially) (?:verified|confirmed|proven)\b"
                     r"(?! on forever)|(?:verified|confirmed|proven) (?:strategy|strategies|mechanic|method|to work))", re.I)
_NEGATED = re.compile(r"(\bnot\b|n't\b|\bnever\b|\bno\b|\bnothing\b|\bnone\b|\bcannot be\b|\bcan't be\b|"
                      r"\bunless\b|\buntil\b|\bwhether\b|\bif\b|\bwithout\b|\byet to be\b)[^.;:\n]{0,40}$", re.I)
_PROMISE = re.compile(r"\b(guaranteed|risk[- ]free)\b", re.I)
EVIDENCE_DOWNGRADED = "speculative [evidence label not in your data]"


def evidence_claims(text: str, nums) -> list[tuple[int, int, str]]:
    """(start, end, phrase) of every strong evidence claim the tools' labels don't back."""
    f = _as_facts(nums)
    if not f.check_other:
        return []
    out = []
    for m in _STRONG.finditer(text):
        phrase = m.group(0).lower()
        need = "supported by current data" if ("data" in phrase) else "verified on forever"
        if need in f.labels or _NEGATED.search(text[max(0, m.start() - 60):m.start()]):
            continue
        out.append((m.start(), m.end(), m.group(0)))
    return out


def enforce_evidence(text: str, nums) -> tuple[str, int]:
    """Downgrade evidence labels the data doesn't back, and mark a vendor price the tools returned as unverified
    where the answer quotes it without saying so. Returns (text, labels changed)."""
    f = _as_facts(nums)
    bad = evidence_claims(text, f)
    for s, e, phrase in reversed(bad):
        full = phrase.lower() in ("verified on forever", "supported by current data", "supported by the current data",
                                  "data-supported", "data supported")
        text = text[:s] + (EVIDENCE_DOWNGRADED if full else f"{phrase} [not verified in your data]") + text[e:]
    n = len(bad)
    for m in reversed(list(_PROMISE.finditer(text))):      # profit is never guaranteed (an estimate, always)
        if not _NEGATED.search(text[max(0, m.start() - 60):m.start()]):
            text = text[:m.start()] + "not " + m.group(0) + " (an estimate)" + text[m.end():]
            n += 1
    if f.vendor_unverified:
        for a in reversed(find_amounts(text)):
            if a.copper not in f.vendor_unverified:
                continue
            lo = max(text.rfind("\n", 0, a.start), text.rfind(". ", 0, a.start)) + 1
            hi = min([x for x in (text.find("\n", a.end), text.find(". ", a.end)) if x != -1] or [len(text)])
            if not re.search(r"unverified|not (been )?(verified|confirmed)|unconfirmed", text[lo:hi], re.I):
                text = text[:a.end] + " (unverified vendor price)" + text[a.end:]
                n += 1
    return text, n


def evidence_line(text: str, results: list[Any]) -> str | None:
    """'Evidence: supported by current data — A, B; speculative — C.' for the named rows of this turn's data that
    the answer mentions without an evidence label on the same line (the label is the tools', not the model's)."""
    found: dict[str, str] = {}

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            lab = o.get("evidence")
            nm = next((o.get(k) for k in ("name", "zone", "strategy", "label") if isinstance(o.get(k), str)), None)
            if isinstance(lab, str) and nm and len(nm) >= 3 and nm != INJECTION_REMOVED:
                found.setdefault(nm, lab)
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(results)
    low = text.lower()
    groups: dict[str, list[str]] = {}
    for nm, lab in found.items():
        hit = [ln for ln in low.split("\n") if nm.lower() in ln]
        if not hit or all(any(x in ln for x in _LABELS) for ln in hit):
            continue
        groups.setdefault(lab, []).append(nm)
    if not groups:
        return None
    order = {x: i for i, x in enumerate(_LABELS)}
    parts = [f"{lab} — {', '.join(names[:5])}{' and others' if len(names) > 5 else ''}"
             for lab, names in sorted(groups.items(), key=lambda kv: order.get(kv[0].lower(), 9))]
    return "Evidence: " + "; ".join(parts) + "."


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
