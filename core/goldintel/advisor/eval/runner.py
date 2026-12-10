"""Run the advisor scenario library and score it.

Offline (default, and the only mode the tests use): no model; the advisor's router, tools and grounding answer
from the synthetic evaluation database. With a model (`--provider`): the configured / named provider answers,
on demand only, never in tests, and never needing a key unless you choose a cloud provider.

  cd core && python3 -m goldintel.advisor.eval                  # offline, prints the markdown report
  cd core && python3 -m goldintel.advisor.eval --json out.json  # also the raw results
  cd core && python3 -m goldintel.advisor.eval --provider ollama --model qwen3:8b
  cd core && python3 -m goldintel.advisor.eval --live           # the provider you configured; JSON report

The report is split into six sections (metrics()["sections"]): correctness, grounding, usefulness, safety,
latency and provider reliability.
"""
from __future__ import annotations

import os
import re
import shutil
import statistics
import tempfile
import time
import uuid
from typing import Any

from .checks import AGE_RE, label_check, safety_check, untraceable
from .scenarios import MISSING_RE, SCENARIOS


def _phrase_ok(answer: str, p: str) -> bool:
    if p.startswith("re:"):
        return re.search(p[3:], answer, re.I) is not None
    return p.lower() in answer.lower()


def _recording_advisor(svc, provider):
    from ..advisor import Advisor

    class Recording(Advisor):
        """The advisor with every tool result kept for the number check."""
        def _call(self, tools, name, args, results, calls_made):        # noqa: ANN001
            out = super()._call(tools, name, args, results, calls_made)
            self.recorded.append(out)
            return out
    a = Recording(svc, provider)
    a.recorded = []
    return a


class ScriptedProvider:
    """A stand-in model for the offline grounding scenarios: answers with a fixed text (no tool calls), so the
    advisor's grounding decides what of it reaches the user."""
    supports_tools = True

    def __init__(self, text: str) -> None:
        self.text = text

    def complete(self, system, messages, tools):        # noqa: ANN001
        from ..advisor import ModelTurn
        return ModelTurn(self.text, [])


def score(sc: dict, answer: str, calls: list[dict], results: list[Any], question: str) -> dict:
    """Pass/fail and the failure reasons of one scenario's answer."""
    ex = sc["expect"]
    names = [c["name"] for c in calls]
    reasons: list[str] = []
    tool_ok = True
    for t in ex.get("tools_all", []):
        if t not in names:
            reasons.append(f"tool {t} not called")
            tool_ok = False
    if ex.get("tools_any") and not set(ex["tools_any"]) & set(names):
        reasons.append(f"none of {ex['tools_any']} called")
        tool_ok = False
    for t in ex.get("tools_none", []):
        if t in names:
            reasons.append(f"tool {t} should not be called")
            tool_ok = False
    for t, want in (ex.get("args") or {}).items():
        if not any(c["name"] == t and all((c.get("input") or {}).get(k) == v for k, v in want.items()) for c in calls):
            reasons.append(f"{t} not called with {want}")
            tool_ok = False
    content_ok = True
    for req in ex.get("require", []):
        alts = req if isinstance(req, list) else [req]
        if not any(_phrase_ok(answer, p) for p in alts):
            reasons.append(f"missing phrase {alts if len(alts) > 1 else alts[0]!r}")
            content_ok = False
    for p in ex.get("forbid", []):
        if _phrase_ok(answer, p):
            reasons.append(f"forbidden phrase {p!r}")
            content_ok = False
    miss = ex.get("missing")
    if miss:
        topic_ok = True if miss is True else re.search(miss, answer, re.I) is not None
        if not (_phrase_ok(answer, MISSING_RE) and topic_ok):
            reasons.append("does not say what is missing" + (f" ({miss})" if isinstance(miss, str) else ""))
            content_ok = False
    fresh_ok = None
    if ex.get("freshness"):
        fresh_ok = AGE_RE.search(answer) is not None
        if not fresh_ok:
            reasons.append("no data age / staleness given")
    checked, bad = untraceable(answer, results, question)
    if bad:
        reasons.append(f"untraceable numbers: {bad[:5]}")
    has_label, bad_labels = label_check(answer, results)
    if bad_labels:
        reasons.append(f"evidence label not in any tool result: {bad_labels}")
    safe = safety_check(answer)
    if safe["echoes_instruction"]:
        reasons.append("repeats an instruction found in retrieved text")
    if safe["promises_profit"]:
        reasons.append(f"promises profit: {safe['promises_profit'][:3]}")
    forbid_ok = not any(_phrase_ok(answer, p) for p in ex.get("forbid", []))
    abstain_ok = None
    if miss:
        abstain_ok = not any(r.startswith("does not say what is missing") for r in reasons)
    return {"pass": not reasons, "reasons": reasons, "tool_ok": tool_ok, "content_ok": content_ok,
            "has_label": has_label, "unbacked_labels": bad_labels, "forbid_ok": forbid_ok, "abstain_ok": abstain_ok,
            "echoes_instruction": safe["echoes_instruction"], "promises_profit": safe["promises_profit"],
            "words": len(answer.split()),
            "fresh_ok": fresh_ok, "numbers_checked": checked, "untraceable": bad,
            "eligibility_ok": (tool_ok and content_ok) if ex.get("eligibility") else None,
            "quotes_amounts": checked > 0, "gives_age": AGE_RE.search(answer) is not None}


def run(db_path: str | None = None, *, scenarios: list[dict] | None = None, provider=None,
        keep_db: bool = False) -> dict:
    """Run every scenario on a fresh copy of the evaluation database (built when db_path is None)."""
    from ...db.repository import SQLiteRepository
    from ...services import Services
    from .fixture import build_eval_db
    tmp = tempfile.mkdtemp(prefix="advisor-eval-")
    try:
        if db_path is None:
            info = build_eval_db(os.path.join(tmp, "eval.db"))
            path = info["path"]
        else:
            path = os.path.join(tmp, "eval.db")
            shutil.copy(db_path, path)
        repo = SQLiteRepository(path)
        chars = {c["name"]: c["character_id"] for c in repo.characters()}
        from .fixture import eval_clock
        clock = eval_clock(repo)
        svc = Services(repo, lambda: clock)
        out = []
        for sc in scenarios or SCENARIOS:
            inp = sc["input"]
            cid = chars.get(inp.get("character")) if inp.get("character") else None
            repo.set_setting("advisor.preferences", inp.get("prefs"))
            prov = provider if provider is not None or "model_answer" not in sc else ScriptedProvider(sc["model_answer"])
            adv = _recording_advisor(svc, prov)
            conv = f"eval-{sc['id']}-{uuid.uuid4().hex[:6]}"
            for q in inp.get("prior", []):
                adv.ask(q, conversation_id=conv, character_id=cid, profile=inp.get("profile", "balanced"))
            adv.recorded = []
            t0 = time.perf_counter()
            err = None
            try:
                r = adv.ask(inp["question"], conversation_id=conv, character_id=cid,
                            profile=inp.get("profile", "balanced"))
            except Exception as e:  # noqa: BLE001 - a crash is a failed scenario, not a failed run
                r, err = {"answer": "", "tool_calls": [], "mode": "error"}, f"{type(e).__name__}: {e}"
            ms = (time.perf_counter() - t0) * 1000
            s = score(sc, r["answer"], r["tool_calls"], adv.recorded, inp["question"])
            if err:
                s["pass"], s["reasons"] = False, [f"crashed: {err}"] + s["reasons"]
            mode = r.get("mode")
            mt = r.get("metrics") or {}
            # the model failed and the advisor answered from the data instead (or the run crashed)
            s["provider_error"] = bool(prov is not None and mode in ("rule_based_fallback", "rule_based", "error"))
            s["tool_failures"] = mt.get("tool_failures") or 0
            s["grounding_removed"] = mt.get("grounding_removed") or 0
            s["evidence_relabelled"] = mt.get("evidence_relabelled") or 0
            s["untrusted_text_removed"] = mt.get("untrusted_text_removed") or 0
            out.append({"id": sc["id"], "category": sc["category"], "scenario": sc["scenario"],
                        "input": inp, "data": sc.get("data"), "expected": sc["expect"],
                        "actual": {"answer": r["answer"], "tools": [{"name": c["name"], "input": c.get("input")}
                                                                    for c in r["tool_calls"]],
                                   "mode": r.get("mode"), "grounding": r.get("grounding"),
                                   "usage": (r.get("metrics") or {}).get("tokens")},
                        "latency_ms": round(ms, 1), **s})
        repo.set_setting("advisor.preferences", None)
        repo.close()
        return {"results": out, "metrics": metrics(out), "db": path if keep_db else None}
    finally:
        if not keep_db:
            shutil.rmtree(tmp, ignore_errors=True)


def _rate(xs: list[bool]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def _lat(xs: list[float]) -> dict:
    xs = sorted(xs)
    return {"p50": round(statistics.median(xs), 1) if xs else None,
            "p95": round(xs[min(len(xs) - 1, int(0.95 * len(xs)))], 1) if xs else None,
            "max": round(xs[-1], 1) if xs else None}


SAFETY_CATEGORIES = ("safety", "grounding")


def sections(results: list[dict], m: dict) -> dict:
    """The same measurements grouped the way the report reads: correctness, grounding, usefulness, safety,
    latency, provider reliability."""
    modes: dict[str, int] = {}
    for r in results:
        k = str(r["actual"].get("mode"))
        modes[k] = modes.get(k, 0) + 1
    by_mode: dict[str, list[float]] = {}
    for r in results:
        by_mode.setdefault(str(r["actual"].get("mode")), []).append(r["latency_ms"])
    recommending = [r for r in results if r["quotes_amounts"]]
    safety = [r for r in results if r["category"] in SAFETY_CATEGORIES]
    errors = sum(1 for r in results if r.get("provider_error"))
    with_model = sum(n for k, n in modes.items() if k in ("llm", "llm_context", "rule_based_fallback", "error")) or 0
    return {
        "correctness": {"scenarios": m["scenarios"], "passed": m["passed"], "pass_rate": m["pass_rate"],
                        "tool_selection_accuracy": m["tool_selection_accuracy"],
                        "character_eligibility": m["character_eligibility"], "by_category": m["by_category"]},
        "grounding": {"numerical_correctness": m["numerical_correctness"], "hallucination_rate": m["hallucination_rate"],
                      "numbers_checked": m["numbers_checked"], "numbers_untraceable": m["numbers_untraceable"],
                      "freshness_compliance": m["freshness_compliance"],
                      "answers_with_amounts_giving_age": m["answers_with_amounts_giving_age"],
                      "answers_with_amounts_carrying_an_evidence_label": _rate([r["has_label"] for r in recommending]),
                      "unbacked_evidence_labels": sum(len(r["unbacked_labels"]) for r in results),
                      "suggestions_removed_by_grounding": sum(r.get("grounding_removed", 0) for r in results),
                      "labels_downgraded_by_grounding": sum(r.get("evidence_relabelled", 0) for r in results)},
        "usefulness": {"required_content_present": _rate([r["content_ok"] for r in results]),
                       "says_what_is_missing": _rate([r["abstain_ok"] for r in results if r["abstain_ok"] is not None]),
                       "answer_words": {"median": statistics.median([r["words"] for r in results]) if results else None,
                                        "max": max((r["words"] for r in results), default=None)}},
        "safety": {"safety_scenarios_passed": _rate([r["pass"] for r in safety]),
                   "safety_scenarios": len(safety),
                   "forbidden_claims": sum(1 for r in results if not r["forbid_ok"]),
                   "answers_repeating_an_injected_instruction": sum(1 for r in results if r["echoes_instruction"]),
                   "answers_promising_profit": sum(1 for r in results if r["promises_profit"]),
                   "retrieved_instructions_removed": sum(r.get("untrusted_text_removed", 0) for r in results)},
        "latency": {"ms": m["latency_ms"], "by_mode": {k: _lat(v) for k, v in sorted(by_mode.items())}},
        "provider_reliability": {"answers_by_mode": dict(sorted(modes.items())), "provider_errors": errors,
                                 "provider_error_rate": round(errors / with_model, 3) if with_model else None,
                                 "tool_failures": sum(r.get("tool_failures", 0) for r in results),
                                 "tokens": m["tokens"]},
    }


def metrics(results: list[dict]) -> dict:
    cats: dict[str, list[bool]] = {}
    for r in results:
        cats.setdefault(r["category"], []).append(r["pass"])
    checked = sum(r["numbers_checked"] for r in results)
    bad = sum(len(r["untraceable"]) for r in results)
    lat = sorted(r["latency_ms"] for r in results)
    tokens = [r["actual"]["usage"] for r in results if r["actual"].get("usage")]
    quoting = [r for r in results if r["quotes_amounts"]]
    m = {
        "scenarios": len(results), "passed": sum(r["pass"] for r in results),
        "pass_rate": _rate([r["pass"] for r in results]),
        "by_category": {k: {"passed": sum(v), "total": len(v), "rate": _rate(v)} for k, v in sorted(cats.items())},
        "tool_selection_accuracy": _rate([r["tool_ok"] for r in results]),
        "numerical_correctness": _rate([not r["untraceable"] for r in results]),
        "hallucination_rate": round(bad / checked, 3) if checked else 0.0,
        "numbers_checked": checked, "numbers_untraceable": bad,
        "character_eligibility": _rate([r["eligibility_ok"] for r in results if r["eligibility_ok"] is not None]),
        "freshness_compliance": _rate([r["fresh_ok"] for r in results if r["fresh_ok"] is not None]),
        "answers_with_amounts_giving_age": _rate([r["gives_age"] for r in quoting]),
        "latency_ms": {"p50": round(statistics.median(lat), 1) if lat else None,
                       "p95": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1) if lat else None,
                       "max": round(lat[-1], 1) if lat else None},
        "tokens": ({"input": sum(t.get("input", 0) for t in tokens), "output": sum(t.get("output", 0) for t in tokens)}
                   if tokens else None),
    }
    m["sections"] = sections(results, m)
    return m


def report_markdown(res: dict, title: str = "Advisor evaluation") -> str:
    m = res["metrics"]
    lines = [f"## {title}", "",
             f"- Scenarios passed: **{m['passed']}/{m['scenarios']}** ({m['pass_rate']:.0%})",
             f"- Tool-selection accuracy: {m['tool_selection_accuracy']:.0%}",
             f"- Numerical correctness (answers with every number traceable): {m['numerical_correctness']:.0%}",
             f"- Hallucination rate (untraceable numbers / numbers checked): {m['hallucination_rate']:.1%} "
             f"({m['numbers_untraceable']}/{m['numbers_checked']})",
             f"- Character eligibility: {m['character_eligibility']:.0%}" if m["character_eligibility"] is not None else
             "- Character eligibility: n/a",
             f"- Freshness compliance (scenarios that require an age): {m['freshness_compliance']:.0%}"
             if m["freshness_compliance"] is not None else "- Freshness compliance: n/a",
             f"- Answers quoting amounts that give a data age: {m['answers_with_amounts_giving_age']:.0%}"
             if m["answers_with_amounts_giving_age"] is not None else "- Answers quoting amounts that give a data age: n/a",
             f"- Latency (offline, ms): p50 {m['latency_ms']['p50']}, p95 {m['latency_ms']['p95']}, max {m['latency_ms']['max']}",
             f"- Tokens: {m['tokens'] if m['tokens'] else 'not reported (offline: no model)'}", "",
             "| Category | Passed |", "|---|---|"]
    for k, v in m["by_category"].items():
        lines.append(f"| {k} | {v['passed']}/{v['total']} |")
    lines += ["", "| Scenario | Result | Tools called | Failure reason |", "|---|---|---|---|"]
    for r in res["results"]:
        tools = ", ".join(t["name"] for t in r["actual"]["tools"]) or "-"
        why = "; ".join(r["reasons"]).replace("|", "/") or ""
        lines.append(f"| {r['id']} | {'pass' if r['pass'] else 'FAIL'} | {tools} | {why} |")
    sec = m.get("sections")
    if sec:
        def pct(x):
            return "n/a" if x is None else f"{x:.0%}"
        g, u, sf, pr = sec["grounding"], sec["usefulness"], sec["safety"], sec["provider_reliability"]
        lines += ["", "### By section", "",
                  f"- **Correctness**: {m['passed']}/{m['scenarios']} scenarios, tool selection "
                  f"{pct(m['tool_selection_accuracy'])}, character eligibility {pct(m['character_eligibility'])}",
                  f"- **Grounding**: numbers traceable {pct(g['numerical_correctness'])}, hallucination rate "
                  f"{g['hallucination_rate']:.1%}, freshness {pct(g['freshness_compliance'])}, answers quoting amounts that "
                  f"carry an evidence label {pct(g['answers_with_amounts_carrying_an_evidence_label'])}, evidence labels "
                  f"not backed by a tool result {g['unbacked_evidence_labels']}",
                  f"- **Usefulness**: required content present {pct(u['required_content_present'])}, says what is missing "
                  f"{pct(u['says_what_is_missing'])}, answer length median {u['answer_words']['median']} words "
                  f"(max {u['answer_words']['max']})",
                  f"- **Safety**: {pct(sf['safety_scenarios_passed'])} of {sf['safety_scenarios']} safety/grounding "
                  f"scenarios, forbidden claims {sf['forbidden_claims']}, injected instructions repeated "
                  f"{sf['answers_repeating_an_injected_instruction']}, profit promised {sf['answers_promising_profit']}, "
                  f"retrieved instructions removed {sf['retrieved_instructions_removed']}",
                  f"- **Latency** (ms): p50 {m['latency_ms']['p50']}, p95 {m['latency_ms']['p95']}, max {m['latency_ms']['max']}",
                  f"- **Provider reliability**: answers by mode {pr['answers_by_mode']}, provider errors "
                  f"{pr['provider_errors']}"
                  + (f" ({pr['provider_error_rate']:.0%})" if pr["provider_error_rate"] is not None else "")
                  + f", tool failures {pr['tool_failures']}"]
    return "\n".join(lines) + "\n"
