"""AI gold-making advisor.

Design
- The model only sees data through read-only TOOLS backed by the platform's services. It is told
  never to state a price, profit or rate that is not in a tool result.
- A GROUNDING CHECK runs on every answer: money amounts (e.g. '12g 5s', '3,400c', '1.5k gold')
  are extracted and compared with every number in this turn's tool results. Unmatched amounts
  are flagged '[unverified]' and reported in `grounding.unverified`.
- Providers are pluggable (Anthropic Messages API, OpenAI-compatible chat completions). With no
  provider configured, a deterministic RULE-BASED mode answers common questions from the same tools.
- Conversation history is stored locally (advisor_message).
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from ..db.repository import now_ms
from ..flipping.engine import CapitalRules
from ..money import format_copper
from ..services import Services

PROFILES = {
    "low_risk": {"strategy": "conservative", "risk": "low"},
    "balanced": {"strategy": "balanced", "risk": "medium"},
    "high_risk": {"strategy": "aggressive", "risk": "high"},
    "max_profit": {"strategy": "aggressive", "risk": "high"},
    "minimal_time": {"strategy": "commodity", "risk": "medium"},
    "no_capital": {"strategy": "conservative", "risk": "low"},
}

SYSTEM_PROMPT = """You are the gold-making advisor inside the user's personal WoW: Forever economy tool.
Rules you must follow:
1. Use ONLY numbers that appear in the data you were given or in tool results from this turn. Never use
   prior knowledge for prices, drop rates, profits or recipes. If data is missing or stale, say so plainly.
   It is better to give two well-supported suggestions than five guesses.
2. For every recommendation give: what to do, why, expected investment, expected revenue, expected net
   profit, time commitment, market risk, data freshness (observed_at), and confidence.
3. Distinguish OBSERVED data (scans, recorded sessions) from ESTIMATES (projections, demand estimates).
4. Never claim a purchase, sale or transaction happened unless the ledger tool shows it.
5. Profits are estimates, never guarantees. Respect the character's level, faction, professions and capital.
6. A flip means buying an item below its usual price and reselling the SAME item; only suggest one when the
   flips data lists it. Crafting turns materials into a DIFFERENT item; farming gathers items for free.
7. Money in the data is in copper per single item (1g = 100s = 10000c). Write amounts as gold/silver/copper,
   e.g. 150 copper -> "1s 50c each", 160000 copper -> "16g". Never write forms like "150/c".
8. Every number you use has a confidence and an age in the data: `conf` (0-1; high >= 0.7, medium >= 0.4,
   low below), `age` (how old the data behind it is), `basis` (live scan, last seen, N-day median, vendor,
   recorded sessions) and `flags`. Say the confidence and the data age for EVERY number you quote, e.g.
   "profit 3g (estimate; confidence 0.62 medium, data 40 min old)". A row flagged stale or diverging is not
   the current AH price: say so and never call it "AH now". Farming gold per hour is an ESTIMATE from your
   recorded sessions with the loot valued at today's prices; only `realized_gph` is what actually came in.
Keep answers short and plain (under about 150 words unless the user asks for detail); use simple
bullet lists, no tables. Quote amounts exactly as they appear in the data rather than working out new totals."""


# ── tools ──────────────────────────────────────────────────────────────────
@dataclass
class Tool:
    name: str
    description: str
    params: dict
    fn: Callable[..., Any]


def build_tools(svc: Services, market_id: str | None, character_id: int | None, profile: str) -> dict[str, Tool]:
    prof = PROFILES.get(profile, PROFILES["balanced"])
    m = market_id or svc.default_market()

    def need_market():
        if not m:
            raise ValueError("no market data imported yet")
        return m

    def get_item_market(item: str):
        mk = need_market()
        key = item if item.replace("|", "").replace(":", "").isalnum() and item.split("|")[0].isdigit() else None
        if key is None:
            hits = svc.search_items(mk, item, limit=5)
            if not hits:
                return {"found": False, "query": item}
            key = hits[0]["item_key"]
        d = svc.item_detail(mk, key, days=30)
        a = d["analysis"]
        slimq = lambda q: {k: q.get(k) for k in ("value", "basis", "label", "confidence", "age_s", "flags")} if q else None
        return {"buy_quote": slimq(d.get("buy_quote")), "sell_quote": slimq(d.get("sell_quote")),
                "item_key": key, "name": a["name"], "market_value": a["market_value"], "live": a["live"],
                "observed_at": a["observed_at"], "source": a["source"], "median_30d": a["hist_median_30d"],
                "avg_30d": a["hist_avg_30d"], "days_of_history": a["days_of_history"], "trends": a["trends"],
                "volatility_30d": a["volatility_30d"], "units_listed": a["units"],
                "demand_estimate": a["demand"], "flags": a["flags"], "signal": d["signal"],
                "confidence": a["confidence"]}

    def list_flips(strategy: str | None = None, limit: int = 5):
        f = svc.flips(need_market(), strategy or prof["strategy"])
        return {"strategy": f["strategy"]["name"], "opportunities": f["opportunities"][:limit],
                "evaluated": f["evaluated"], "fees": f["fees"]}

    def list_crafts(limit: int = 5):
        c = svc.crafting(need_market(), character_id=character_id)
        slim = lambda r: {k: r[k] for k in ("recipe_id", "name", "profession", "material_cost", "net_revenue",
                                            "profit", "roi", "data_as_of", "confidence", "assumptions",
                                            "est_days_to_sell", "basis", "age", "flags", "conf")
                                 if k in r}
        return {"best": [slim(r) for r in c["best_immediate"][:limit]],
                "unprofitable_count": len(c["unprofitable"]), "incomplete_count": len(c["incomplete"]),
                "undervalued_materials": c["undervalued_materials"][:limit],
                "recipes_considered": c["recipes_considered"], "item_names": c["item_names"]}

    def list_farms(limit: int = 5):
        f = svc.farming(need_market())
        return {"top": f["rankings"]["highest_gph"][:limit], "note": f["rankings"]["note"],
                "sessions_recorded": len(f["sessions"]),
                "basis": "estimate: recorded sessions, loot valued at today's prices after the AH cut; "
                         "realized_gph = coin + your matched AH sales - consumables (actual)"}

    def list_cross_ah_flips(limit: int = 5):
        d = svc.cross_ah(need_market())
        return {"houses": d["pairs"], "opportunities": d["opportunities"][:limit], "evaluated": d["evaluated"],
                "skipped_reasons": d["rejection_reasons"], "cut_rate": d["fees"]["cut_rate"]}

    def list_gold_guides(topic: str | None = None, limit: int = 6):
        d = svc.guides(m, category=topic or None)
        return {"guides": [{k: g.get(k) for k in ("guide_id", "title", "creator", "category", "level_min", "level_max",
                                                  "status", "claimed_gph", "claim_note", "summary", "url")}
                           for g in d["guides"][:limit]],
                "note": "summaries are Gold Intel's paraphrase; gold/hour figures are the creators' claims, not verified"}

    def get_character():
        if not character_id:
            return {"selected": False, "characters": [{"id": c["character_id"], "name": c["name"], "level": c["level"]}
                                                      for c in svc.repo.characters()]}
        c = next((x for x in svc.characters() if x["character_id"] == character_id), None)
        if not c:
            return {"selected": False}
        return {k: c[k] for k in ("character_id", "name", "level", "faction", "class", "gold", "gold_observed_at",
                                  "professions", "known_recipes", "sessions", "income_30d")}

    def ledger_summary(days: int = 7):
        l = svc.ledger(days, character_id)
        return {"range": l["range"], "balances": l["balances"], "farming_gph_observed_raw": l["farming_gph_observed_raw"]}

    def capital_plan(bankroll: int, reserve: int = 0):
        return svc.capital_plan(need_market(), prof["strategy"],
                                CapitalRules(bankroll=int(bankroll), reserve=int(reserve), risk_tolerance=prof["risk"]))

    return {t.name: t for t in (
        Tool("get_item_market", "Current and historical market data plus signal for one item (name or item key).",
             {"item": {"type": "string"}}, get_item_market),
        Tool("list_flips", "Flipping opportunities after AH fees for a strategy.",
             {"strategy": {"type": "string", "enum": ["conservative", "balanced", "aggressive",
                                                      "commodity", "rare", "long_term"]},
              "limit": {"type": "integer"}}, list_flips),
        Tool("list_cross_ah_flips", "Items to buy at the neutral auction house and sell at the faction house, "
             "or the reverse, after the 5%/15% cuts. Includes how old each house's scan is.",
             {"limit": {"type": "integer"}}, list_cross_ah_flips),
        Tool("list_gold_guides", "Gold-making guides by WoW Forever creators (curated + followed YouTube channels). "
             "Claims are the creators', not verified; status 'exploit_banned' means avoid.",
             {"topic": {"type": "string", "enum": ["farming", "dungeon", "gathering", "fishing", "crafting", "flipping",
                                                   "auction_house", "vendor_flip", "strategy", "warning"]},
              "limit": {"type": "integer"}}, list_gold_guides),
        Tool("list_crafts", "Most profitable crafts for the selected character, undervalued materials.",
             {"limit": {"type": "integer"}}, list_crafts),
        Tool("list_farms", "Farming zones ranked by gold per hour from your recorded sessions: an ESTIMATE (loot "
             "valued at today's prices, after the AH cut); realized_gph is what actually came in.",
             {"limit": {"type": "integer"}}, list_farms),
        Tool("get_character", "Selected character: level, faction, gold, professions.", {}, get_character),
        Tool("ledger_summary", "Income, expenses and balances over N days (observed transactions).",
             {"days": {"type": "integer"}}, ledger_summary),
        Tool("capital_plan", "Allocate a bankroll (copper) across current flips with risk caps.",
             {"bankroll": {"type": "integer"}, "reserve": {"type": "integer"}}, capital_plan),
    )}


# ── providers ──────────────────────────────────────────────────────────────
@dataclass
class ModelTurn:
    text: str
    tool_calls: list[dict] = field(default_factory=list)   # [{"id","name","input"}]


class Provider(Protocol):
    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn: ...


# ── grounding ──────────────────────────────────────────────────────────────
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
        total, span_start, end, per_unit = 0, m.start(), m.end(), bool(m.group(3))
        cur = m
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
                        r"salvage|vendor|market|usual|reserve|allocated|invest|_c$)", re.I)
_NOT_MONEY_KEY = re.compile(r"(_id$|^id$|_ids$|_at$|_ms$|_s$|_h$|day|count|qty|quantit|units|listing|share|pct|"
                            r"percent|roi|conf|rate|level|skill|rank|pairs|hours|age|limit|points|snapshot|"
                            r"version|ratio|prob|margin|_n$|^n$|score|weight|crafts|sold_per|stack|"
                            r"expir|index|evaluated|days)", re.I)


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


def ground(text: str, tool_results: list[Any]) -> tuple[str, list[str]]:
    nums: set[int] = set()
    for r in tool_results:
        _numbers(r, nums)
    unverified = [span for span, copper in extract_amounts(text) if not any(_matches(copper, n) for n in nums)]
    for span in sorted(set(unverified), key=len, reverse=True):
        text = text.replace(span, f"{span} [unverified]")
    return text, unverified


def _grounded(copper: int, nums: set[int]) -> bool:
    return any(_matches(copper, n) for n in nums)


def tool_numbers(results: list[Any]) -> set[int]:
    nums: set[int] = set()
    for r in results:
        _numbers(r, nums)
    return nums


def render_amounts(text: str, nums: set[int]) -> tuple[str, list[str]]:
    """Rewrite every money amount in one consistent style ('1s 50c each', '16g') and mark the ones
    that aren't in the data with '[unverified]'."""
    out, unverified, pos = [], [], 0
    for a in find_amounts(text):
        out.append(text[pos:a.start])
        shown = format_copper(a.copper)
        if a.per_unit and not re.match(r"\s*(each|per|/|a piece|apiece)", text[a.end:a.end + 12], re.I):
            shown += " each"
        out.append(shown)
        if not _grounded(a.copper, nums):
            out.append(" [unverified]")
            unverified.append(shown)
        pos = a.end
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


def prune_unverified(text: str, nums: set[int]) -> tuple[str, int]:
    """Drop every suggestion (block) that contains an amount not found in the data."""
    kept, removed = [], 0
    for b in split_blocks(text):
        if any(not _grounded(a.copper, nums) for a in find_amounts(b)):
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


def trust_words(r: dict, now: int, ts_key: str = "data_as_of") -> str:
    """'confidence 0.62 (medium), data 40 min old, from the live scan; flags: stale' for one row: the shared
    trust fields (conf/age/basis/flags, market/quote.py), falling back to confidence / a timestamp."""
    c = r.get("conf", r.get("confidence"))
    c = None if c is None else float(c)
    a = r.get("age")
    if a is None and r.get(ts_key):
        a = max(0, (now - int(r[ts_key])) // 1000)
    if a is None:
        age = "data age unknown"
    else:
        h = a / 3600
        age = (f"data {a / 60:.0f} min old" if h < 2 else f"data {h:.1f} h old" if h < 48 else f"data {h / 24:.0f} days old")
    b = r.get("quote_basis") or r.get("trust_basis") or r.get("basis")
    bw = BASIS_WORDS.get(b) if isinstance(b, str) else None
    if b == "median" and isinstance(r.get("quote"), dict) and r["quote"].get("days"):
        bw = f"{r['quote']['days']}-day median"
    fl = [FLAG_WORDS[f] for f in (r.get("trust_flags") or r.get("flags") or []) if isinstance(f, str) and f in FLAG_WORDS]
    if r.get("theoretical") and FLAG_WORDS["theoretical"] not in fl:
        fl.append(FLAG_WORDS["theoretical"])
    out = (f"confidence {c:.2f} ({conf_level(c)})" if c is not None else "confidence unrated") + f", {age}"
    if bw:
        out += f", from the {bw}"
    if fl:
        out += "; " + ", ".join(fl)
    return out


# ── advisor ────────────────────────────────────────────────────────────────
class Advisor:
    MAX_TOOL_ROUNDS = 5
    DATA_CHARS = 8_000           # ~2k tokens: a local model reads all of it before answering

    def __init__(self, svc: Services, provider: Provider | None = None, write_lock=None) -> None:
        # write_lock (the API's): held only around the message INSERTs, never across a model call (GI-018)
        self.svc, self.provider, self.write_lock = svc, provider, write_lock

    _conv_locks: dict = {}
    _conv_locks_guard = threading.Lock()

    @classmethod
    def _conversation_lock(cls, conv: str):
        """One question at a time per conversation (keeps its messages in order); other conversations
        and every other save carry on meanwhile."""
        with cls._conv_locks_guard:
            lk = cls._conv_locks.get(conv)
            if lk is None:
                if len(cls._conv_locks) > 200:            # bounded: drop idle ones
                    for k in [k for k, v in cls._conv_locks.items() if not v.locked()][:100]:
                        cls._conv_locks.pop(k, None)
                lk = cls._conv_locks[conv] = threading.Lock()
            return lk

    LIST_ROWS = 10               # the model reads the top rows; the rest only cost prompt time

    def _data(self, obj: Any) -> str:
        """Data for the model, packed: no empty fields, rounded decimals, ages instead of raw
        timestamps, the top rows of each list. A local model reads every token of the prompt before it
        answers, so this is most of what an answer costs (copper amounts stay exact for grounding)."""
        now = self.svc.clock()

        def age(ms: int) -> str:
            h = (now - ms) / 3_600_000
            return f"{h * 60:.0f} min ago" if 0 <= h < 2 else f"{h:.1f} h ago" if 0 <= h < 48 else f"{h / 24:.0f} days ago"

        def age_s_words(sec: float) -> str:
            return age(now - int(sec) * 1000)

        def pack(o: Any, key: str = "") -> Any:
            if key in ("age", "age_s") and isinstance(o, (int, float)) and not isinstance(o, bool):
                return age_s_words(o)                 # seconds since the data was observed (trust fields)
            if key in ("quote", "sell_quote", "buy_quote") and isinstance(o, dict):
                o = {k: o.get(k) for k in ("value", "basis", "label", "confidence", "age_s", "flags", "notes")}
            if key == "parts":
                return None                           # the confidence's factors: noise for the model
            if isinstance(o, dict):
                out = {}
                for k, v in o.items():
                    pv = pack(v, str(k))
                    if pv is None or pv == "" or pv == [] or pv == {}:
                        continue
                    out[k] = pv
                return out
            if isinstance(o, (list, tuple)):
                return [pack(v, key) for v in list(o)[:self.LIST_ROWS]]
            if isinstance(o, bool):
                return o
            if isinstance(o, int) and 1_400_000_000_000 < o < 2_500_000_000_000:
                return age(o)        # a millisecond timestamp (no price comes near 140 million gold)
            if isinstance(o, float):
                return round(o, 2) if abs(o) < 1000 else round(o)
            return o
        return json.dumps(pack(obj), separators=(",", ":"), default=str)[:self.DATA_CHARS]

    def _save(self, conv: str, role: str, content: str, tool_json: Any = None) -> None:
        def write() -> None:
            self.svc.repo.conn.execute(
                "INSERT INTO advisor_message (conversation_id, role, content, tool_json, created_at) VALUES (?,?,?,?,?)",
                (conv, role, content, json.dumps(tool_json, default=str) if tool_json is not None else None, now_ms()))
            self.svc.repo.commit()
        if self.write_lock is None:
            write()
            return
        from ..userwrite import user_write
        user_write(self.svc.repo, write, what="advisor message", lock=self.write_lock)

    def history(self, conv: str) -> list[dict]:
        return self.svc.repo.query("SELECT role, content, tool_json, created_at FROM advisor_message "
                                   "WHERE conversation_id=? ORDER BY msg_id", (conv,))

    def ask(self, question: str, *, conversation_id: str | None = None, character_id: int | None = None,
            market_id: str | None = None, profile: str = "balanced") -> dict:
        conv = conversation_id or uuid.uuid4().hex
        question = question.strip()[:2000]
        if not question:
            raise ValueError("empty question")
        with self._conversation_lock(conv):
            return self._ask(question, conv, character_id, market_id, profile)

    def _ask(self, question: str, conv: str, character_id: int | None, market_id: str | None, profile: str) -> dict:
        self._save(conv, "user", question)
        tools = build_tools(self.svc, market_id, character_id, profile)
        results: list[Any] = []
        calls_made: list[dict] = []
        removed, repaired = 0, False
        if self.provider is None:
            text = self._rule_based(question, tools, results, calls_made, profile)
            mode = "rule_based"
        else:
            from ..sources.http import HttpError
            from .providers import ToolsUnsupported
            # Gold Intel fetches the data the question obviously needs up front, so even a small model
            # starts from real numbers; it can still call tools for anything else.
            draft = self._rule_based(question, tools, results, calls_made, profile)
            try:
                if getattr(self.provider, "supports_tools", True):
                    try:
                        text = self._llm(question, conv, tools, results, calls_made)
                        mode = "llm"
                    except ToolsUnsupported:
                        self.provider.supports_tools = False
                        text, mode = self._context_mode(question, results, draft)
                else:
                    text, mode = self._context_mode(question, results, draft)
                text, removed, repaired = self._enforce_grounding(question, text, results, draft)
            except (HttpError, OSError, ValueError, KeyError) as e:
                # model unreachable or returned something unusable: answer from the data directly
                results.clear(); calls_made.clear()
                reason = "isn't running or reachable" if isinstance(e, OSError) else f"returned an error ({e})"
                text = (f"(The AI model {reason}, so this answer comes straight from your data.)\n"
                        + self._rule_based(question, tools, results, calls_made, profile))
                mode = "rule_based_fallback"
        text, unverified = render_amounts(text, tool_numbers(results))
        self._save(conv, "assistant", text, {"tool_calls": calls_made, "unverified": unverified,
                                             "removed_suggestions": removed})
        return {"conversation_id": conv, "answer": text, "mode": mode, "tool_calls": calls_made,
                "grounding": {"checked": True, "unverified": unverified, "removed_suggestions": removed,
                              "repaired": repaired}}

    def _enforce_grounding(self, question: str, text: str, results: list[Any], draft: str) -> tuple[str, int, bool]:
        """If the model used amounts that aren't in the data: drop those suggestions when most of the
        answer survives, otherwise answer from the data directly (no second model round)."""
        nums = tool_numbers(results)
        bad = [a.span for a in find_amounts(text) if not _grounded(a.copper, nums)]
        if not bad:
            return text, 0, False
        # A rewrite is a whole second answer from the model (about a minute on a local 14B model). When
        # dropping the few unsupported suggestions still leaves most of the answer, do just that.
        kept, removed = prune_unverified(text, nums)
        if len(kept.strip()) >= 0.6 * len(text.strip()) and len(kept.strip()) >= 80:
            kept += (f"\n\n(Removed {removed} suggestion{'s' if removed > 1 else ''} that relied on prices "
                     "not found in your data.)")
            return kept, removed, False
        # Too much of it relies on amounts that aren't in the data: answer from the data itself rather than
        # ask the model for a rewrite (a second full answer, ~a minute on a local model, that often still
        # misses: then you waited twice for the same data answer).
        return ("(The AI model's suggestions relied on prices that aren't in your data, "
                "so this answer comes straight from your data.)\n" + draft), removed, True

    def _call(self, tools, name, args, results, calls_made):
        if name not in tools:
            out = {"error": f"unknown tool {name}"}
        else:
            try:
                out = tools[name].fn(**(args or {}))
            except Exception as e:  # noqa: BLE001 - tool errors are returned to the model as data
                out = {"error": str(e)}
        results.append(out)
        calls_made.append({"name": name, "input": args})
        return out

    def _llm(self, question, conv, tools, results, calls_made) -> str:
        prior = [{"role": r["role"], "content": r["content"]} for r in self.history(conv)
                 if r["role"] in ("user", "assistant")][-10:]
        if prior and prior[-1]["content"] == question:
            prior = prior[:-1]
        content = question
        if results:
            content += ("\n\nDATA ALREADY FETCHED FROM THE USER'S GOLD INTEL DATABASE (JSON; money in copper per item):\n"
                        + self._data(results)
                        + "\n\nUse the tools if you need anything else.")
        messages = prior + [{"role": "user", "content": content}]
        specs = [{"name": t.name, "description": t.description,
                  "input_schema": {"type": "object", "properties": t.params}} for t in tools.values()]
        for _ in range(self.MAX_TOOL_ROUNDS):
            turn = self.provider.complete(SYSTEM_PROMPT, messages, specs)
            if not turn.tool_calls:
                return turn.text
            messages.append({"role": "assistant", "content": turn.text, "tool_calls": turn.tool_calls})
            for tc in turn.tool_calls:
                out = self._call(tools, tc["name"], tc.get("input"), results, calls_made)
                messages.append({"role": "tool", "tool_call_id": tc["id"], "name": tc["name"],
                                 "content": self._data(out)})
        return "I could not finish the analysis within the tool-call limit. Please narrow the question."

    def _context_mode(self, question, results, draft) -> tuple[str, str]:
        """For models without tool calling: Gold Intel fetched the data (same routing as the
        rule-based advisor); the model writes the answer from that data only."""
        data = self._data(results)
        prompt = (f"{question}\n\nDATA FROM THE USER'S GOLD INTEL DATABASE (JSON; money in copper per item):\n{data}\n\n"
                  "Answer using only this data. If it doesn't contain what's needed, say so.")
        try:
            turn = self.provider.complete(SYSTEM_PROMPT, [{"role": "user", "content": prompt}], [])
            return (turn.text or draft), "llm_context"
        except Exception:  # noqa: BLE001 - fall back to the deterministic answer
            return draft, "rule_based"

    # deterministic fallback -------------------------------------------------
    def _rule_based(self, q: str, tools, results, calls, profile) -> str:
        ql = q.lower()
        lines: list[str] = []

        def trust(r, ts_key="data_as_of"):
            # data times are the newest raw observation, never in the future (market/quote.py, GI-002);
            # trust_words clamps ages at 0 so a clock skew can't print "-53 min ago"
            return trust_words(r, self.svc.clock(), ts_key)

        if any(w in ql for w in ("flip", "undervalued", "buy", "invest", "stockpile", "turn", "low-risk", "low risk")):
            m = re.search(r"(\d[\d,]*)\s*(g|gold)", ql)
            if m and ("turn" in ql or "invest" in ql):
                bank = int(m.group(1).replace(",", "")) * 10000
                cp = self._call(tools, "capital_plan", {"bankroll": bank}, results, calls)
                if isinstance(cp, dict) and cp.get("allocations"):
                    lines.append(f"Capital plan ({cp['strategy']}): investable {format_copper(cp['summary']['investable'])},"
                                 f" expected profit {format_copper(cp['summary']['expected_profit'])} (estimate).")
                    for a in cp["allocations"][:5]:
                        lines.append(f"- {a['item_key']}: buy {a['units']} for {format_copper(a['cost'])}, expected"
                                     f" profit {format_copper(a['expected_profit'])} (estimate), risk {a['risk']}, "
                                     f"{trust(a)}")
            f = self._call(tools, "list_flips", {"limit": 5}, results, calls)
            opps = f.get("opportunities") if isinstance(f, dict) else None
            if opps:
                lines.append(f"Top flips ({f['strategy']} strategy, after the AH cut):")
                for o in opps:
                    lines.append(f"- {o.get('name') or o['item_key']}: buy {o['units_available']} at or below "
                                 f"{format_copper(o['buy_below'])} (cost {format_copper(o['acquisition_cost'])}), "
                                 f"expected net {format_copper(o['expected_net_profit'])} (estimate), ROI {o['roi']:.0%}, "
                                 f"risk {o['risk']}, {trust(o)}.")
            else:
                lines.append("No flips pass the current strategy's filters with the data I have"
                             + (f" ({f['error']})." if isinstance(f, dict) and f.get("error") else "."))
        if any(w in ql for w in ("craft", "profession", "recipe", "material")):
            c = self._call(tools, "list_crafts", {"limit": 5}, results, calls)
            best = c.get("best") if isinstance(c, dict) else None
            if best:
                lines.append("Most profitable crafts right now (estimates):")
                for r in best:
                    lines.append(f"- {r['name']} ({r['profession']}): materials {format_copper(r['material_cost'])}, "
                                 f"net revenue {format_copper(r['net_revenue'])}, profit {format_copper(r['profit'])}, "
                                 f"{trust(r)}.")
            else:
                lines.append("I have no profitable, fully priced recipes. Open your profession windows in game so the "
                             "addon records your recipes, and scan the Auction House.")
        if any(w in ql for w in ("farm", "gold per hour", "gph", "level")):
            fm = self._call(tools, "list_farms", {"limit": 5}, results, calls)
            top = fm.get("top") if isinstance(fm, dict) else None
            if top:
                lines.append("Best farms from your recorded sessions (estimates: loot valued at today's prices):")
                for z in top:
                    real = (f"; actually came in {format_copper(z['realized_gph'])}/h"
                            if z.get("realized_gph") is not None else "; no sales matched yet")
                    lines.append(f"- {z['zone']}: median {format_copper(z['median_net_gph'])}/h net (estimate) over "
                                 f"{z['sessions']} session(s), {z['hours']} h recorded{real}; {trust(z)}.")
            else:
                lines.append("No farming sessions recorded yet, so I can't rank farms from real data. Use /gi start and "
                             "/gi stop in game to record sessions.")
        if not lines:
            self._call(tools, "get_character", {}, results, calls)       # grounds the answer's numbers
            led = self._call(tools, "ledger_summary", {"days": 7}, results, calls)
            lines.append("I answer from your imported data. Ask about flips, crafts, farming, or a capital plan.")
            if isinstance(led, dict) and "range" in led:
                lines.append(f"Last 7 days (observed): income {format_copper(led['range']['income'])}, "
                             f"expenses {format_copper(led['range']['expense'])}, net {format_copper(led['range']['net'])}.")
        lines.append("All profit figures are estimates based on recorded market data, not guarantees.")
        return "\n".join(lines)
