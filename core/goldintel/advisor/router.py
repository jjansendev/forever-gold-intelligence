"""The advisor's router and rule-based answers.

plan()     which tools a question needs (and with which arguments), before any model call: the data a question
           obviously needs is fetched up front, so even a small local model starts from real numbers.
compose()  the deterministic answer from those tool results (the advisor's answer with no model configured, its
           fallback when the model fails, and the draft the grounding falls back to).
Both are pure functions of the question, the tool results and the previous answer's recommendations (A9).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..money import format_copper
from .grounding import age_words, conf_level, trust_words

KIND_TOOL = {"flip": "list_flips", "cross": "list_cross_ah_flips", "craft": "list_crafts", "farm": "list_farms",
             "vendor": "list_vendor_flips", "swing": "list_swing_trades", "opportunity": "get_opportunities",
             "capital": "capital_plan", "recipe": "get_recipe", "item": "get_item_market"}
LISTABLE = {"flip", "cross", "craft", "farm", "vendor", "swing", "opportunity"}   # kinds whose tool takes a limit
STRATEGY_WORDS = {"flip": r"\bflip", "craft": r"\bcraft|\bprofession|\brecipe", "farm": r"\bfarm|\bgrind|\bgather",
                  "cross": r"\bneutral|\bfaction|\bcross", "vendor": r"\bvendor"}

_BANKROLL = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k)?\s*(g|gold)\b", re.I)
_CAPITAL_CUE = re.compile(r"\b(do with|invest|turn|have|got|spend|budget|what if|start with|use|put|bankroll)\b", re.I)
_SAFER = re.compile(r"\b(safer|safest|less risk|lower risk|least risky|less risky|more reliable)\b", re.I)
_CHEAPER = re.compile(r"\b(cheaper|alternative|less (gold|capital|money)|lower cost|costs? less|smaller)\b", re.I)
_COMPARE_THAT = re.compile(r"\bcompare (that|this|it|them|those)\b|\b(that|this|it) (vs\.?|versus|against)\b", re.I)
_PRONOUN = re.compile(r"\b(which one|that one|those|them|it|that)\b", re.I)
_ITEM_CUE = re.compile(r"\b(worth|price|prices|cost|value|sell for|sells for|how much|good buy|buy|sell|market|"
                       r"average|median|history|trend|volatil)\b", re.I)
_RECIPE_CUE = re.compile(r"\b(craft|crafting|make|recipe|profitable|materials?|reagents?|cost to)\b", re.I)
# questions the newer tools answer
_WITH_CHAR = re.compile(r"\b(?:with|on|for) my (\w+)\b|\bcan (?:my \w+|i) do (?:this|that|it|these|those)\b|"
                        r"\bam i (?:able|eligible|high enough)\b|\bcan i afford\b", re.I)
_CLASSES = ("mage", "warrior", "rogue", "priest", "hunter", "druid", "shaman", "paladin", "warlock")
_KNOWLEDGE = re.compile(r"\b(verified|unverified|proven|confirmed|legit|evidence|sources?)\b|\bknowledge base\b|"
                        r"\bdo(?:es)? .{2,40} (?:still |really |actually )?work\b|\bis .{2,40} (?:viable|real|a thing)\b|"
                        r"\bwhich strateg(?:y|ies)\b|\bdeposit (?:formula|rule|rules|cost|costs)\b|"
                        r"\bhow (?:is|are) (?:the |ah )?deposits?\b", re.I)
_NO_DATA = re.compile(r"\bdrop ?(?:rate|chance)s?\b|\brespawn|\bcoord(?:inate)?s?\b|\bspawn (?:rate|timer|point)s?\b", re.I)
_VENDOR_PRICE = re.compile(r"\bvendor(?:s|ed|ing)?\b", re.I)
_TIMING = re.compile(r"\bwhen\b|\bwhat (?:time|day|hour)\b|\bbest (?:time|day|hour)\b|\bwhich (?:day|hour)\b|\btiming\b", re.I)
_DEPTH = re.compile(r"\bdepth\b|\bhow deep\b|\bhow (?:many|much) (?:is|are) (?:listed|up|available|on the ah)\b|"
                    r"\bladder\b|\bwall\b|\bcost (?:me )?to buy \d+|\bbuy out\b|\blistings\b", re.I)
_SHORT = re.compile(r"\bshort(?:age|ages)?\b|\bscarce\b|\bsold out\b|\brunning (?:low|out)\b|\blow (?:on )?supply\b|"
                    r"\bout of stock\b", re.I)
_DIPS = re.compile(r"\bdips?\b|\bdipped\b|\bdipping\b|\bbelow (?:its|their|the) average\b|\bbargains?\b|\bon sale\b", re.I)
_DUMP = re.compile(r"\b(?:dump|dumps|dumped|dumping|unload|liquidate|sell off|get rid of|clear out)\b", re.I)
_FLOW = re.compile(r"\bsupply (?:is )?(?:building|draining|flow)\b|\bflood(?:ed|ing)?\b|\bsupply flow\b", re.I)
_STOCK = re.compile(r"\boverstock|\baged\b|\bstuck\b|\bstock health\b|\bdead stock\b|\bsitting on\b|\btoo much of\b", re.I)
_EVENTS = re.compile(r"\bevents?\b|\bupcoming\b|\bcoming up\b|\braids? (?:release|unlock|open)\w*\b|\bdarkmoon\b|"
                     r"\bwhat'?s coming\b|\bcalendar\b", re.I)
_DISENCHANT = re.compile(r"\bdisenchant|\bshards?\b", re.I)
_SHUFFLE = re.compile(r"\bshuffles?\b|\bconver(?:t|ting|sion|sions)\b|\bprospect", re.I)
_WATCHLIST = re.compile(r"\bwatch ?list\b|\bwatching\b|\bwatched items\b", re.I)
_ALERTS = re.compile(r"\balerts?\b|\bdeals?\b|\bnotif", re.I)
_GAPS = re.compile(r"\bmissing (?:in|from) my data\b|\bdata gaps?\b|\bwhat is missing\b|\bwhat'?s missing\b|"
                   r"\bwhat (?:data|info|information) (?:is|are|am i|do you|do i) (?:missing|need|lack)\w*\b|"
                   r"\bwhat should i (?:scan|record)\b|\bis my data complete\b", re.I)
# questions the 0.21 tools answer
_COOLDOWN = re.compile(r"\bcooldowns?\b|\btransmut", re.I)
_CATALOG = re.compile(r"\bcatalog(?:ue)?\b|\b(?:whole|entire|full) recipe (?:database|list)\b|\bevery recipe\b|"
                      r"\ball (?:the )?recipes\b|\brecipes? (?:i|we) (?:don'?t|do not) (?:know|have)\b|"
                      r"\bwhich recipes? (?:should i|to|could i) (?:learn|buy)\b", re.I)
_JUMPS = re.compile(r"\bsales?[- ]rate jumps?\b|\bdemand (?:jump|spike|surge)s?\b|\bselling faster\b|"
                    r"\bsales (?:jump|jumped|spik|surg)\w*\b|\bdemand (?:is )?(?:jump|spik|surg)\w*\b", re.I)
_PRICE_GAPS = re.compile(r"\bprice[- ]gaps?\b|\bgap layers?\b|\bcheap layers?\b|\bgaps? in the (?:price|listings)\b", re.I)
_BREAKS = re.compile(r"\bstructural breaks?\b|\bcrash(?:ed|ing|es)?\b|\bprice (?:collapse|crash)\w*\b|"
                     r"\bmarket (?:broke|collapsed)\b", re.I)
_BEST_ACTIONS = re.compile(r"\bbest actions?\b|\bwhat should i do (?:right )?now\b|\bbest (?:thing|move)s? (?:to do )?"
                           r"(?:right )?now\b|\brisk[- ]adjusted\b|\bstop (?:conditions?|loss)\b", re.I)
_EXPLAIN = re.compile(r"\bwhy (?:is|does|was) (?:the )?(?P<n>.+?) (?:rank\w*|first|on top|at the top|scor\w*|recommended|"
                      r"number one|#1)\b|\bexplain (?:the )?(?:score|ranking|rank|opportunity|row)(?: of| for)? (?P<m>.+?)\s*\??$", re.I)
_REALISED = re.compile(r"\breali[sz]ed\b|\bactually (?:made|earned|came in|got)\b|\bsession (?:#|no\.? ?)?\d+\b", re.I)
_PIPELINE = re.compile(r"\bpipeline\b|\bdata repo\b|\bshared data(?: repo)?\b|\bsync(?:ing|ed)?\b|"
                       r"\bis (?:my|the) data (?:up to date|fresh|current|flowing)\b|\bdata (?:feed|health)\b", re.I)
_HOUSES = re.compile(r"\bhouse (?:mapping|match\w*)\b|\bmap(?:ped|ping)? (?:the |my |a |this )?(?:blizzard )?houses?\b|"
                     r"\bblizzard houses?\b|\bhouse-\d+\b|\bwhich (?:blizzard )?house is\b|"
                     r"\b(?:confirm|undo) (?:the |this |that |a )?(?:house|mapping)\b", re.I)
_RECHECK = re.compile(r"\bstill (?:profitable|good|worth|valid|available|there|work\w*|make money|a good)\b|"
                      r"\bre-?check\b|\b(?:is|are) (?:this|that|it|these|those|they) still\b", re.I)
_PLAN_CUE = re.compile(r"\b(?:reach|get to|grow|goal|target|plan|turn .{1,30} into|into|by day|within|"
                       r"(?:make|want|need|have) .{1,20} (?:in|by|within) (?:\d+|a|one|two)|from .{1,20} to)\b|->|→", re.I)
_AMOUNT = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k)?\s*(g|gold)?\b", re.I)
_DAYS = re.compile(r"\b(\d{1,3}|a|one|two|three|four)\s*(days?|weeks?|months?)\b", re.I)
_MINUTES = re.compile(r"\b(\d{1,4})\s*(min|mins|minutes|h|hours?)\s*(?:a|per|each|every)\s*day\b|"
                      r"\bonly (?:play|have) (\d{1,4})\s*(min|mins|minutes|h|hours?)\b", re.I)
_NO_PROF = re.compile(r"\bno professions?\b|\bwithout (?:a |any )?professions?\b|"
                      r"\b(?:don'?t|do not) have (?:a |any )?professions?\b", re.I)
_WORDNUM = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4}


def gold_plan_args(question: str) -> dict | None:
    """build_gold_plan's arguments when the question asks how to reach a gold target ('from 100g to 500g', 'reach
    2000 gold in a week'); None when it doesn't (a single amount to put to work is a capital plan)."""
    q = question.strip()
    if not _PLAN_CUE.search(q):
        return None
    amounts: list[int] = []
    for m in _AMOUNT.finditer(q):
        if not m.group(3) and not amounts:
            continue                                  # a bare first number is not money ("in 7 days")
        tail = q[m.end():m.end() + 8].lower()
        if not m.group(3) and re.match(r"\s*(day|week|month|min|hour|h\b)", tail):
            continue
        amounts.append(int(round(float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1) * 10000)))
    if not amounts:
        return None
    single = len(amounts) == 1
    if single and not re.search(r"\b(?:reach|get to|goal|target|plan|make|grow|want|need)\b", q, re.I):
        return None
    args: dict = {"target": amounts[-1]}
    if not single:
        args["capital"] = amounts[0]
    mm = _MINUTES.search(q)
    dm = _DAYS.search(re.sub(r"\b(?:a|per|each|every)\s*day\b", "", q, flags=re.I))   # "30 min a day": no time frame
    if dm:
        n = int(dm.group(1)) if dm.group(1).isdigit() else _WORDNUM[dm.group(1).lower()]
        unit = dm.group(2).lower()
        args["days"] = min(60, n * (7 if unit.startswith("week") else 30 if unit.startswith("month") else 1))
    if mm:
        num, unit = (mm.group(1), mm.group(2)) if mm.group(1) else (mm.group(3), mm.group(4))
        args["max_minutes_per_day"] = int(num) * (60 if unit.lower().startswith("h") else 1)
    if _NO_PROF.search(q):
        args["no_professions"] = True
    if re.search(r"\bsafe|\blow[- ]risk\b|\bcautious\b", q, re.I):
        args["risk"] = "cautious"
    elif re.search(r"\baggressive\b|\bhigh[- ]risk\b|\bbold\b", q, re.I):
        args["risk"] = "bold"
    return args


def _refetch_args(ws: dict) -> dict:
    """The working set's tool arguments for fetching the same rows again (more of them, where it takes a limit)."""
    args = dict(ws.get("args") or {})
    if ws.get("tool") not in ("capital_plan", "compare_strategies", "build_gold_plan") and not args.get("id"):
        args["limit"] = 10
    return args


_EVIDENCE_ORDER = ("verified on Forever", "supported by current data", "general principle", "speculative",
                   "not applicable on Forever")


def _kb_id(question: str) -> str | None:
    """The knowledge-base strategy a question names (None when none stands out, or the file can't be loaded)."""
    from .. import strategy_kb as kb
    try:
        return kb.match(kb.load(), question)
    except kb.StrategyKBError:
        return None


_HISTORY = re.compile(r"\b(history|trend|over time|last (week|month|\d+ days)|past (week|month|\d+ days)|chart)\b", re.I)


_ITEM_ASK = (re.compile(r"\bhow much (?:is|are|does|do|would) (?:an? |the |my )?(?P<n>.+?)(?:\s+(?:worth|sell for|sells for|cost|go for|going for))?\s*\??$", re.I),
             re.compile(r"\b(?:price|value|worth|cost|history|trend) (?:of|for) (?:an? |the |my )?(?P<n>.+?)\s*\??$", re.I),
             re.compile(r"^(?:is|are) (?P<n>.+?) (?:worth|a good buy|cheap|expensive)\b", re.I))


def item_candidate(question: str) -> str | None:
    """An item name the question asks about that no exact name matched ('how much is X worth?', 'price of X'):
    the tool then looks it up and says plainly when it has no data for it."""
    q = question.strip()
    if any(re.search(rx, q, re.I) for rx in STRATEGY_WORDS.values()):
        return None                                  # 'is Sample Marsh worth farming?' is a farming question
    for rx in _ITEM_ASK:
        m = rx.search(q)
        if m:
            n = re.sub(r"\s+(right now|now|today|at the ah|on the ah|these days)$", "", m.group("n").strip(" ?.!"), flags=re.I)
            if 2 <= len(n) <= 60 and not re.search(STRATEGY_WORDS["flip"] + "|" + STRATEGY_WORDS["craft"] + "|"
                                                      + STRATEGY_WORDS["farm"] + r"|\bgold\b|\bmy (time|character)\b", n, re.I):
                return n
    return None


@dataclass
class Plan:
    calls: list[tuple[str, dict]] = field(default_factory=list)
    followup: str | None = None             # safer | cheaper | compare | budget | refer
    item: str | None = None
    recipe: str | None = None
    bankroll: int | None = None
    want_class: str | None = None           # "can I do this with my mage": the class the question names
    topic: str | None = None                # gaps | no_data: how compose frames the answer
    ws: dict | None = None                  # the previous answer's working set (workset.py), for follow-ups
    ws_rows: list | None = None             # set by compose: the rows this answer showed for a follow-up

    def add(self, name: str, args: dict | None = None) -> None:
        if all(n != name or a != (args or {}) for n, a in self.calls):
            self.calls.append((name, args or {}))


def _ngrams(q: str, n_max: int = 6) -> list[str]:
    words = [w for w in re.split(r"[^\w'-]+", q.replace("’", "'")) if w]
    words = [re.sub(r"'s$", "", w) for w in words]
    out = []
    for n in range(min(n_max, len(words)), 0, -1):
        for i in range(len(words) - n + 1):
            out.append(" ".join(words[i:i + n]).lower())
    return out


def find_names(svc, question: str) -> tuple[str | None, str | None]:
    """(item name, recipe name) named in the question: the longest exact name match (case-insensitive)."""
    grams = [g for g in _ngrams(question) if len(g) >= 3]
    if not grams:
        return None, None
    recipe = None
    try:
        rnames = {r["name"].lower(): r["name"] for r in svc.recipe_names() if r.get("name")}
        recipe = next((rnames[g] for g in grams if g in rnames), None)
    except Exception:  # noqa: BLE001 - no recipe data: no recipe match
        recipe = None
    item = None
    try:
        marks = ",".join("?" * len(grams))
        rows = svc.repo.query(f"SELECT name FROM item WHERE lower(name) IN ({marks})", tuple(grams))
        found = {r["name"].lower(): r["name"] for r in rows if r.get("name")}
        item = next((found[g] for g in grams if g in found), None)
    except Exception:  # noqa: BLE001
        item = None
    return item, recipe


def last_kinds(last: list[dict] | None) -> list[str]:
    return list(dict.fromkeys(str(r["kind"]) for r in (last or []) if r.get("kind")))


def plan(question: str, *, has_character: bool, last: list[dict] | None = None,
         names: tuple[str | None, str | None] = (None, None), ws: dict | None = None) -> Plan:
    from .workset import REFETCH
    q = question.strip()
    ql = q.lower()
    p = Plan(ws=ws)
    item, recipe = names
    gp = gold_plan_args(q)
    if gp:                                           # a gold target: the staged plan (with the character's gold)
        p.add("build_gold_plan", gp)
        if has_character:
            p.add("get_character")
        return p
    bm = _BANKROLL.search(q)
    if bm:
        p.bankroll = int(round(float(bm.group(1).replace(",", "")) * (1000 if bm.group(2) else 1) * 10000))
    kinds = last_kinds(last)
    mentioned = [k for k, rx in STRATEGY_WORDS.items() if re.search(rx, ql)]

    # follow-ups on the previous answer (A9) and its working set
    wtool = (ws or {}).get("tool") if (ws or {}).get("tool") in REFETCH else None
    if (kinds or wtool) and not item and not recipe:
        if wtool and _RECHECK.search(q):
            p.followup = "recheck"
            p.add(wtool, _refetch_args(ws or {}))
            return p
        if wtool == "build_gold_plan":               # a plan's follow-ups re-build it with the change asked for
            args = {k: v for k, v in ((ws or {}).get("args") or {}).items()}
            changed = False
            if p.bankroll and re.search(r"\bwhat if\b|\binstead\b|\bif i (?:only )?ha(?:ve|d)\b|\bonly have\b", ql):
                args["capital"], changed, p.followup = p.bankroll, True, "budget"
            if _SAFER.search(q):
                args["risk"], changed, p.followup = "cautious", True, "safer"
            if _NO_PROF.search(q):
                args["no_professions"], changed = True, True
            mm = _MINUTES.search(q)
            if mm:
                n, unit = (mm.group(1), mm.group(2)) if mm.group(1) else (mm.group(3), mm.group(4))
                args["max_minutes_per_day"], changed = int(n) * (60 if unit.lower().startswith("h") else 1), True
            if _WITH_CHAR.search(q) and not p.bankroll:
                args.pop("capital", None)                # the selected character's own gold
                p.followup, changed = "eligible", True
                p.want_class = next((c for c in _CLASSES if re.search(rf"\b{c}\b", ql)), None)
                p.add("get_character")
            if changed:
                p.add("build_gold_plan", args)
                if has_character:
                    p.add("get_character")
                return p
    if kinds and not item and not recipe:
        prev = kinds[0]
        if _COMPARE_THAT.search(q) or (re.search(r"\bcompare\b", ql) and len(set(mentioned) - {prev}) >= 1):
            p.followup = "compare"
            ks = [k for k in [prev] + mentioned if k in ("flip", "cross", "craft", "farm", "vendor")]
            p.add("compare_strategies", {"kinds": list(dict.fromkeys(ks)) or None} if ks else {})
            if has_character:
                p.add("get_character")
            return p
        # a capital plan allocates flips: its follow-ups look at the flips themselves
        ftool = "list_flips" if prev == "capital" else KIND_TOOL[prev] if prev in LISTABLE else "compare_strategies"
        fargs: dict = {"limit": 10} if ftool != "compare_strategies" else {}
        if wtool and wtool not in ("capital_plan", "build_gold_plan", "compare_strategies"):
            ftool, fargs = wtool, _refetch_args(ws or {})       # the same rows: the tool that showed them
        for rx, name in ((_SAFER, "safer"), (_CHEAPER, "cheaper")):
            if rx.search(q):
                p.followup = name
                p.add(ftool, fargs)
                return p
        wm = _WITH_CHAR.search(q)
        if wm and not p.bankroll:                    # "can I do this with my mage?": the same rows against the character
            p.followup = "eligible"
            p.want_class = next((c for c in _CLASSES if re.search(rf"\b{c}\b", ql)), None)
            p.add("get_character")
            p.add(ftool, fargs)
            return p
        if p.bankroll and re.search(r"\bwhat if\b|\binstead\b|\bif i ha(ve|d)\b", ql):
            p.followup = "budget"
            p.add("capital_plan", {"bankroll": p.bankroll})
            if has_character:
                p.add("get_character")
            if wtool and wtool not in ("capital_plan", "compare_strategies"):
                p.add(wtool, _refetch_args(ws or {}))           # which of the same rows fit the smaller budget
            return p

    # no data for it on Forever (drop rates, respawns, coordinates): say so from the knowledge base, never guess
    if _NO_DATA.search(q):
        p.topic = "no_data"
        p.add("get_strategy_knowledge", {"id": "gathering"})
        return p
    # sales estimates and relisting: the knowledge base's data caveat (cancel-and-relist looks like a sale)
    if re.search(r"\brelist|\bchurn\b|\bcancel(?:led|ling|s)? and re-?(?:list|post)", ql) and not item:
        p.add("get_strategy_knowledge", {"id": "relisting_churn"})
        return p
    # is a strategy verified on Forever? (the strategy knowledge base)
    if _KNOWLEDGE.search(q) and not item and not recipe:
        sid = _kb_id(q)
        st = ("inapplicable" if re.search(r"\binapplicable\b|\bdo(?:es)?n'?t work\b|\bnot work\b", ql) else
              "unverified" if re.search(r"\bunverified\b|\bnot verified\b", ql) else
              "verified" if re.search(r"\bwhich\b.*\bverified\b|\bverified strateg", ql) else None)
        p.add("get_strategy_knowledge", {"id": sid} if sid else {"status": st} if st else {})
        return p

    # why does an opportunity rank where it does (the opportunity layer's explanation of one row)
    em = _EXPLAIN.search(ql)
    if em:
        target = (em.group("n") or em.group("m") or "").strip(" ?.!")
        if re.fullmatch(r"(it|that|this|that one|this one|the first one|the top one|the first)", target):
            rows = (ws or {}).get("rows") or []
            target = str(rows[0].get("id") or "") if rows and (ws or {}).get("tool") == "get_opportunities" else ""
        if 2 <= len(target) <= 80:
            p.add("get_opportunities", {"id": target})
            return p

    # money to put to work
    if p.bankroll and (_CAPITAL_CUE.search(q) or not mentioned):
        p.add("capital_plan", {"bankroll": p.bankroll})
        p.add("get_character")
        if not mentioned:
            return p

    # one named recipe or item
    if recipe and (_RECIPE_CUE.search(q) or not item):
        p.recipe = recipe
        p.add("get_recipe", {"recipe": recipe})
        if has_character:
            p.add("get_character")
        return p
    if item:                                         # one item, a specific aspect of it
        for rx, tool in ((_VENDOR_PRICE, "get_vendor_price"), (_TIMING, "get_timing"), (_DEPTH, "get_listing_depth")):
            if rx.search(q) and not (tool == "get_vendor_price" and re.search(r"\bflip", ql)):
                p.item = item
                p.add(tool, {"item": item})
                return p
    if item and (_ITEM_CUE.search(q) or len(ql.split()) <= 5 or not mentioned):
        p.item = item
        if _HISTORY.search(q):
            p.add("get_item_history", {"item": item, "days": 14 if "week" not in ql else 7})
        p.add("get_item_market", {"item": item})
        return p

    newer = _newer_intents(ql, p, has_character)
    cand = None if item or recipe or newer else item_candidate(q)
    if cand:
        p.item = cand
        p.add("get_item_history" if _HISTORY.search(q) else "get_item_market", {"item": cand})
        return p

    # broad intents
    if re.search(r"\btrack record\b|\baccura(te|cy)\b|\bpredictions?\b|\bhow (well|good) (have|did|were)\b", ql):
        p.add("get_track_record")
    if re.search(r"\bshared sales\b|\bother players\b|\bothers (are )?sell|\bwhat sells\b", ql):
        p.add("get_shared_sales")
    if re.search(r"\bbags?\b|\bbank\b|\binventory\b|\bwhat do i (have|own)\b|\bmy items\b", ql) \
            and all(n != "get_stock_health" for n, _ in p.calls):      # stock health already reads what you hold
        p.add("get_inventory")
        p.add("get_character")
    if re.search(r"\bguides?\b|\byoutube\b|\bvideos?\b", ql):
        p.add("list_gold_guides")
    if re.search(r"\bopportunit", ql) and "get_opportunities" not in {c[0] for c in p.calls}:
        p.add("get_opportunities")
    if re.search(r"\bswing\b", ql):
        p.add("list_swing_trades")
    if re.search(r"\bvendor\b", ql):
        p.add("list_vendor_flips")
    cross = re.search(r"\bneutral\b|\bfaction\b|\bcross[- ]?(ah|house)|\bbetween (the )?houses\b|\bother house\b", ql)
    if cross:
        p.add("list_cross_ah_flips")
    compare = re.search(r"\bcompare\b|\bvs\.?\b|\bversus\b|\bor\b.*\b(farm|craft|flip)|\bbest way\b|\bsafest\b|"
                        r"\bmake (some |more )?(gold|money)\b|\bearn (some |more )?gold\b", ql)
    if compare and not cross:
        p.add("compare_strategies", {"kinds": [k for k in mentioned if k in STRATEGY_WORDS]} if len(mentioned) >= 2 else {})
        p.add("get_character")
    if re.search(r"\bflip|\bundervalued\b|\bbuy low\b|\bstockpile\b|\binvest", ql) and not cross \
            and "list_vendor_flips" not in [c[0] for c in p.calls] and not compare:
        p.add("list_flips", {"limit": 5})
    if re.search(r"\bskill\b|\bmy professions?\b|\bwhat can i (craft|make)\b|\blevel (my|up)\b", ql):
        p.add("get_character")
    has = {c[0] for c in p.calls}
    if re.search(r"\bcraft|\bprofession|\brecipe|\bmaterial", ql) and not compare and "list_crafts" not in has:
        p.add("get_character")
        p.add("list_crafts", {"limit": 5})
    if re.search(r"\bfarm|\bgold per hour\b|\bgph\b|\bgrind|\bgather", ql) and not compare and "list_farms" not in has:
        p.add("list_farms", {"limit": 5})
        if has_character:
            p.add("get_character")
    if re.search(r"\bincome\b|\bearned\b|\bspent\b|\bledger\b|\bhow much did i\b|\bexpenses?\b", ql):
        p.add("ledger_summary", {"days": 30 if "month" in ql else 7})
    if re.search(r"\bsafe|\blow risk|\blow-risk\b", ql) and not p.calls:
        p.add("compare_strategies")
    if not p.calls:
        # nothing specific: who you are and every strategy side by side
        p.add("get_character")
        if has_character:
            p.add("compare_strategies")
    return p


def _newer_intents(ql: str, p: Plan, has_character: bool) -> bool:
    """Signals, events, stock health, disenchants, shuffles, the lists you keep, data gaps. True when any matched."""
    n = len(p.calls)
    if _HOUSES.search(ql):
        p.add("get_data_health", {"kind": "houses"})
        return True
    if _PIPELINE.search(ql):
        p.add("get_data_health", {"kind": "pipeline"})
        return True
    if _GAPS.search(ql):
        p.topic = "gaps"
        p.add("get_character")
        if has_character:
            p.add("get_inventory")
        p.add("get_stock_health")
        p.add("get_track_record")
        return True
    if _JUMPS.search(ql):
        p.add("get_market_signals", {"kind": "demand_jumps"})
    if _PRICE_GAPS.search(ql):
        p.add("get_market_signals", {"kind": "gaps"})
    if _BREAKS.search(ql):
        p.add("get_market_signals", {"kind": "breaks"})
    if _COOLDOWN.search(ql):
        p.add("list_crafts", {"kind": "cooldown", "limit": 5})
    elif _CATALOG.search(ql):
        p.add("list_crafts", {"kind": "catalog", "limit": 5})
    if _BEST_ACTIONS.search(ql):
        risk = ("cautious" if re.search(r"\bsafe|\blow[- ]risk\b|\bcautious\b", ql) else
                "bold" if re.search(r"\baggressive\b|\bhigh[- ]risk\b|\bbold\b", ql) else "balanced")
        p.add("get_opportunities", {"risk": risk, "limit": 5})
    if _REALISED.search(ql):
        sm = re.search(r"\bsession (?:#|no\.? ?)?(\d+)\b", ql)
        p.add("list_farms", {"session": int(sm.group(1))} if sm else {"limit": 5})
    if _SHORT.search(ql):
        p.add("get_market_signals", {"kind": "shortage"})
    if _DIPS.search(ql):
        p.add("get_market_signals", {"kind": "dips"})
    mine = re.search(r"\b(i|my|me)\b", ql) is not None
    if _STOCK.search(ql) or (_DUMP.search(ql) and mine):
        p.add("get_stock_health")
    elif _FLOW.search(ql) or _DUMP.search(ql):
        p.add("get_market_signals", {"kind": "flow"})
    if re.search(r"\bmarket signals?\b|\bsignals\b", ql) and len(p.calls) == n:
        p.add("get_market_signals")
    if _EVENTS.search(ql):
        p.add("list_events")
    if _DISENCHANT.search(ql):
        p.add("list_disenchants")
    if _SHUFFLE.search(ql):
        p.add("list_shuffles")
    if _WATCHLIST.search(ql):
        p.add("get_watchlist")
    if _ALERTS.search(ql):
        p.add("get_alerts")
    return len(p.calls) > n


# ── rule-based answer ───────────────────────────────────────────────────────────────────────────────
def _rec(kind: str, rid: Any, name: Any, **nums: Any) -> dict:
    return {"kind": kind, "id": str(rid) if rid is not None else None, "name": name,
            "numbers": {k: v for k, v in nums.items() if v is not None and k not in ("risk", "conf")},
            "risk": nums.get("risk"), "conf": nums.get("conf")}


def _marks(r: dict) -> str:
    out = []
    if r.get("over_your_gold"):
        out.append("costs more than your gold")
    if r.get("over_capital_limit"):
        out.append("over your capital limit")
    if r.get("above_your_level"):
        out.append(f"above your level (recorded at level {r.get('recorded_at_level')})")
    return (" — " + ", ".join(out)) if out else ""


def _pct(x: Any) -> str:
    return f"{x:.0%}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "?"


def answer_credits(results) -> list[dict]:
    """The provider credits an answer needs (0.26.0 review H6): [{text, url}] for every tool result that carried
    third-party sales figures (a row or `demand` with `demand_external`, or the `credits` advisor.tools.credit_external
    set beside its `external_note`), each credit once; [] when none did. The answer payload carries it at its top level
    (`credits`), so it holds whatever the model wrote or grounding removed: _demand_note quotes those rates."""
    kinds: list[str] = []
    out: list[dict] = []

    def walk(o) -> None:
        if isinstance(o, dict):
            k = o.get("demand_external")
            if isinstance(k, str):
                kinds.append(k)
            if o.get("external_note") and isinstance(o.get("credits"), list):
                for c in o["credits"]:
                    if isinstance(c, dict) and c.get("text") and c.get("url") and c not in out:
                        out.append({"text": c["text"], "url": c["url"]})
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(list(results or []))
    if kinds:
        from ..market.demand import external_credits
        for c in external_credits(kinds):
            if c not in out:
                out.append(c)
    return out


def _demand_note(r: dict) -> str:
    """The sales estimate of a row, in words; with relisting suspected, the adjusted low end to size on."""
    d = r.get("demand") if isinstance(r.get("demand"), dict) else None
    if not d:
        return ""
    if d.get("churn_suspect"):
        lo = d.get("sales_adj_lo")
        return (f"; sales: {d.get('explain')}; relisting suspected: size on about {lo} a day or fewer, not the raw rate"
                if lo is not None else f"; sales: {d.get('explain')}; relisting suspected: the rate may be overstated")
    return f"; sales: {d.get('explain')}"


_STAGE_MAX = 3


def _plan_lines(out: dict, lines: list[str], recs: list[dict]) -> None:
    """build_gold_plan in words: start, stages with positions and checkpoints, the statement (never a promise)."""
    if out.get("missing") and not out.get("stages"):
        lines.append(f"I can't build a gold plan: {out['missing']}.")
        if out.get("statement"):
            lines.append(out["statement"][0].upper() + out["statement"][1:] + ".")
        return
    if not out.get("stages"):
        lines.append(str(out.get("statement") or "No plan needed.").capitalize() + ".")
        return
    lines.append(f"Gold plan: {format_copper(out.get('start_gold'))} → {format_copper(out.get('target_gold'))} over "
                 f"{out.get('horizon_days'):g} day(s) ({out.get('capital_basis') or 'your gold'}; speculative: a projection "
                 "from today's best actions):")
    prev_ids: list = []
    for st in out["stages"][:_STAGE_MAX]:
        cp = st.get("checkpoint") or {}
        lines.append(f"- Stage {st['stage']} (day {st['from_day']:g}–{st['to_day']:g}), start "
                     f"{format_copper(st.get('start_gold'))}:")
        ids = [x.get("id") for x in st.get("positions") or []]
        same = bool(ids) and ids == prev_ids
        prev_ids = ids
        if same:
            lines.append(f"  - the same positions as stage {st['stage'] - 1}, at the sizes the gold then allows.")
        for x in ([] if same else (st.get("positions") or [])[:3]):
            lines.append(f"  - {x.get('name')}: {x.get('units')} of {x.get('of_units')} for "
                         f"{format_copper(x.get('cost'))}, expected {format_copper(x.get('expected_profit'))} a round, "
                         f"worse case {format_copper(x.get('worse_profit'))}, every {x.get('days_per_round'):g} day(s)"
                         + (" (test buy first)" if x.get("test_buy") else "") + f"; {x.get('data_age')}.")
            if st["stage"] == 1:
                recs.append(_rec(x.get("kind") or "plan", x.get("id"), x.get("name"), cost=x.get("cost"),
                                 profit=x.get("expected_profit"), conf=x.get("conf")))
        if not st.get("positions"):
            lines.append("  - nothing fits the gold at this stage.")
        rule = (f"Rule: {st.get('move_on')}." if st["stage"] == 1 or not st.get("positions") else
                "Same rule: go on at the expected gold, re-plan under the worse case.")
        lines.append(f"  - Checkpoint day {cp.get('day'):g}: expected {format_copper(cp.get('expected_gold'))}, worse case "
                     f"{format_copper(cp.get('worse_gold'))}. {rule}")
    lines.append(str(out.get("statement"))[0].upper() + str(out.get("statement"))[1:] + ".")
    if out.get("time_constraint"):
        lines.append(f"Playtime: {out['time_constraint']}.")
    left = out.get("left_out") or {}
    if left:
        lines.append("Left out: " + ", ".join(f"{k} ({v})" for k, v in left.items()) + ".")
    for n_ in out.get("notes") or []:
        lines.append(f"Note: {n_}.")
    lines.append("Assumes each position repeats at today's prices once its gold is back: check it at every checkpoint.")


def compose(question: str, outputs: list[tuple[str, dict, Any]], now: int, plan_: Plan,
            last: list[dict] | None = None) -> tuple[str, list[dict]]:
    """The answer from the tool results: (text, the recommendations it made)."""
    lines: list[str] = []
    recs: list[dict] = []

    def trust(r: dict, ts_key: str = "data_as_of") -> str:
        return trust_words(r, now, ts_key)

    def err(name: str, out: Any) -> bool:
        if isinstance(out, dict) and out.get("error"):
            lines.append(f"I couldn't read the {name.replace('_', ' ')} data ({out['error']}).")
            return True
        return False

    by = {n: o for n, _, o in outputs}
    fu = plan_.followup
    _OWN = {"list_flips": ("safer", "cheaper", "eligible"), "list_crafts": ("cheaper",),
            "compare_strategies": ("cheaper", "safer")}
    ws_tool = (plan_.ws or {}).get("tool")
    for name, args, out in outputs:
        if err(name, out):
            continue
        if fu and ws_tool == name and fu not in _OWN.get(name, ()) and name != "build_gold_plan":
            continue                                 # the working set's follow-up section (below) answers from it
        if name == "get_character":
            if not out.get("selected", True) or "character_id" not in out:
                names = ", ".join(c["name"] for c in out.get("characters", [])) or "none imported yet"
                lines.append("No character selected: pick one at the top of this page so I can check its level, gold "
                             f"and professions (your characters: {names}).")
                continue
            gold = (f"gold {format_copper(out['gold'])} ({age_words(max(0, (now - out['gold_observed_at']) // 1000)) if out.get('gold_observed_at') else 'data age unknown'})"
                    if out.get("gold") is not None else "gold never recorded")
            profs = ", ".join(f"{p['name']} {p['skill']}/{p['max_skill']}" for p in out.get("professions") or []) \
                or "no professions recorded"
            lines.append(f"{out['name']}: level {out.get('level') if out.get('level') is not None else 'unknown'}"
                         f" {out.get('faction') or ''}, {gold}; {profs}.")
            miss = out.get("missing") or []
            if miss:
                lines.append(f"Never recorded for {out['name']}: {', '.join(miss)}. I won't guess them: log in with the "
                             "addon (open your profession windows and your bank) to record them.")
            if plan_.want_class:
                cls = str(out.get("class") or "").lower()
                if not cls:
                    lines.append(f"{out['name']}'s class was never recorded (missing), so I can't tell whether it is your "
                                 f"{plan_.want_class}.")
                elif cls != plan_.want_class:
                    lines.append(f"The selected character {out['name']} is a {cls}, not a {plan_.want_class}: pick your "
                                 f"{plan_.want_class} at the top of this page and ask again. Checked against {out['name']}:")
                else:
                    lines.append(f"{out['name']} is the selected {cls}.")
            if fu == "eligible":
                lines.append("The rows below are marked where they cost more than this character's gold or are above its "
                             "level. I have no data on class or level requirements for trading on Forever (missing).")
        elif name in ("get_item_market",):
            if not out.get("found", True):
                lines.append(f"I have no market data for '{out.get('query')}' at this house (missing: no scan has seen it).")
                continue
            nm = out.get("name") or out.get("item_key")
            c_ = out.get("confidence")
            trust_s = (f"confidence {c_:.2f} ({conf_level(c_)})" if isinstance(c_, (int, float)) else "confidence unrated") \
                + f", {out.get('data_age')}"
            mv = out.get("market_value")
            med, avg = out.get("median_30d"), out.get("avg_30d")
            if mv is None:
                sq = out.get("sell_quote") or {}
                last_seen = sq.get("last_seen") or sq.get("value")
                lines.append(f"{nm}: no current price at this house (missing); last observed {out.get('data_age')}" +
                             (f", last seen at {format_copper(last_seen)} each" if last_seen else "") +
                             (" — stale: not the current AH price." if out.get("stale") else "."))
            else:
                lines.append(f"{nm}: now {format_copper(mv)} each ({'live scan' if out.get('live') else 'not a live scan'}; "
                             f"{trust_s}{'; stale: not the current AH price' if out.get('stale') else ''}).")
            hist = []
            if med is not None:
                hist.append(f"30-day median {format_copper(med)}")
            if avg is not None:
                hist.append(f"average {format_copper(avg)}")
            if hist:
                lines.append(f"- History: {', '.join(hist)} over {out.get('days_of_history')} day(s) of data.")
            flags = out.get("flags") or []
            notes = []
            if "stale" in flags and mv is not None:
                notes.append("stale: not the current AH price")
            if "thin_market" in flags:
                notes.append(f"thin market: only a few listings ({out.get('units_listed')} units listed)")
            if "short_history" in flags or (out.get("days_of_history") or 0) < 5:
                notes.append(f"short history ({out.get('days_of_history')} day(s)): trends and averages are unreliable")
            vol = out.get("volatility_30d")
            if isinstance(vol, (int, float)) and vol >= 0.2:
                notes.append(f"volatile: 30-day volatility {_pct(vol)}")
            if mv and med:
                if mv > 1.5 * med:
                    notes.append("today's price is far above its median: a spike, not its usual price")
                elif mv < 0.75 * med:
                    notes.append("today's price is far below its median and average: the average overstates what it "
                                 "sells for now")
            for n_ in notes:
                lines.append(f"- {n_[0].upper()}{n_[1:]}.")
            dn = _demand_note(out)
            if dn:
                lines.append(f"- Sales{dn[len('; sales'):]}.")
            sig = out.get("signal") or {}
            if sig.get("signal"):
                lines.append(f"- Signal: {sig['signal']}" + (f" ({sig.get('reason')})" if sig.get("reason") else "") + ".")
            recs.append(_rec("item", out.get("item_key"), nm, price=mv, conf=out.get("confidence")))
        elif name == "get_item_history":
            if not out.get("found", True):
                lines.append(f"No price history for '{out.get('query')}' at this house (missing).")
                continue
            rows = out.get("rows") or []
            lines.append(f"{out.get('name')}: {out.get('days_with_data')} day(s) with prices in the last "
                         f"{out.get('days_requested')} ({out.get('data_age')}):")
            for r in rows[-7:]:
                lines.append(f"- {r['date']}: median {format_copper(r['median_unit'])}, market value "
                             f"{format_copper(r['market_value'])}, {r.get('units_listed')} listed")
            if out.get("missing"):
                lines.append(f"Note: {out['missing']}.")
        elif name == "capital_plan":
            if out.get("allocations"):
                lines.append(f"Capital plan for {format_copper(args.get('bankroll'))} ({out.get('strategy')}): investable "
                             f"{format_copper(out['summary']['investable'])}, expected profit "
                             f"{format_copper(out['summary']['expected_profit'])} (estimate).")
                for a in out["allocations"][:5]:
                    lines.append(f"- {a.get('name') or a['item_key']}: buy {a['units']} for {format_copper(a['cost'])}, "
                                 f"expected profit {format_copper(a['expected_profit'])} (estimate), risk {a['risk']}, "
                                 f"{trust(a)}.")
                    recs.append(_rec("capital", a["item_key"], a.get("name") or a["item_key"], cost=a["cost"],
                                     profit=a["expected_profit"], risk=a.get("risk")))
            else:
                lines.append(f"No flip qualifies for a capital plan of {format_copper(args.get('bankroll'))} right now "
                             "(missing: nothing passes the strategy's filters).")
            if out.get("over_your_gold"):
                lines.append(f"Note: that is more than the {format_copper(out.get('your_gold'))} your character has.")
        elif name == "list_flips":
            opps = list(out.get("opportunities") or [])
            if fu == "safer":
                opps.sort(key=lambda o: ({"low": 0, "medium": 1, "high": 2}.get(o.get("risk"), 1), -(o.get("confidence") or 0)))
                prev = {r.get("name") for r in last or []}
                opps = [o for o in opps if not prev or (o.get("name") or o["item_key"]) in prev] or opps
                lines.append("Of the flips I suggested, safest first (lowest risk, then highest confidence):")
            elif fu == "cheaper":
                opps.sort(key=lambda o: o.get("acquisition_cost") or 0)
                lines.append("Flips that tie up the least gold first:")
            elif fu == "eligible":
                prev = {r.get("name") for r in last or []}
                opps = [o for o in opps if (o.get("name") or o["item_key"]) in prev] or opps
                lines.append("The flips I suggested, checked against your character:")
            elif opps:
                lines.append(f"Top flips ({out['strategy']} strategy, after the AH cut):")
            if not opps:
                lines.append("No flips pass the current strategy's filters with the data I have (missing: no qualifying flip).")
            for o in opps[:5]:
                nm = o.get("name") or o["item_key"]
                lines.append(f"- {nm}: buy {o['units_available']} at or below {format_copper(o['buy_below'])} (cost "
                             f"{format_copper(o['acquisition_cost'])}), expected net {format_copper(o['expected_net_profit'])} "
                             f"(estimate), ROI {_pct(o.get('roi'))}, risk {o.get('risk')}, {trust(o)}{_marks(o)}.")
                recs.append(_rec("flip", o["item_key"], nm, cost=o["acquisition_cost"], profit=o["expected_net_profit"],
                                 roi=o.get("roi"), risk=o.get("risk"), conf=o.get("confidence")))
        elif name == "list_cross_ah_flips":
            opps = out.get("opportunities") or []
            if not opps:
                lines.append("No Neutral ⇄ faction flip passes right now (missing: no qualifying item; "
                             f"{len(out.get('skipped_reasons') or [])} reason(s) recorded).")
            else:
                lines.append("Neutral ⇄ faction flips (after each house's cut):")
            for o in opps[:5]:
                nm = o.get("name") or o["item_key"]
                lines.append(f"- {nm}: {o.get('direction')}, buy {o.get('units')} at or below {format_copper(o.get('buy_below'))} "
                             f"(cost {format_copper(o.get('cost'))}), sell at {format_copper(o.get('sell_unit'))}, profit "
                             f"{format_copper(o.get('profit'))} (estimate), risk {o.get('risk')}, {trust(o, 'buy_observed_at')}{_marks(o)}.")
                recs.append(_rec("cross", o["item_key"], nm, cost=o.get("cost"), profit=o.get("profit"), risk=o.get("risk"),
                                 conf=o.get("confidence")))
        elif name == "list_vendor_flips":
            a, b = out.get("vendor_to_ah") or [], out.get("ah_to_vendor") or []
            if not a and not b:
                lines.append(f"No vendor flips right now ({out.get('missing') or 'none pass'}).")
            for o in a[:5]:
                lines.append(f"- Vendor → AH {o.get('name')}: buy at {format_copper(o.get('vendor_price'))}, sell near "
                             f"{format_copper(o.get('ah_value'))}, profit {format_copper(o.get('profit_per_unit'))} each "
                             f"(estimate), {trust(o, 'observed_at')}{_marks(o)}.")
                recs.append(_rec("vendor", o.get("item_id"), o.get("name"), cost=o.get("vendor_price"), profit=o.get("profit_per_unit")))
            for o in b[:5]:
                lines.append(f"- AH → vendor {o.get('name')}: buy {o.get('units')} for {format_copper(o.get('cost'))}, vendor "
                             f"pays {format_copper(o.get('vendor_sell'))} each, profit {format_copper(o.get('profit'))}, "
                             f"{trust(o, 'observed_at')}{_marks(o)}.")
                recs.append(_rec("vendor", o.get("item_id"), o.get("name"), cost=o.get("cost"), profit=o.get("profit")))
        elif name == "list_swing_trades":
            opps = out.get("opportunities") or []
            if not opps:
                why = "; ".join(f"{s['reason']} ({s['count']})" for s in (out.get("skipped") or [])[:3])
                lines.append(f"No swing trade passes right now (missing: none qualifies{'; ' + why if why else ''}).")
            for o in opps[:5]:
                lines.append(f"- {o.get('name') or o['item_key']}: buy {o.get('units')} at or below {format_copper(o.get('buy_below'))}, "
                             f"sell in {o.get('horizon_days')} days near {format_copper(o.get('expected_sell'))}, expected profit "
                             f"{format_copper(o.get('expected_profit'))} (estimate), {trust(o, 'observed_at')}{_marks(o)}.")
                recs.append(_rec("swing", o["item_key"], o.get("name"), cost=o.get("cost"), profit=o.get("expected_profit")))
        elif name == "get_opportunities" and ("actions" in out or "score_parts" in out or out.get("found") is False):
            if out.get("found") is False:
                lines.append(f"I can't find '{out.get('query')}' among the opportunities right now (missing).")
                continue
            acts = [out] if "score_parts" in out else (out.get("actions") or [])
            if "score_parts" not in out:
                if not acts:
                    lines.append(f"No action qualifies right now ({out.get('missing')}).")
                else:
                    pr = out.get("prefs") or {}
                    cap = out.get("capital") or {}
                    lines.append(f"Best actions now (risk {pr.get('risk')}, ranked by risk-adjusted score in "
                                 f"{out.get('score_unit')}; your gold {format_copper(cap.get('copper'))}: "
                                 f"{cap.get('basis')}):")
            for a in acts[:5]:
                st = a.get("stops") or {}
                mb, ms = (st.get("max_buy") or {}).get("value"), (st.get("min_sell") or {}).get("value")
                stop = "; ".join(x for x in (f"stop buying above {format_copper(mb)}" if mb is not None else "",
                                              f"stop if it sells under {format_copper(ms)}" if ms is not None else "") if x)
                lines.append(f"- {a.get('name')} ({a.get('kind')}): {a.get('plan')} — expected profit "
                             f"{format_copper(a.get('profit'))}, worse case {format_copper(a.get('p10'))} (estimates), "
                             f"{a.get('days')} day(s), confidence {a.get('conf')}, {a.get('data_age')}"
                             f"{_demand_note(a)}{_marks(a)}.")
                if a.get("rank_reason"):
                    lines.append(f"  - Why: {str(a['rank_reason']).rstrip('.')}.")
                if stop:
                    lines.append(f"  - Stop conditions: {stop}.")
                el = a.get("eligibility") or {}
                if el.get("not_applied") and a is acts[0]:
                    lines.append(f"  - Not checked: {'; '.join(el['not_applied'][:2])}.")
                recs.append(_rec("opportunity", a.get("id"), a.get("name"), cost=a.get("cost"), profit=a.get("profit"),
                                 p10=a.get("p10"), conf=a.get("conf")))
            if "score_parts" in out:
                sp = out["score_parts"]
                lines.append(f"  - Score {sp.get('score')} {sp.get('unit')}: expected {format_copper(sp.get('ev'))}, worse "
                             f"case {format_copper(sp.get('p10'))}, risk haircut {format_copper(sp.get('risk_haircut'))}, "
                             f"over {sp.get('t_basis')}, data quality {sp.get('q')}.")
                if sp.get("unranked"):
                    lines.append(f"  - Not ranked: {sp['unranked']}.")
            for x in (out.get("ineligible") or [])[:2]:
                lines.append(f"- Left out: {x.get('name')} ({'; '.join(x.get('reasons') or [])}).")
        elif name == "get_opportunities":
            rows = out.get("rows") or []
            if not rows:
                lines.append(f"The Opportunities board is empty right now ({out.get('missing') or 'missing: nothing qualifies'}).")
            else:
                lines.append("Best opportunities (gold per day the gold is tied up; estimates):")
            for r in rows[:5]:
                lines.append(f"- {r.get('label')}: {r.get('plan')} — profit {format_copper(r.get('profit'))}, "
                             f"{format_copper(r.get('gpd'))}/day, worse case {format_copper(r.get('p10'))}, "
                             f"confidence {r.get('conf')}, {r.get('data_age')}{_marks(r)}.")
                recs.append(_rec("opportunity", r.get("recipe_id") or r.get("name"), r.get("name"), cost=r.get("cost"),
                                 profit=r.get("profit"), gpd=r.get("gpd"), conf=r.get("conf")))
            if out.get("excluded_not_your_recipes"):
                lines.append(f"({out['excluded_not_your_recipes']} craft row(s) left out: your character doesn't know those recipes.)")
        elif name == "get_shared_sales":
            rows = out.get("rows") or []
            if not rows:
                lines.append(f"No shared sales to show ({out.get('missing')}). Turn on Shared Sales in Settings to "
                             "download other players' pooled sales.")
            for r in rows[:5]:
                lines.append(f"- {r.get('name') or r.get('item_key')}: {r.get('units')} sold by sharing players, median "
                             f"{format_copper(r.get('median_unit'))} each ({r.get('data_age')}).")
        elif name == "get_track_record":
            st = [s for s in out.get("strategies") or [] if s.get("resolved")]
            if not st:
                lines.append("No track record yet: no prediction has an outcome to compare with (missing). Predictions are "
                             "recorded when you add a line to the cart and matched to your purchase and sale mail.")
            for s in st:
                lines.append(f"- {s['strategy']}: {s['resolved']} of {s['predictions']} prediction(s) resolved, delivered "
                             f"{_pct(s.get('delivered'))} of the predicted profit, hit rate {_pct(s.get('hit_rate'))}.")
        elif name == "get_inventory":
            if out.get("missing") and not out.get("items"):
                lines.append(f"I can't check the bags: {out['missing']} (missing data).")
                continue
            lines.append(f"{out.get('character')}'s bags/bank ({(out.get('snapshot') or {}).get('data_age')}), most valuable first:")
            for r in (out.get("items") or [])[:8]:
                lines.append(f"- {r.get('name')}: {r['quantity']} held, worth {format_copper(r.get('unit_value'))} each "
                             f"({r.get('verdict') or 'no verdict'}; {r.get('data_age')}{'; stale' if r.get('stale') else ''}).")
            if out.get("missing"):
                lines.append(f"Note: {out['missing']}.")
        elif name == "get_recipe":
            if not out.get("found", True):
                lines.append(f"I have no recipe named '{out.get('query')}' in your data (missing).")
                continue
            lines.append(f"{out['name']} ({out.get('profession')}):")
            for mt in out.get("materials") or []:
                lines.append(f"- {mt.get('name') or mt['item_id']}: {mt['qty']} needed, " +
                             (f"{format_copper(mt['total'])} from the {mt.get('source')} ({mt.get('data_age')}"
                              f"{'; stale' if mt.get('stale') else ''})" if mt.get("total") is not None else
                              "no price (missing)"))
            if out.get("missing"):
                lines.append(f"- Cost incomplete: {out['missing']}. I can't say whether it's profitable.")
            else:
                prof_ = out.get("expected_profit")
                lines.append(f"- Materials {format_copper(out.get('material_cost'))}; the product sells for "
                             f"{format_copper(out.get('output_value'))} ({format_copper(out.get('output_net_after_cut'))} "
                             f"after the cut).")
                if isinstance(prof_, (int, float)):
                    lines.append(f"- {'Expected profit' if prof_ > 0 else 'Not profitable: expected loss'} "
                                 f"{format_copper(int(abs(prof_)))} per craft (estimate, {out.get('profit_basis')}; "
                                 f"confidence {out.get('confidence')}, {out.get('data_age')}).")
            you = out.get("you")
            if you:
                if you.get("missing"):
                    lines.append(f"- {you['missing']}: I can't tell whether {you['character']} can craft it (missing).")
                elif not you.get("knows_recipe"):
                    hp = you.get("has_profession")
                    lines.append(f"- {you['character']} doesn't know this recipe"
                                 + ("" if hp else f": it needs {out.get('profession')}, which isn't recorded for "
                                                   f"{you['character']}") + ".")
                else:
                    lines.append(f"- {you['character']} knows it ({out.get('profession')} {you.get('profession_skill')}).")
            elif out.get("known_by") is None:
                lines.append(f"- No character of yours knows it (needs {out.get('profession')}).")
            recs.append(_rec("recipe", out.get("recipe_id"), out["name"], cost=out.get("material_cost"),
                             profit=out.get("expected_profit"), conf=out.get("confidence")))
        elif name == "list_crafts" and out.get("kind") in ("cooldown", "catalog"):
            if out["kind"] == "cooldown":
                rows = out.get("rows") or []
                if not rows:
                    lines.append(f"No cooldown crafts to rank ({out.get('missing') or 'none qualifies'}).")
                else:
                    lines.append("Cooldown crafts by profit per 24 h (one craft per cooldown; estimates):")
            else:
                rows = (out.get("can_craft") or {}).get("rows") or []
                need = (out.get("needs_recipe") or {}).get("rows") or []
                lines.append(f"Whole recipe database scan: {(out.get('can_craft') or {}).get('total')} profitable recipe(s) "
                             f"you can craft, {(out.get('needs_recipe') or {}).get('total')} that need a recipe "
                             f"(showing from #{(out.get('offset') or 0) + 1}; estimates)." if not out.get("missing") else
                             f"Whole recipe database scan: {out['missing']} (missing).")
                rows = rows + need
            for r in rows[:5]:
                per = (f", {format_copper(r['profit_per_24h'])} per 24 h (cooldown {r.get('cooldown_h')} h)"
                       if r.get("profit_per_24h") is not None else "")
                prof_ = (f"profit {format_copper(r['profit'])}" if r.get("profit") is not None
                         else f"profit unknown ({r.get('missing_text') or 'a price is missing'})")
                lines.append(f"- {r.get('name')} ({r.get('profession')}): materials {format_copper(r.get('material_cost'))}, "
                             f"{prof_}{per}, {trust(r)}{' — needs the recipe' if r.get('needs_recipe') else ''}"
                             f"{_demand_note(r)}{_marks(r)}.")
                for c_ in (r.get("caveats") or [])[:1]:
                    lines.append(f"  - Caveat: {c_}.")
                recs.append(_rec("craft", r.get("recipe_id"), r.get("name"), cost=r.get("material_cost"),
                                 profit=r.get("profit"), conf=r.get("confidence")))
        elif name == "list_crafts":
            best = list(out.get("best") or [])
            if fu == "cheaper":
                best.sort(key=lambda r: r.get("material_cost") or 0)
                lines.append("Cheapest crafts to make first (lowest material cost):")
            elif best:
                lines.append("Most profitable crafts right now (estimates):")
            if not best:
                lines.append(f"I have no profitable, fully priced recipes{' for ' + out['for_character'] if out.get('for_character') else ''}."
                             + (f" {out['missing'][0].upper()}{out['missing'][1:]}." if out.get("missing") else
                                " Open your profession windows in game so the addon records your recipes, and scan the "
                                "Auction House."))
            for r in best[:5]:
                lines.append(f"- {r['name']} ({r['profession']}): materials {format_copper(r['material_cost'])}, net revenue "
                             f"{format_copper(r['net_revenue'])}, profit {format_copper(r['profit'])}, {trust(r)}{_marks(r)}.")
                recs.append(_rec("craft", r["recipe_id"], r["name"], cost=r["material_cost"], profit=r["profit"],
                                 conf=r.get("confidence")))
            if best and out.get("missing"):
                lines.append(f"Note: {out['missing']}.")
            for r in (out.get("incomplete") or [])[:2]:
                lines.append(f"- {r['name']}: can't be priced (missing material prices).")
        elif name == "list_farms" and "session" in out or (name == "list_farms" and out.get("found") is False):
            if out.get("found") is False:
                lines.append(f"No finished farming session {out.get('query')} (missing: {out.get('missing')}).")
                continue
            se = out.get("session") or {}
            lines.append(f"Session {se.get('session_id')} in {se.get('zone')} ({se.get('hours')} h):")
            real = out.get("realised_gph_so_far")
            lines.append(f"- Actually came in: {format_copper(real)}/h so far ({out.get('realised_label')})." if real is not None
                         else f"- Actually came in: unknown ({out.get('missing')}).")
            lines.append(f"- Estimate (not money in hand): {format_copper(out.get('estimate_gph'))}/h — "
                         f"{out.get('estimate_label')}.")
            if out.get("projected_gph") is not None:
                lines.append(f"- Projected with what you still hold: {format_copper(out['projected_gph'])}/h (estimate).")
            elif out.get("projected_reason"):
                lines.append(f"- No projection: {out['projected_reason']}.")
            lines.append("Realised and estimated gold per hour are kept apart: never add them up.")
        elif name == "list_farms":
            top = out.get("top") or []
            if top:
                lines.append("Best farms from your recorded sessions (estimates: loot valued at today's prices):")
            else:
                lines.append("No farming sessions recorded yet, so I can't rank farms from real data (missing). Use /gi "
                             "start and /gi stop in game to record sessions.")
            for z in top:
                real = (f"; actually came in {format_copper(z['realized_gph'])}/h"
                        if z.get("realized_gph") is not None else "; no sales matched yet")
                lines.append(f"- {z['zone']}: median {format_copper(z['median_net_gph'])}/h net (estimate) over "
                             f"{z['sessions']} session(s), {z['hours']} h recorded{real}; {trust(z)}{_marks(z)}.")
                recs.append(_rec("farm", z["zone"], z["zone"], gph=z.get("median_net_gph"), conf=z.get("conf")))
            if top and sum(z.get("sessions") or 0 for z in top) < 3 * len(top):
                lines.append("Drop rates and gold per hour rest on very few sessions: treat them as provisional, "
                             "low-confidence estimates.")
            ses = [x for x in out.get("sessions") or [] if x.get("realised_gph_so_far") is not None]
            if ses and re.search(r"\breali[sz]ed\b|\bactually\b", question, re.I):
                lines.append("Per session, what actually came in vs the estimate (kept apart):")
                for x in ses[:5]:
                    lines.append(f"- Session {x['session_id']} ({x.get('zone')}): actually {format_copper(x['realised_gph_so_far'])}/h; "
                                 f"estimate {format_copper(x.get('estimate_gph'))}/h.")
            if any(z.get("above_your_level") for z in top):
                lines.append(f"Farms marked above your level were recorded by a higher-level character; at level "
                             f"{out.get('your_level')} they may not be safe or possible.")
        elif name == "compare_strategies":
            rows = out.get("rows") or []
            if fu == "cheaper":
                rows = sorted(rows, key=lambda r: r.get("capital") or 0)
            if fu == "safer":
                rows = sorted(rows, key=lambda r: {"low": 0, "medium": 1, "high": 2}.get(r.get("risk"), 1))
            lines.append("Strategies side by side (estimates; " + out.get("ranking", "") + "):")
            for r in rows[:10]:
                money = (f"{format_copper(r['gold_per_hour'])}/h (recorded sessions)" if r.get("gold_per_hour") is not None
                         else f"profit {format_copper(r.get('profit'))}")
                lines.append(f"- {r['strategy']}: {r['name']} — {money}, capital {format_copper(r.get('capital'))}, risk "
                             f"{r.get('risk')}, confidence {r.get('confidence')}, {r.get('data_age')}"
                             f"{'; stale' if r.get('stale') else ''}; needs {', '.join(r.get('requirements') or []) or 'nothing special'}"
                             f"{_marks(r)}.")
                recs.append(_rec(r["strategy"], r["name"], r["name"], cost=r.get("capital"), profit=r.get("profit"),
                                 gph=r.get("gold_per_hour"), risk=r.get("risk"), conf=r.get("confidence")))
            for k, why in (out.get("missing") or {}).items():
                lines.append(f"- {k}: none to compare ({why}).")
        elif name == "get_strategy_knowledge":
            if out.get("available") is False or (out.get("missing") and not out.get("strategies")):
                lines.append(f"I can't answer that from the strategy knowledge base ({out.get('missing')}).")
                continue
            if plan_.topic == "no_data":
                lines.append("I have no drop-rate, respawn or coordinate data for WoW: Forever (missing), so I won't give "
                             "a number or a location: figures from other versions of the game don't apply here.")
            rows = out.get("strategies")
            if isinstance(rows, dict):                # the index: every strategy by evidence label
                by_label: dict[str, list[str]] = {}
                for sid, st in rows.items():
                    by_label.setdefault(str(st).split(": ", 1)[-1], []).append(sid.replace("_", " "))
                lines.append(f"Gold-making strategies by evidence (knowledge base updated {out.get('updated')}):")
                for lab in _EVIDENCE_ORDER:
                    if by_label.get(lab):
                        lines.append(f"- {lab}: {', '.join(by_label[lab])}.")
                lines.append("Ask about one of them for its mechanics, risks and sources.")
                continue
            for r in rows or []:
                lines.append(f"{r['strategy']}: status {r['status']} — evidence: {r['evidence']} "
                             f"(knowledge base updated {out.get('updated')}).")
                lines.append(f"- {r['explanation']}")
                for mech in r.get("mechanics") or []:
                    lines.append(f"- Mechanic: {mech}.")
                if r.get("risks"):
                    lines.append(f"- Risks: {'; '.join(r['risks'])}.")
                if r.get("data_required"):
                    lines.append(f"- Data it needs: {'; '.join(r['data_required'])}.")
                lines.append(f"- Checked {r['last_verified']} ({r['verified_by']})." if r.get("last_verified") else
                             "- Nothing about it has been checked on Forever yet.")
                if r.get("sources"):
                    lines.append(f"- Sources: {'; '.join(r['sources'])}.")
                recs.append(_rec("strategy", r["id"], r["strategy"]))
        elif name == "get_market_signals":
            shown = False
            for o in out.get("shortage") or []:
                shown = True
                price = (f"price {format_copper(o['price_now'])} vs usually {format_copper(o.get('price_typical'))}"
                         if o.get("price_now") else "none listed now" if o.get("out_of_stock") else "no current price")
                lines.append(f"- Short: {o.get('name') or o['item_key']}: {o.get('listed_now')} listed vs usually "
                             f"{o.get('typical_listed')}, {price}; sales estimate trust {o.get('demand_trust') or 'unknown'}; "
                             f"{trust(o)}{_demand_note(o)}.")
                recs.append(_rec("signal", o["item_key"], o.get("name"), price=o.get("price_now"), conf=o.get("confidence")))
            for o in out.get("dips") or []:
                shown = True
                lines.append(f"- Dip: {o.get('name') or o['item_key']}: now {format_copper(o.get('price_now'))} vs its "
                             f"average {format_copper(o.get('usual_price'))} ({_pct(o.get('below_average'))} below); "
                             f"{trust(o)}{_demand_note(o)}.")
                recs.append(_rec("signal", o["item_key"], o.get("name"), price=o.get("price_now"), conf=o.get("confidence")))
            for o in out.get("flow") or []:
                if not o.get("flow_flags"):
                    continue
                shown = True
                lines.append(f"- Supply flow ({', '.join(o['flow_flags'])}): {o.get('name') or o['item_key']} "
                             f"({o.get('listed_now')} listed now); {trust(o)}.")
            for o in out.get("demand_jumps") or []:
                shown = True
                moved = {"flat": "price not moved yet", "up": "price already up", "down": "price down",
                         "unknown": "price move unknown"}.get(str(o.get("price_state")), "price move unknown")
                lines.append(f"- Sales jump (speculative): {o.get('name') or o['item_key']}: about "
                             f"{o.get('sold_per_day_recent')} a day lately vs {o.get('sold_per_day_before')} before, "
                             f"{moved}; {trust(o)}{_demand_note(o)}.")
                recs.append(_rec("signal", o["item_key"], o.get("name"), conf=o.get("confidence")))
            if out.get("demand_jumps"):
                lines.append(f"Caveat: {out.get('demand_jumps_caveat')}.")
            for o in out.get("gaps") or []:
                shown = True
                lines.append(f"- Price gap (speculative, {o.get('status')}): {o.get('name') or o['item_key']}: "
                             f"{o.get('units')} units at about {format_copper(o.get('avg_cost'))} each, next price "
                             f"{format_copper(o.get('next_price'))}, profit if resold there "
                             f"{format_copper(o.get('profit_if_resold_at_next'))} (estimate); {trust(o, 'observed_at')}"
                             f"{_demand_note(o)}.")
                recs.append(_rec("signal", o["item_key"], o.get("name"), cost=o.get("cost"),
                                 profit=o.get("profit_if_resold_at_next")))
            if out.get("gaps"):
                lines.append("Price gaps are always speculative: the cheap layer may be bought or refilled before you act.")
            for o in out.get("breaks") or []:
                shown = True
                lines.append(f"- Structural break: {o.get('name') or o['item_key']}: {o.get('why')} — not a dip to buy; "
                             f"{trust(o, 'observed_at')}.")
            for k in ("shortage", "dips", "flow", "demand_jumps", "gaps", "breaks"):
                if out.get(f"{k}_missing"):
                    lines.append(f"{out[f'{k}_missing'][0].upper()}{out[f'{k}_missing'][1:]} (missing: nothing to act on).")
            if "flow" in out and not out.get("flow_missing") and not any(o.get("flow_flags") for o in out["flow"]):
                lines.append("No item is being dumped, building up or draining right now (no flagged supply flow).")
            if shown:
                lines.append("Signals are estimates from listings, not sales: check the item before buying.")
        elif name == "get_listing_depth":
            if not out.get("found", True):
                lines.append(f"I have no listings for '{out.get('query')}' at this house (missing).")
                continue
            c_ = out.get("confidence")
            lines.append(f"{out.get('name') or out.get('item_key')}: {out.get('units_listed')} listed "
                         f"(confidence {c_ if c_ is not None else 'unrated'}, {out.get('data_age')}"
                         f"{'; stale: not what is listed now' if out.get('stale') else ''}).")
            for n_, v in (out.get("cost_to_buy") or {}).items():
                lines.append(f"- Cheapest {n_}: " + (f"{format_copper(v['total'])} in all, {format_copper(v['avg'])} each on "
                                                     f"average, up to {format_copper(v['max_unit'])}" if v else
                                                     "fewer than that are listed"))
            if out.get("missing"):
                lines.append(f"Note: {out['missing']}.")
        elif name == "get_timing":
            if not out.get("found", True):
                lines.append(f"I have no price history for '{out.get('query')}' at this house (missing).")
                continue
            nm = out.get("name") or out.get("item_key")
            hrs: dict = out.get("hours") or {}
            wk: dict = out.get("weekdays") or {}
            if out.get("missing"):
                lines.append(f"{nm}: {out['missing']} (missing: {hrs.get('missing')}; weekdays: {wk.get('missing')}). "
                             "I won't guess a time.")
                continue
            lines.append(f"{nm}: timing from past prices ({out.get('data_age')}; a pattern, not a forecast):")
            bh: dict = hrs.get("best") or {}
            if bh.get("sell") or bh.get("buy"):
                for k, word in (("sell", "dearest"), ("buy", "cheapest")):
                    if bh.get(k):
                        lines.append(f"- Hour: {word} around {bh[k]['hour']}:00 {hrs.get('tz')} over {bh[k]['days']} day(s).")
            else:
                lines.append(f"- Hour of day: no reliable pattern ({hrs.get('missing') or 'the hours do not differ enough'}).")
            if wk.get("available"):
                lines.append(f"- Weekday: dearest on {wk['dearest_day']}, cheapest on {wk['cheapest_day']} "
                             f"over {wk.get('days_of_history')} day(s) of history.")
            else:
                lines.append(f"- Weekday: no pattern yet ({wk.get('missing')}).")
            recs.append(_rec("timing", out.get("item_key"), nm))
        elif name == "list_events":
            evs = out.get("events") or []
            if not evs:
                lines.append(f"No upcoming event in your calendar ({out.get('missing')}).")
            else:
                lines.append("Upcoming events (calendar entries):")
            for e in evs[:5]:
                d = e.get("days_until")
                when = "today" if d == 0 else f"in {d} day{'s' if d != 1 else ''}"
                lines.append(f"- {e.get('name')}: {when}{' (recurring)' if e.get('recurring') else ''}.")
            pb = out.get("playbook")
            if pb and pb.get("watch"):
                lines.append(f"- Watch for {pb.get('event')}: {', '.join(str(x) for x in pb['watch'])} ({pb.get('basis')}).")
            if evs:
                lines.append("What an event does to prices is speculative: an estimate from past releases, not a forecast.")
        elif name == "get_stock_health":
            sm = out.get("summary") or {}
            if out.get("missing") and not sm.get("items"):
                lines.append(f"I can't check your stock: {out['missing']} (missing data).")
                continue
            lines.append(f"Your stock at this house: {sm.get('items')} item(s) worth {format_copper(sm.get('value'))} "
                         f"({sm.get('data_age')}).")
            over, dead, aged = out.get("overstocked") or [], out.get("no_demand_seen") or [], out.get("aged") or []
            for r in over[:5]:
                lines.append(f"- Overstocked: {r.get('name')}: {r.get('qty')} held, worth {format_copper(r.get('value'))}, "
                             f"about {r.get('days_of_cover_you')} days of sales at your share ({r.get('data_age')}).")
                recs.append(_rec("stock", r.get("item_id"), r.get("name"), price=r.get("unit_value")))
            for r in dead[:3]:
                lines.append(f"- No demand seen: {r.get('name')}: {r.get('qty')} held ({r.get('data_age')}).")
            for a in aged[:3]:
                lines.append(f"- Aged {a.get('source')}: {a.get('name')}: {a.get('qty')} unsold for {a.get('days_held')} days"
                             + (f", cost {format_copper(a['cost'])}" if a.get("cost") is not None else "") + ".")
            if not over and not dead and not aged:
                lines.append("Nothing is overstocked, without demand or aged right now.")
            else:
                lines.append(f"({out.get('rules')}.) Selling more than the house buys in a day lowers the price: an estimate.")
            if out.get("missing"):
                lines.append(f"Note: {out['missing']} (missing).")
        elif name == "list_disenchants":
            rows = out.get("rows") or []
            if not rows:
                lines.append(f"No gear is worth buying to disenchant right now (missing: {out.get('missing')}).")
            else:
                lines.append(f"Gear to buy and disenchant ({out.get('table')}; speculative: yields on Forever are unconfirmed):")
            for o in rows[:5]:
                lines.append(f"- {o.get('name')}: buy {o.get('units')} at or below {format_copper(o.get('buy_below'))} (cost "
                             f"{format_copper(o.get('cost'))}), materials worth {format_copper(o.get('de_net'))} each after "
                             f"the cut, profit {format_copper(o.get('profit'))} (estimate), {trust(o)}{_marks(o)}.")
                recs.append(_rec("disenchant", o.get("item_key"), o.get("name"), cost=o.get("cost"), profit=o.get("profit"),
                                 conf=o.get("confidence")))
            if rows and out.get("has_enchanter") is False:
                lines.append("None of your characters at this house has Enchanting recorded.")
        elif name == "list_shuffles":
            rows = out.get("shuffles") or []
            if not rows:
                lines.append(f"No shuffle to show ({out.get('missing')}).")
            else:
                lines.append("Conversions with recipes you know (profit per run after the cut; estimates):")
            for o in rows[:5]:
                sells = ", ".join(str(x.get("name")) for x in o.get("sells") or [])
                lines.append(f"- {o.get('name')} → {sells}: spend {format_copper(o.get('spend_per_run'))}, profit "
                             f"{format_copper(o.get('profit_per_run'))} per run, ROI {_pct(o.get('roi'))}, "
                             f"{', '.join(o.get('professions') or []) or 'no profession'}; {trust(o)}{_marks(o)}.")
                recs.append(_rec("shuffle", o.get("start_item"), o.get("name"), cost=o.get("spend_per_run"),
                                 profit=o.get("profit_per_run"), conf=o.get("confidence")))
        elif name == "get_watchlist":
            rows = out.get("watchlist") or []
            if not rows:
                lines.append("Your watchlist is empty (missing: add items on their item page).")
            else:
                lines.append("Your watchlist:")
            for r in rows[:10]:
                lines.append(f"- {r.get('name') or r['item_key']}: " +
                             (f"{format_copper(r['value'])} each ({'live scan' if r.get('live') else 'last price seen'}; "
                              f"{r.get('data_age')}{'; stale' if r.get('stale') else ''})" if r.get("value") is not None
                              else "no price at that house (missing)") + ".")
        elif name == "get_alerts":
            pa, deals = out.get("price_alerts") or [], out.get("deals") or []
            if not pa and not deals:
                lines.append(f"No alerts to show ({out.get('missing')}).")
            for a in pa[:5]:
                lines.append(f"- Price alert: {a.get('name') or a.get('item_key')} {a.get('direction')} "
                             f"{format_copper(a.get('threshold_price'))}{'' if a.get('active') else ' (off)'}.")
            for d_ in deals[:5]:
                lines.append(f"- Deal alert ({d_.get('data_age')}): {d_.get('alert')}"
                             + (f": {d_['alert_detail']}" if d_.get("alert_detail") else "") + ".")
            if deals:
                lines.append("A deal alert describes the market when it fired: check the current price first.")
        elif name == "get_vendor_price":
            if not out.get("found", True):
                lines.append(f"I have no item named '{out.get('query')}' in your data (missing).")
                continue
            if out.get("vendor_sell") is None:
                lines.append(f"{out.get('name')}: no vendor price recorded (missing).")
            elif out.get("verification") == "verified":
                lines.append(f"{out.get('name')}: a vendor pays {format_copper(out['vendor_sell'])} each — verified on "
                             f"Forever by your game client ({out.get('data_age')}); a hotfix can still change it.")
            else:
                lines.append(f"{out.get('name')}: a vendor reportedly pays {format_copper(out['vendor_sell'])} each, but "
                             f"that price is unverified ({out.get('doubt') or 'from the game files, not confirmed by your client'}).")
                lines.append("- It cannot support a recommendation: I won't suggest an AH-to-vendor trade on it "
                             "(speculative until your client confirms it).")
        elif name == "get_data_health":
            if "houses" in out:
                hs = out.get("houses") or []
                if not hs:
                    lines.append(f"House mapping: {out.get('missing')} (missing).")
                for h in hs[:8]:
                    lines.append(f"- {h.get('house')}: {h.get('status')} — {h.get('text')}.")
                lines.append("I can only read the mapping status: confirming or undoing a mapping is your decision, "
                             "made in Settings (Blizzard houses), never mine.")
            else:
                st = out.get("status")
                lines.append(f"Shared-data pipeline: {st}" + (" (not everything could be checked: unknown is not healthy)"
                                                              if st == "unknown" else "") + ".")
                for r_ in (out.get("reasons") or [])[:4]:
                    lines.append(f"- {r_}.")
                if out.get("unknown"):
                    lines.append(f"- Unknown (missing): {', '.join(out['unknown'][:6])}.")
        elif name == "build_gold_plan":
            _plan_lines(out, lines, recs)
        elif name == "ledger_summary":
            if "range" in out:
                lines.append(f"Last {args.get('days', 7)} days (observed): income {format_copper(out['range']['income'])}, "
                             f"expenses {format_copper(out['range']['expense'])}, net {format_copper(out['range']['net'])}.")
        elif name == "list_gold_guides":
            gs = out.get("guides") or []
            if not gs:
                lines.append("No gold guides found for that topic (missing).")
            for g in gs[:5]:
                lines.append(f"- {g.get('title')} by {g.get('creator')} ({g.get('category')}"
                             f"{', AVOID: exploit/banned' if g.get('status') == 'exploit_banned' else ''}): {g.get('summary') or ''}")
    ws_answered = False
    if fu and plan_.ws and outputs:
        from .workset import followup as ws_followup, rows_of
        src = next(((n, o) for n, _, o in outputs if n == plan_.ws.get("tool")), None)
        if src is not None and fu not in _OWN.get(src[0], ()) and src[0] != "build_gold_plan":
            ch = by.get("get_character") if isinstance(by.get("get_character"), dict) else None
            extra, shown_rows = ws_followup(fu, plan_.ws, rows_of(*src), bankroll=plan_.bankroll, character=ch)
            if extra:
                lines.extend(extra)
                plan_.ws_rows = shown_rows
                ws_answered = True
                for r in shown_rows:
                    recs.append(_rec(str(r.get("kind")), r.get("id"), r.get("name"), cost=r.get("cost"),
                                     profit=r.get("profit"), conf=r.get("conf")))
    if not lines:
        lines.append("I answer from your imported data. Ask about an item's price, flips, crafts, farming, or a capital plan.")
    if plan_.topic == "gaps":
        lines.append("Whatever is marked missing above stays missing in my answers: I don't fill gaps with guesses.")
    if "get_character" in by and len(by) == 1 and (by["get_character"] or {}).get("selected", True):
        lines.append("Ask about an item's price, a recipe, flips, crafts, farming, or what to do with an amount of gold.")
    if fu and last and not recs and not ws_answered:
        lines.append("(I couldn't match that to your previous answer's suggestions.)")
    lines.append("All profit figures are estimates based on recorded market data, not guarantees.")
    return "\n".join(lines), recs
