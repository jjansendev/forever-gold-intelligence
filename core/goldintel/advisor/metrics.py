"""Advisor metrics (A11): what each answer cost and how the grounding treated it, aggregated WITHOUT question text.

Every assistant message stores its own metrics in advisor_message.tool_json["metrics"] (latency, tool calls, tool
failures, tokens when the provider reports them, grounding removals, unverified figures, mode, streamed). This module
only reads those numbers back; no question or answer text leaves it.
"""
from __future__ import annotations

import json
import statistics

MAX_ANSWERS = 1000


def summary(repo, last: int = 200) -> dict:
    last = max(1, min(int(last), MAX_ANSWERS))
    rows = repo.query("SELECT tool_json, created_at FROM advisor_message WHERE role='assistant' AND tool_json IS NOT NULL "
                      "ORDER BY msg_id DESC LIMIT ?", (last,))
    ms: list[dict] = []
    for r in rows:
        try:
            m = (json.loads(r["tool_json"]) or {}).get("metrics")
        except (ValueError, TypeError, AttributeError):
            continue
        if isinstance(m, dict):
            ms.append({**m, "at": r["created_at"]})
    n = len(ms)
    if not n:
        return {"answers": 0, "window": last, "note": "no answers with metrics yet"}
    lat = sorted(int(m.get("latency_ms") or 0) for m in ms)
    modes: dict[str, int] = {}
    for m in ms:
        modes[str(m.get("mode"))] = modes.get(str(m.get("mode")), 0) + 1
    tok = [m["tokens"] for m in ms if isinstance(m.get("tokens"), dict)]
    calls = sum(int(m.get("tool_calls") or 0) for m in ms)
    fails = sum(int(m.get("tool_failures") or 0) for m in ms)
    return {"answers": n, "window": last, "since": min(m["at"] for m in ms),
            "latency_ms": {"p50": lat[n // 2], "p95": lat[min(n - 1, int(0.95 * n))], "max": lat[-1],
                           "mean": round(statistics.fmean(lat))},
            "tool_calls_per_answer": round(calls / n, 2), "tool_failures": fails,
            "tool_failure_rate": round(fails / calls, 3) if calls else 0.0,
            "tokens": ({"answers_reporting": len(tok), "input": sum(int(t.get("input") or 0) for t in tok),
                        "output": sum(int(t.get("output") or 0) for t in tok)} if tok else None),
            "grounding_removed": sum(int(m.get("grounding_removed") or 0) for m in ms),
            "unverified_figures": sum(int(m.get("unverified") or 0) for m in ms),
            "answers_with_removals": sum(1 for m in ms if m.get("grounding_removed")),
            "streamed": sum(1 for m in ms if m.get("streamed")), "modes": modes}
