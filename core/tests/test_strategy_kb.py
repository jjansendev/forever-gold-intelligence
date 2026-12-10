"""The strategy knowledge base (goldintel/strategy_kb.py + data/strategy_kb.json): strict validation on load, the
seeded record of 2026-12-09, evidence labels, and the advisor running without it when the file is malformed."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from goldintel import strategy_kb as kb

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def doc():
    return copy.deepcopy(kb.load())


def test_bundled_file_is_valid_and_versioned(doc):
    assert doc["format"] == 1 and doc["updated"] == "2026-12-09"
    assert kb.problems(doc) == []
    ids = [s["id"] for s in doc["strategies"]]
    assert len(ids) == len(set(ids)) == 26
    for s in doc["strategies"]:
        assert set(kb.REQUIRED) <= set(s), s["id"]
        assert s["status"] in kb.STATUSES and s["category"] in kb.CATEGORIES
        assert 1 <= len(s["explanation"].split(". ")) <= 4, s["id"]              # 2-3 plain sentences
        for src in s["sources"]:
            assert src["accessed"] == "2026-12-09", s["id"]
            if "doc" in src:                         # an internal source: a document of this repository
                assert (ROOT / src["doc"]).is_file(), src["doc"]
            else:
                assert src["url"].startswith("https://"), s["id"]


def test_seeded_statuses_match_the_validation_of_2026_12_09(doc):
    want = {
        "cooldown_crafts": "data-supported", "raid_consumables_event": "data-supported",
        "deviation_flipping": "plausible", "spread_times_volume": "verified", "asks_are_not_sales": "verified",
        "neutral_house_arbitrage": "verified", "ah_to_vendor": "verified", "vendor_to_ah_unlimited": "plausible",
        "limited_stock_vendor_recipes": "unverified", "deposit_aware_posting": "unverified",
        "weekly_timing": "plausible", "price_gap_layers": "plausible", "supply_shortage": "plausible",
        "sales_rate_jumps": "plausible", "disenchanting": "plausible", "substitutes": "unverified",
        "writs_crates_merchants_favor": "unverified", "fixed_price_reagent_ceiling": "unverified",
        "gathering": "unverified", "dungeon_farming": "unverified", "event_speculation": "hypothesis",
        "manipulation_awareness": "unverified", "bid_sniping": "inapplicable", "stack_size_arbitrage": "inapplicable",
        "buy_limit_flipping": "inapplicable", "relisting_churn": "plausible"}
    assert {s["id"]: s["status"] for s in doc["strategies"]} == want
    cd = kb.get(doc, "cooldown_crafts")
    assert cd["detector"] == "cooldown_crafts" and "Mooncloth 95 h" in cd["mechanics"][0]["evidence"]
    # detectors wired 2026-12-09 (0.21 services): statuses unchanged, nothing new was verified
    assert kb.get(doc, "price_gap_layers")["detector"] == "signals_gaps"
    assert kb.get(doc, "sales_rate_jumps")["detector"] == "signals_demand_jumps"
    for s in doc["strategies"]:
        assert s["detector"] is None or s["detector"] in kb.DETECTOR_TOOL, s["id"]
    assert kb.get(doc, "supply_shortage")["detector"] == "signals_shortage"
    assert kb.get(doc, "disenchanting")["detector"] == "disenchant_finder"
    dep = kb.get(doc, "deposit_aware_posting")["mechanics"][0]
    assert dep["status"] == "reported" and "not confirmed by Blizzard" in dep["evidence"]
    assert "927 bids" in kb.get(doc, "bid_sniping")["mechanics"][0]["evidence"]


def test_no_prices_in_the_knowledge_base(doc):
    """It records what was checked, never a price: no gold/silver amounts anywhere (1 copper is the reported
    minimum deposit, a rule, not a price)."""
    from goldintel.advisor.grounding import find_amounts
    amounts = [a.span for a in find_amounts(json.dumps(doc))]
    assert amounts == ["1 copper"], amounts


def test_evidence_classes(doc):
    cls = {s["id"]: kb.evidence_class(s) for s in doc["strategies"]}
    assert cls["neutral_house_arbitrage"] == cls["ah_to_vendor"] == kb.VERIFIED
    assert cls["cooldown_crafts"] == cls["raid_consumables_event"] == kb.DATA
    assert cls["spread_times_volume"] == cls["asks_are_not_sales"] == kb.PRINCIPLE      # verified, but not on Forever
    assert cls["bid_sniping"] == kb.INAPPLICABLE
    for sid in ("deviation_flipping", "gathering", "event_speculation", "deposit_aware_posting", "disenchanting"):
        assert cls[sid] == kb.SPECULATIVE, sid
    assert sum(1 for c in cls.values() if c == kb.VERIFIED) == 2          # nothing else may claim it


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(format=2), "format must be 1"),
    (lambda d: d.update(updated="yesterday"), "updated must be"),
    (lambda d: d.update(strategies=[]), "non-empty list"),
    (lambda d: d["strategies"][0].pop("risks"), "missing field(s) risks"),
    (lambda d: d["strategies"][0].update(status="proven"), "status must be one of"),
    (lambda d: d["strategies"][0].update(category="magic"), "category must be one of"),
    (lambda d: d["strategies"][0].update(capital="lots"), "capital must be one of"),
    (lambda d: d["strategies"][0]["sources"][0].pop("url"), "needs an http(s) url"),
    (lambda d: d["strategies"][0]["sources"][0].pop("accessed"), "needs an accessed date"),
    (lambda d: d["strategies"][0]["sources"][0].update(accessed="2026-13"), "needs an accessed date"),
    (lambda d: d["strategies"][0]["mechanics"][0].update(status="maybe"), "mechanics[0].status"),
    (lambda d: d["strategies"][0].update(last_verified=None), "needs last_verified and verified_by"),
    (lambda d: d["strategies"][1].update(id=d["strategies"][0]["id"]), "duplicate id"),
    (lambda d: d["strategies"][0].update(price=12345), "unknown field(s) price"),
    (lambda d: d["strategies"][0].update(items="Mooncloth"), "items must be a list"),
])
def test_malformed_documents_are_refused_with_a_clear_error(doc, change, message):
    change(doc)
    with pytest.raises(kb.StrategyKBError) as e:
        kb.validate(doc)
    assert message in str(e.value) and str(e.value).startswith("strategy knowledge base is malformed")


def test_load_from_a_path_bad_json_and_missing_file(tmp_path, doc):
    good = tmp_path / "kb.json"
    good.write_text(json.dumps(doc), encoding="utf-8")
    assert len(kb.load(str(good))["strategies"]) == 26
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(kb.StrategyKBError, match="not valid JSON"):
        kb.load(str(bad))
    with pytest.raises(kb.StrategyKBError, match="can't be read"):
        kb.load(str(tmp_path / "absent.json"))


def test_find_and_match(doc):
    assert [s["id"] for s in kb.find(doc, status="inapplicable")] == ["bid_sniping", "stack_size_arbitrage",
                                                                      "buy_limit_flipping"]
    assert {s["id"] for s in kb.find(doc, category="gathering")} == {"gathering", "dungeon_farming"}
    assert kb.find(doc, id="nope") == []
    for q, want in (("Is bid sniping verified on Forever?", "bid_sniping"),
                    ("does disenchanting work", "disenchanting"),
                    ("is neutral house arbitrage verified", "neutral_house_arbitrage"),
                    ("what is the AH deposit formula", "deposit_aware_posting"),
                    ("are transmute cooldowns worth it", "cooldown_crafts"),
                    ("is flipping verified", "deviation_flipping"),          # a tie: the one that applies on Forever
                    ("how much is Sample Herb worth", None), ("what should I craft", None)):
        assert kb.match(doc, q) == want, q


# ── the advisor without the knowledge base ──────────────────────────────────────────────────────────
@pytest.fixture()
def broken_kb(monkeypatch):
    def boom(path=None):
        raise kb.StrategyKBError("strategy knowledge base is malformed: strategy 'x': missing field(s) status")
    monkeypatch.setattr(kb, "load", boom)


def test_advisor_runs_without_a_malformed_knowledge_base_and_says_so(tmp_path, broken_kb):
    from goldintel.advisor.advisor import Advisor
    from goldintel.advisor.eval.fixture import build_eval_db
    from goldintel.db.repository import SQLiteRepository
    from goldintel.services import Services
    info = build_eval_db(str(tmp_path / "e.db"))
    s = Services(SQLiteRepository(info["path"]), lambda: info["clock"])
    try:
        adv = Advisor(s)
        r = adv.ask("Is neutral house arbitrage verified on Forever?")
        assert [c["name"] for c in r["tool_calls"]] == ["get_strategy_knowledge"]
        assert "strategy knowledge base unavailable" in r["answer"] and "missing field(s) status" in r["answer"]
        assert "evidence: verified on Forever" not in r["answer"]
        r = adv.ask("What should I flip?", character_id=info["characters"]["Testchar"])      # everything else still works
        assert r["mode"] == "rule_based" and "Sample Vial" in r["answer"]
        assert "knowledge base couldn't be loaded" in r["answer"]
        r = adv.ask("How much is Sample Vial worth?")
        assert "Sample Vial: now" in r["answer"]
    finally:
        s.repo.close()


# ── 2026-12-09, wave 3: internal sources and the relisting caveat ─────────────────────────────────────────
def test_relisting_churn_is_a_plausible_data_caveat_with_an_internal_source(doc):
    e = kb.get(doc, "relisting_churn")
    assert e["status"] == "plausible" and kb.evidence_class(e) == kb.SPECULATIVE
    assert e["sources"] == [{"doc": "docs/DEMAND_MODEL.md", "title": "Gold Intel: demand model (relisting churn)",
                             "accessed": "2026-12-09",
                             "supports": "cancel-and-relist is not separable by matching; churn suspect rule and "
                                         "sales_adj_lo"}]
    assert "sales_adj_lo" in e["explanation"] and e["mechanics"][0]["status"] == "reported"
    assert kb.source_text(e["sources"][0]) == "docs/DEMAND_MODEL.md (internal document) (accessed 2026-12-09)"
    assert kb.match(doc, "Does relisting churn distort the sales estimates?") == "relisting_churn"


@pytest.mark.parametrize("src, message", [
    ({"doc": "docs/DEMAND_MODEL.md"}, "needs an accessed date"),
    ({"doc": "../secrets.md", "accessed": "2026-12-09"}, "must be a repository path"),
    ({"doc": "docs/../x.md", "accessed": "2026-12-09"}, "must be a repository path"),
    ({"doc": "core/goldintel/x.py", "accessed": "2026-12-09"}, "must be a repository path"),
    ({"doc": "docs/A.md", "url": "https://x.org", "accessed": "2026-12-09"}, "both a url and a doc"),
    ({"accessed": "2026-12-09"}, "needs an http(s) url"),
])
def test_internal_sources_are_validated(doc, src, message):
    kb.get(doc, "relisting_churn")["sources"] = [src]
    with pytest.raises(kb.StrategyKBError, match=message.replace("(", "\\(").replace(")", "\\)")):
        kb.validate(doc)


def test_internal_doc_source_is_accepted(doc):
    kb.get(doc, "gathering")["sources"] = [{"doc": "docs/audits/QA_GAPS.md", "accessed": "2026-12-09"}]
    assert kb.problems(doc) == []
