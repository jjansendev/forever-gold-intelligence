"""Confidence and freshness on every recommendation (P3-03; GI-041, GI-095, GI-109 part).

The dashboard's trust badge (web/app.js trustBadge) reads the same per-row fields everywhere: `conf`,
`age` (seconds), a basis code (`basis`, or `quote_basis` / `trust_basis` where the row's own `basis` is
human text) and flags (`flags`, or `trust_flags` where the row's own flags mean something else). These
tests pin that every recommendation surface the API serves carries them, that farming and signal rows
(not priced by one quote) get an honest confidence, and that the Advisor cites confidence and data age
for every number and labels farming as an estimate. All data is SYNTHETIC (tools/make_sample_db.py)."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.trust_rows import farm_trust, snapshot_trust  # noqa: E402

BASIS_CODES = {"live", "last_seen", "median", "vendor", "user", "crafted", "none", "sessions", "snapshots", "sales", "mixed"}


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    return App(build(str(tmp_path_factory.mktemp("t") / "sample.db")))


def call(app, path, query=None, method="GET", body=b""):
    return app.dispatch(method, path, query or {}, body if isinstance(body, bytes) else json.dumps(body).encode())


def trusted(row: dict) -> bool:
    """What trustOf() in web/app.js needs: a confidence (a number, or None only with a reason), an age key,
    a basis code and a flag list."""
    basis = row.get("trust_basis") or row.get("quote_basis") or row.get("basis")
    flags = row.get("trust_flags") if "trust_flags" in row else row.get("flags")
    return ("conf" in row and "age" in row and basis in BASIS_CODES and isinstance(flags, list)
            and (row["conf"] is None or 0.0 <= row["conf"] <= 1.0)
            and (row["age"] is None or row["age"] >= 0))


# ── farming and signal confidence: the arithmetic ────────────────────────────
def test_farm_confidence_is_evidence_n_over_n_plus_2():
    assert farm_trust(1, None, 0)["conf"] == pytest.approx(1 / 3, abs=1e-3)
    assert farm_trust(3, None, 0)["conf"] == pytest.approx(0.6)
    assert farm_trust(8, None, 0)["conf"] == pytest.approx(0.8)
    assert farm_trust(100, None, 0)["conf"] == 0.85                  # capped: loot prices still move
    assert farm_trust(0, None, 0)["conf"] == 0.0
    confs = [farm_trust(n, None, 0)["conf"] for n in range(0, 30)]
    assert confs == sorted(confs)                                     # more sessions never lower it
    t = farm_trust(2, 1_000_000, 1_000_000 + 90_000)
    assert t["age"] == 90 and t["basis"] == "sessions"
    assert t["flags"] == ["estimate", "provisional"]                  # an estimate; under 3 sessions provisional
    assert "provisional" not in farm_trust(3, None, 0)["flags"]


def test_snapshot_trust_flags_and_age():
    t = snapshot_trust(0.55, 1_000_000, 1_000_000 + 7_200_000, rough=True, stale_after_s=3600)
    assert t == {"conf": 0.55, "age": 7200, "basis": "snapshots", "flags": ["estimate", "rough", "stale"]}
    assert snapshot_trust(1.7, None, 5)["conf"] == 1.0 and snapshot_trust(None, None, 5)["age"] is None


# ── every recommendation surface carries the trust fields ────────────────────
def test_every_recommendation_row_carries_trust(app):
    ov = call(app, "/api/overview")
    for k in ("best_craft", "best_flip", "best_cross", "best_farm"):
        assert ov[k] and trusted(ov[k]), k
    rows = {
        "flips": call(app, "/api/flips", {"strategy": "aggressive"})["opportunities"],
        "signals": call(app, "/api/flips", {"strategy": "balanced"})["signals"],
        "cross": call(app, "/api/cross-ah")["opportunities"],
        "crafting": call(app, "/api/crafting")["best_immediate"],
        "undervalued": call(app, "/api/crafting")["undervalued_materials"],
        "shuffles": call(app, "/api/shuffles")["shuffles"],
        "farming": call(app, "/api/farming")["rankings"]["highest_gph"],
        "farm_sessions": call(app, "/api/farming")["sessions"],
        "flow": call(app, "/api/signals/flow")["items"],
        "dips": call(app, "/api/signals/dips")["items"],
        "portfolio": [p for p in call(app, "/api/portfolio")["positions"] if p["status"] == "open"],
        "my_items": [x for x in call(app, "/api/my-items")["items"] if x["unit_value"]],
        "capital_rank": call(app, "/api/capital-rank", {"strategy": "aggressive"})["rows"],
        "houses": call(app, "/api/items/9000001")["houses"],
    }
    for name, rs in rows.items():
        assert rs, name                                    # the sample database has rows on every surface
        bad = [r for r in rs if not trusted(r)]
        assert not bad, (name, {k: bad[0].get(k) for k in ("conf", "age", "basis", "trust_basis", "flags", "trust_flags")})
    # estimates say so
    assert all("estimate" in r["flags"] for r in rows["farming"] + rows["dips"])
    assert all("estimate" in r["trust_flags"] for r in rows["flow"])
    assert all(isinstance(r["flow_flags"], list) for r in rows["flow"])     # the flow flags survive
    # the budget plan's lines too
    bp = call(app, "/api/crafting", {"budget": "10000000"})["budget_plan"]
    assert bp["crafts"] and all(trusted(c) for c in bp["crafts"])
    assert all(trusted(s) or s["source"] == "vendor" for s in bp["shopping"])


def test_item_page_has_buy_and_sell_quotes(app):
    d = call(app, "/api/items/9000001")
    for side in ("buy_quote", "sell_quote"):
        q = d[side]
        assert q["side"] == side.split("_")[0] and q["basis"] in BASIS_CODES and 0 <= q["confidence"] <= 1
        assert q["age_s"] is None or q["age_s"] >= 0


def test_hours_and_briefing_trust(app):
    h = call(app, "/api/hours")
    assert set(h["trust"]) == {"conf", "age", "basis", "flags"} and "estimate" in h["trust"]["flags"]
    b = call(app, "/api/briefing")
    assert len(b["line_trust"]) == len(b["lines"])
    for line, t in zip(b["lines"], b["line_trust"]):
        if t is None:
            continue
        assert t["conf"] is None or 0 <= t["conf"] <= 1
        # a line that names a confidence says the same number the badge shows
        m = re.search(r"confidence (\d\.\d\d)", line)
        if m and t["conf"] is not None:
            assert abs(float(m.group(1)) - t["conf"]) < 0.006, line


def test_worth_rows_trust(app):
    w = call(app, "/api/characters/worth")
    inv = [r for c in w["characters"] for r in c.get("inventory") or []]
    priced = [r for r in inv if r["value"] is not None]
    assert priced and all(trusted(r) for r in priced)
    for r in priced:                       # the row's own basis (ah_now/...) is kept for its pill
        assert r["basis"] in ("ah_now", "ah_median", "vendor")
        assert r["trust_basis"] == {"ah_now": "live", "ah_median": "median", "vendor": "vendor"}[r["basis"]]
        if r["basis"] == "ah_median":
            assert "stale" in r["trust_flags"]          # a median is never shown as the AH price now


# ── advisor: confidence and data age for every number; farming is an estimate (GI-095) ──
def test_rule_based_advisor_cites_confidence_and_age(app):
    for q, marker in (("What should I flip today?", "Top flips"), ("What should I craft?", "Most profitable crafts"),
                      ("Where should I farm gold?", "Best farms")):
        ans = call(app, "/api/advisor/chat", method="POST", body={"message": q})["answer"]
        lines = [ln for ln in ans.split("\n") if ln.startswith("- ")]
        assert marker in ans and lines, ans
        for ln in lines:
            assert re.search(r"confidence \d\.\d\d \((high|medium|low)\)", ln), ln
            assert re.search(r"data \d+(\.\d)? (min|h|days) old|data age unknown", ln), ln
    farm = call(app, "/api/advisor/chat", method="POST", body={"message": "best farming gold per hour"})["answer"]
    assert "(observed)" not in farm and "estimate" in farm and "today's prices" in farm


def test_advisor_data_packing_turns_ages_into_words(app):
    from goldintel.advisor.advisor import Advisor
    adv = Advisor(app.services())
    now = adv.svc.clock()
    packed = json.loads(adv._data([{"conf": 0.613, "age": 2400, "observed_at": now - 7_200_000,
                                    "quote": {"value": 5, "basis": "live", "label": "live scan", "confidence": 0.6,
                                              "age_s": 60, "flags": [], "parts": {"x": 1}, "median": 7}}]))[0]
    assert packed["age"] == "40 min ago" and packed["conf"] == 0.61
    assert packed["quote"] == {"value": 5, "basis": "live", "label": "live scan", "confidence": 0.6, "age_s": "1 min ago"}
    from goldintel.advisor.advisor import SYSTEM_PROMPT, trust_words
    assert "confidence and the data age for EVERY number" in SYSTEM_PROMPT
    assert trust_words({"conf": 0.3, "age": 200_000, "basis": "median", "quote": {"days": 14}, "flags": ["stale"]}, 0) \
        == "confidence 0.30 (low), data 2 days old, from the 14-day median; stale: not the current AH price"
