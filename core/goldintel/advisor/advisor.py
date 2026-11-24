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
1. Use ONLY numbers that appear in tool results from this conversation turn. Never use prior knowledge
   for prices, drop rates, profits or recipes. If data is missing or stale, say so plainly.
2. For every recommendation give: what to do, why, expected investment, expected revenue, expected net
   profit, time commitment, market risk, data freshness (observed_at), and confidence.
3. Distinguish OBSERVED data (scans, recorded sessions) from ESTIMATES (projections, demand estimates).
4. Never claim a purchase, sale or transaction happened unless the ledger tool shows it.
5. Profits are estimates, never guarantees. Respect the character's level, faction, professions and capital.
Money is in copper in tool results (1g = 10000c); present it as g/s/c."""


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
        return {"item_key": key, "name": a["name"], "market_value": a["market_value"], "live": a["live"],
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
                                            "est_days_to_sell")}
        return {"best": [slim(r) for r in c["best_immediate"][:limit]],
                "unprofitable_count": len(c["unprofitable"]), "incomplete_count": len(c["incomplete"]),
                "undervalued_materials": c["undervalued_materials"][:limit],
                "recipes_considered": c["recipes_considered"], "item_names": c["item_names"]}

    def list_farms(limit: int = 5):
        f = svc.farming(need_market())
        return {"top": f["rankings"]["highest_gph"][:limit], "note": f["rankings"]["note"],
                "sessions_recorded": len(f["sessions"])}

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
        Tool("list_crafts", "Most profitable crafts for the selected character, undervalued materials.",
             {"limit": {"type": "integer"}}, list_crafts),
        Tool("list_farms", "Farming zones ranked by OBSERVED gold per hour from recorded sessions.",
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
_MONEY = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k\s*)?(g|gold|s|silver|c|copper)\b", re.I)


def extract_amounts(text: str) -> list[tuple[str, int]]:
    out = []
    i = 0
    while i < len(text):
        m = _MONEY.search(text, i)
        if not m:
            break
        # merge sequences like '12g 5s 3c'
        total, span_start, end = 0, m.start(), m.end()
        cur = m
        while cur:
            num = float(cur.group(1).replace(",", "")) * (1000 if cur.group(2) else 1)
            unit = cur.group(3).lower()[0]
            total += num * {"g": 10000, "s": 100, "c": 1}[unit]
            end = cur.end()
            nxt = _MONEY.match(text, end + (1 if end < len(text) and text[end] == " " else 0))
            cur = nxt if nxt and nxt.group(3).lower()[0] != unit else None
        out.append((text[span_start:end], int(round(total))))
        i = end
    return out


def _numbers(obj: Any, acc: set[int]) -> set[int]:
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        acc.add(int(round(obj)))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers(v, acc)
    return acc


def _matches(copper: int, n: int) -> bool:
    """An amount is grounded if it equals a tool number, or is that number rounded for display
    (to whole gold or whole silver), allowing 0.5% relative slack for 'k' abbreviations."""
    if abs(copper - n) <= max(1, 0.005 * abs(n)):
        return True
    if copper % 10000 == 0 and abs(n - copper) < 10000:
        return True
    if copper % 100 == 0 and abs(n - copper) < 100:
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


# ── advisor ────────────────────────────────────────────────────────────────
class Advisor:
    MAX_TOOL_ROUNDS = 5

    def __init__(self, svc: Services, provider: Provider | None = None) -> None:
        self.svc, self.provider = svc, provider

    def _save(self, conv: str, role: str, content: str, tool_json: Any = None) -> None:
        self.svc.repo.conn.execute(
            "INSERT INTO advisor_message (conversation_id, role, content, tool_json, created_at) VALUES (?,?,?,?,?)",
            (conv, role, content, json.dumps(tool_json, default=str) if tool_json is not None else None, now_ms()))
        self.svc.repo.commit()

    def history(self, conv: str) -> list[dict]:
        return self.svc.repo.query("SELECT role, content, tool_json, created_at FROM advisor_message "
                                   "WHERE conversation_id=? ORDER BY msg_id", (conv,))

    def ask(self, question: str, *, conversation_id: str | None = None, character_id: int | None = None,
            market_id: str | None = None, profile: str = "balanced") -> dict:
        conv = conversation_id or uuid.uuid4().hex
        question = question.strip()[:2000]
        if not question:
            raise ValueError("empty question")
        self._save(conv, "user", question)
        tools = build_tools(self.svc, market_id, character_id, profile)
        results: list[Any] = []
        calls_made: list[dict] = []
        if self.provider is None:
            text = self._rule_based(question, tools, results, calls_made, profile)
            mode = "rule_based"
        else:
            from ..sources.http import HttpError
            from .providers import ToolsUnsupported
            try:
                if getattr(self.provider, "supports_tools", True):
                    try:
                        text = self._llm(question, conv, tools, results, calls_made)
                        mode = "llm"
                    except ToolsUnsupported:
                        self.provider.supports_tools = False
                        results.clear(); calls_made.clear()
                        text, mode = self._context_mode(question, tools, results, calls_made, profile)
                else:
                    text, mode = self._context_mode(question, tools, results, calls_made, profile)
            except (HttpError, OSError, ValueError, KeyError) as e:
                # model unreachable or returned something unusable: answer from the data directly
                results.clear(); calls_made.clear()
                reason = "isn't running or reachable" if isinstance(e, OSError) else f"returned an error ({e})"
                text = (f"(The AI model {reason}, so this answer comes straight from your data.)\n"
                        + self._rule_based(question, tools, results, calls_made, profile))
                mode = "rule_based_fallback"
        text, unverified = ground(text, results)
        self._save(conv, "assistant", text, {"tool_calls": calls_made, "unverified": unverified})
        return {"conversation_id": conv, "answer": text, "mode": mode, "tool_calls": calls_made,
                "grounding": {"checked": True, "unverified": unverified}}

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
        messages = prior if prior and prior[-1]["content"] == question else prior + [{"role": "user", "content": question}]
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
                                 "content": json.dumps(out, default=str)[:60_000]})
        return "I could not finish the analysis within the tool-call limit. Please narrow the question."

    def _context_mode(self, question, tools, results, calls_made, profile) -> tuple[str, str]:
        """For models without tool calling: fetch the data ourselves (same routing as the
        rule-based advisor), then let the model write the answer from that data only."""
        draft = self._rule_based(question, tools, results, calls_made, profile)
        data = json.dumps(results, default=str)[:40_000]
        prompt = (f"{question}\n\nDATA FROM THE USER'S GOLD INTEL DATABASE (JSON; money in copper):\n{data}\n\n"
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

        def fresh(ts):
            if not ts:
                return "unknown time"
            mins = (self.svc.clock() - ts) / 60000
            return f"{mins:.0f} min ago" if mins < 120 else f"{mins / 60:.1f} h ago"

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
                                     f" profit {format_copper(a['expected_profit'])}, risk {a['risk']}")
            f = self._call(tools, "list_flips", {"limit": 5}, results, calls)
            opps = f.get("opportunities") if isinstance(f, dict) else None
            if opps:
                lines.append(f"Top flips ({f['strategy']} strategy, after the AH cut):")
                for o in opps:
                    lines.append(f"- {o.get('name') or o['item_key']}: buy {o['units_available']} at or below "
                                 f"{format_copper(o['buy_below'])} (cost {format_copper(o['acquisition_cost'])}), "
                                 f"expected net {format_copper(o['expected_net_profit'])}, ROI {o['roi']:.0%}, "
                                 f"risk {o['risk']}, data {fresh(o['data_as_of'])}, confidence {o['confidence']:.2f}.")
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
                                 f"data {fresh(r['data_as_of'])}, confidence {r['confidence']:.2f}.")
            else:
                lines.append("I have no profitable, fully priced recipes. Open your profession windows in game so the "
                             "addon records your recipes, and scan the Auction House.")
        if any(w in ql for w in ("farm", "gold per hour", "gph", "level")):
            fm = self._call(tools, "list_farms", {"limit": 5}, results, calls)
            top = fm.get("top") if isinstance(fm, dict) else None
            if top:
                lines.append("Best farms from your recorded sessions (observed):")
                for z in top:
                    lines.append(f"- {z['zone']}: median {format_copper(z['median_net_gph'])}/h net estimate over "
                                 f"{z['sessions']} session(s), {z['hours']} h recorded.")
            else:
                lines.append("No farming sessions recorded yet, so I can't rank farms from real data. Use /gi start and "
                             "/gi stop in game to record sessions.")
        if not lines:
            ch = self._call(tools, "get_character", {}, results, calls)
            led = self._call(tools, "ledger_summary", {"days": 7}, results, calls)
            lines.append("I answer from your imported data. Ask about flips, crafts, farming, or a capital plan.")
            if isinstance(led, dict) and "range" in led:
                lines.append(f"Last 7 days (observed): income {format_copper(led['range']['income'])}, "
                             f"expenses {format_copper(led['range']['expense'])}, net {format_copper(led['range']['net'])}.")
        lines.append("All profit figures are estimates based on recorded market data, not guarantees.")
        return "\n".join(lines)
