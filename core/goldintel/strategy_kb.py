"""The strategy knowledge base: which gold-making strategies are verified for WoW: Forever, and on what evidence.

data/strategy_kb.json (versioned: {"format": 1, "updated": "YYYY-MM-DD", "strategies": [...]}) is a record of
what was checked and when, with sources; it holds no prices. It is validated strictly when loaded: a malformed
file raises StrategyKBError (every problem listed) and the advisor then runs without it and says so. A source is a
web page ({"url": "https://...", "accessed": date}) or a document of this repository ({"doc": "docs/NAME.md",
"accessed": date}, an internal source such as the demand model's notes), never both.

The advisor's evidence labels come from here (evidence_class), never from the model:
  verified on Forever        status `verified` (a Forever mechanic checked in the client or the data)
  supported by current data  status `data-supported`
  general principle          scope `general` (a trading principle, not a Forever mechanic)
  speculative                status `plausible`, `unverified` or `hypothesis`
  not applicable on Forever  status `inapplicable`
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any

FORMAT = 1
CATEGORIES = ("ah_trading", "crafting", "gathering", "intelligence", "capital")
STATUSES = ("hypothesis", "unverified", "plausible", "verified", "data-supported", "inapplicable")
MECHANIC_STATUSES = ("verified", "reported", "unknown")
CAPITAL = ("low", "medium", "high")
SCOPES = ("forever", "general")
REQUIRED = ("id", "name", "category", "explanation", "mechanics", "items", "professions", "capital", "data_required",
            "risks", "sources", "status", "last_verified", "verified_by", "detector", "invalidated_by")
_LISTS = ("mechanics", "items", "professions", "data_required", "risks", "sources", "invalidated_by")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"[a-z][a-z0-9_]{2,63}")

VERIFIED, DATA, PRINCIPLE, SPECULATIVE, INAPPLICABLE = (
    "verified on Forever", "supported by current data", "general principle", "speculative",
    "not applicable on Forever")
EVIDENCE_CLASSES = (VERIFIED, DATA, PRINCIPLE, SPECULATIVE)       # the labels a recommendation may carry
# the service function that detects a strategy -> the advisor tool (and argument) that reads it
DETECTOR_TOOL = {"flips": "list_flips", "cross_ah": "list_cross_ah_flips", "vendor_flips_both": "list_vendor_flips",
                 "signals_shortage": "get_market_signals", "disenchant_finder": "list_disenchants",
                 "upcoming_events": "list_events", "cooldown_crafts": "list_crafts kind=cooldown",
                 "signals_gaps": "get_market_signals kind=gaps",
                 "signals_demand_jumps": "get_market_signals kind=demand_jumps"}
# an internal source: a document of this repository (docs/*.md), cited by its path, never a web page
_DOC_PATH = re.compile(r"docs/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.md")


class StrategyKBError(ValueError):
    """data/strategy_kb.json is missing or malformed; the message lists what is wrong."""


def source_text(src: dict) -> str:
    """One source as the advisor cites it: the url, or the internal document's path, with the date it was read."""
    where = src.get("url") or f"{src.get('doc')} (internal document)"
    return f"{where} (accessed {src.get('accessed')})"


def evidence_class(entry: dict) -> str:
    st = entry.get("status")
    if st == "inapplicable":
        return INAPPLICABLE
    if entry.get("scope") == "general":
        return PRINCIPLE
    return {"verified": VERIFIED, "data-supported": DATA}.get(str(st), SPECULATIVE)


def _date_ok(v: Any) -> bool:
    return isinstance(v, str) and _DATE.fullmatch(v) is not None


def problems(doc: Any) -> list[str]:
    """Everything wrong with a knowledge-base document ([] when it is valid)."""
    if not isinstance(doc, dict):
        return ["the file is not a JSON object"]
    out: list[str] = []
    if doc.get("format") != FORMAT:
        out.append(f"format must be {FORMAT} (got {doc.get('format')!r})")
    if not _date_ok(doc.get("updated")):
        out.append("updated must be a YYYY-MM-DD date")
    rows = doc.get("strategies")
    if not isinstance(rows, list) or not rows:
        return out + ["strategies must be a non-empty list"]
    seen: set[str] = set()
    for i, s in enumerate(rows):
        if not isinstance(s, dict):
            out.append(f"strategies[{i}] is not an object")
            continue
        sid = s.get("id")
        w = f"strategy {sid!r}" if isinstance(sid, str) else f"strategies[{i}]"
        missing = [k for k in REQUIRED if k not in s]
        if missing:
            out.append(f"{w}: missing field(s) {', '.join(missing)}")
        extra = sorted(set(s) - set(REQUIRED) - {"scope"})
        if extra:
            out.append(f"{w}: unknown field(s) {', '.join(extra)}")
        if not isinstance(sid, str) or not _ID.fullmatch(sid):
            out.append(f"{w}: id must be lower_snake_case text")
        elif sid in seen:
            out.append(f"{w}: duplicate id")
        else:
            seen.add(sid)
        for k in ("name", "explanation"):
            if k in s and (not isinstance(s[k], str) or not s[k].strip()):
                out.append(f"{w}: {k} must be non-empty text")
        if "category" in s and s["category"] not in CATEGORIES:
            out.append(f"{w}: category must be one of {', '.join(CATEGORIES)}")
        if "status" in s and s["status"] not in STATUSES:
            out.append(f"{w}: status must be one of {', '.join(STATUSES)}")
        if "capital" in s and s["capital"] not in CAPITAL:
            out.append(f"{w}: capital must be one of {', '.join(CAPITAL)}")
        if "scope" in s and s["scope"] not in SCOPES:
            out.append(f"{w}: scope must be one of {', '.join(SCOPES)}")
        for k in _LISTS:
            if k in s and not isinstance(s[k], list):
                out.append(f"{w}: {k} must be a list")
        for k in ("items", "professions", "data_required", "risks", "invalidated_by"):
            if isinstance(s.get(k), list) and not all(isinstance(x, str) and x.strip() for x in s[k]):
                out.append(f"{w}: {k} must hold text values")
        mechanics: list = s["mechanics"] if isinstance(s.get("mechanics"), list) else []
        sources: list = s["sources"] if isinstance(s.get("sources"), list) else []
        for j, m in enumerate(mechanics):
            if not isinstance(m, dict) or not all(isinstance(m.get(k), str) and m[k].strip() for k in ("name", "evidence")):
                out.append(f"{w}: mechanics[{j}] needs name and evidence")
            elif m.get("status") not in MECHANIC_STATUSES:
                out.append(f"{w}: mechanics[{j}].status must be one of {', '.join(MECHANIC_STATUSES)}")
        for j, src in enumerate(sources):
            if not isinstance(src, dict):
                out.append(f"{w}: sources[{j}] is not an object")
                continue
            url, doc_ = src.get("url"), src.get("doc")
            if doc_ is not None:
                if url is not None:
                    out.append(f"{w}: sources[{j}] has both a url and a doc: give one")
                elif not isinstance(doc_, str) or not _DOC_PATH.fullmatch(doc_) or ".." in doc_:
                    out.append(f"{w}: sources[{j}].doc must be a repository path docs/<name>.md")
            elif not isinstance(url, str) or not re.match(r"https?://\S+$", url):
                out.append(f"{w}: sources[{j}] needs an http(s) url (or a doc: docs/<name>.md for an internal source)")
            if not _date_ok(src.get("accessed")):
                out.append(f"{w}: sources[{j}] needs an accessed date (YYYY-MM-DD)")
        if "last_verified" in s and s["last_verified"] is not None and not _date_ok(s["last_verified"]):
            out.append(f"{w}: last_verified must be a YYYY-MM-DD date or null")
        for k in ("verified_by", "detector"):
            if k in s and s[k] is not None and (not isinstance(s[k], str) or not s[k].strip()):
                out.append(f"{w}: {k} must be text or null")
        if s.get("status") in ("verified", "data-supported") and not (s.get("last_verified") and s.get("verified_by")):
            out.append(f"{w}: status {s.get('status')} needs last_verified and verified_by")
    return out


def validate(doc: Any) -> dict:
    """The document, or StrategyKBError listing every problem."""
    errs = problems(doc)
    if errs:
        raise StrategyKBError("strategy knowledge base is malformed: " + "; ".join(errs[:8])
                              + (f"; and {len(errs) - 8} more" if len(errs) > 8 else ""))
    return doc


def parse(text: str) -> dict:
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise StrategyKBError(f"strategy knowledge base is not valid JSON: {e}") from None
    return validate(doc)


_LOCK = threading.Lock()
_DOC: dict | None = None


def load(path: str | None = None) -> dict:
    """The validated knowledge base: the bundled file (read once per process), or the file at `path`.
    Raises StrategyKBError when it is missing or malformed."""
    global _DOC
    if path is not None:
        try:
            with open(path, encoding="utf-8") as f:
                return parse(f.read())
        except OSError as e:
            raise StrategyKBError(f"strategy knowledge base can't be read: {e}") from None
    with _LOCK:
        if _DOC is None:
            from importlib import resources
            try:
                text = resources.files("goldintel").joinpath("data/strategy_kb.json").read_text(encoding="utf-8")
            except (OSError, ModuleNotFoundError) as e:
                raise StrategyKBError(f"strategy knowledge base can't be read: {e}") from None
            _DOC = parse(text)
        return _DOC


def find(doc: dict, *, id: str | None = None, category: str | None = None, status: str | None = None) -> list[dict]:  # noqa: A002
    return [s for s in doc["strategies"]
            if (id is None or s["id"] == id) and (category is None or s["category"] == category)
            and (status is None or s["status"] == status)]


def get(doc: dict, sid: str) -> dict | None:
    return next((s for s in doc["strategies"] if s["id"] == sid), None)


_STOP = {"the", "and", "for", "with", "not", "are", "you", "can", "does", "this", "that", "right", "before", "buy",
         "sell", "price", "prices", "gold", "strategy", "strategies", "verified", "forever", "work", "works", "wow",
         "from", "what", "your", "have", "items", "item", "market", "data", "house", "usual", "below", "same", "day"}


def _tokens(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOP}


def match(doc: dict, question: str) -> str | None:
    """The id of the strategy a question names (words of its id and name), or None when none stands out."""
    q = _tokens(question)
    scored: list[tuple[float, dict]] = []
    for s in doc["strategies"]:
        idw = _tokens(s["id"].replace("_", " "))
        hit = q & (idw | _tokens(s["name"]))
        if hit:
            scored.append((len(hit) + 0.5 * len(q & idw) + (1.0 if idw and idw <= q else 0.0), s))
    if not scored:
        return None
    top = max(sc for sc, _ in scored)
    best = [s for sc, s in scored if sc == top]
    if len(best) > 1:                                # a tie: the strategy that applies on Forever, if only one does
        best = [s for s in best if s["status"] != "inapplicable"]
    return best[0]["id"] if len(best) == 1 and top >= 1.5 else None
