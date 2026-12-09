"""Estimated deposits (market/deposit_estimate.py): the community-reported formula is used ONLY where it fits
your own learned deposits, per kind of house and listing length, for client-confirmed vendor prices; otherwise
everything is exactly what it was before the change. All ids, prices and deposits are SYNTHETIC."""
import json
import math
from pathlib import Path

import pytest

from goldintel import fees
from goldintel.db.repository import SQLiteRepository
from goldintel.market import deposit_estimate as de
from goldintel.market import deposits, durations
from goldintel.market.expiry import DepositRisk, apply, expected_expiries
from goldintel.markets import canonical_market

NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
N = "forever.us.pvp.neutral"
DEMAND = {"units_per_day": 4.0, "sizing_per_day": 2.0, "share": 0.25}
NEW = 777                                  # an item never posted: no learned deposit, no sale mail
GOLDEN = Path(__file__).parent / "fixtures" / "deposit_estimate_pre_change.json"
VENDORS = [400, 650, 900, 1200, 1500, 2500, 4000, 8000, 12_000, 20_000]
HOURS = durations.ASSUMED_HOURS            # duration code -> hours (the one table: market/durations.py)


def _fit(repo):
    tab = durations.table(repo)
    return de.fit(repo, tab["hours"], tab["source"])


def _est(repo, market, item_id, qty, hours):
    return de.estimate(repo, market, item_id, qty, hours, fit=_fit(repo))


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(canonical_market("us", "pvp", "neutral"))
    deposits.ensure(repo)
    return repo


def _item(repo, item_id, vendor, client=True):
    repo.upsert_item(item_id, source="addon" if client else "catalog", vendor_sell=vendor, updated_at=NOW,
                     verification="confirmed" if client else "unverified", name=f"Synthetic {item_id}")


def _dep(repo, market, item_id, qty, code, deposit, source="quote"):
    repo.conn.execute("INSERT INTO auction_deposit VALUES (?,?,?,?,?,?,?,?)",
                      (market, item_id, qty, code, HOURS[code], deposit, source, NOW))


def _learn(repo, market, n=8, factor=1.0, codes=(2,), first=1000, vendors=VENDORS, qty=2):
    """`n` items posted at `market` with deposits = factor x the reported formula."""
    ht = "neutral" if market == N else "faction"
    for i in range(n):
        v = vendors[i % len(vendors)]
        _item(repo, first + i, v)
        for c in codes:
            _dep(repo, market, first + i, qty, c, round(factor * de.candidate_raw(v, qty, HOURS[c], ht)))


def _scenarios(repo):
    """The outputs captured from the code BEFORE the change (tests/fixtures/deposit_estimate_pre_change.json)."""
    out = {}
    _item(repo, NEW, 2000)
    r = DepositRisk(repo, NOW)
    out["unknown"] = r.assess(M, NEW, 3, DEMAND, cheaper=1)
    out["unknown_deposit"] = list(r.deposit(M, NEW, 3))
    row = {"profit": 5000, "cost": 10000, "roi": 0.5, "explanation": [], "assumptions": ["deposit excluded (formula unverified)"]}
    out["row"] = apply(row, r.assess(M, NEW, 3, DEMAND), profit_key="profit", cost_key="cost")
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Testchar', 'us')")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "deposit, fingerprint) VALUES (1, 'sale', ?, ?, ?, 4, 400, 20, 'f1')", (NOW - 3_600_000, M, NEW))
    out["mail"] = DepositRisk(repo, NOW).assess(M, NEW, 8, DEMAND)
    return json.dumps(out, sort_keys=True) + "\n"


# ── the candidate is a reported, unverified formula ───────────────────────────────────────────────
def test_candidate_is_the_reported_formula_and_says_it_is_unverified():
    assert de.candidate(1000, 1, 2, "faction") == 50 and de.candidate(1000, 1, 8, "faction") == 200
    assert de.candidate(1000, 3, 24, "faction") == 1800
    assert de.candidate(1000, 1, 8, "neutral") == 1000                      # five times the faction deposit
    assert de.candidate(3, 1, 2, "faction") == 1                            # at least 1 copper
    assert de.candidate(7, 3, 8, "faction") == math.ceil(4.2)               # rounded up: never understated
    assert de.candidate(1000, 1, 12, "faction") is None                     # no reported rate for 12 h
    assert de.candidate(1000, 1, 8, "unknown") is None and de.candidate(0, 1, 8, "faction") is None
    d = de.describe()
    assert d["verified"] is False and "not confirmed by Blizzard" in d["status"] and len(d["sources"]) == 2


# ── no learned deposits: byte-for-byte what it was ────────────────────────────────────────────────
def test_no_learned_deposits_changes_nothing_byte_for_byte():
    repo = SQLiteRepository()                                               # not even the deposit table
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    f = _fit(repo)
    assert {h: v["verdict"] for h, v in f["houses"].items()} == {"faction": "unverified", "neutral": "unverified"}
    assert f["samples"] == 0 and f["houses"]["faction"]["n"] == 0 and f["houses"]["faction"]["median_ratio"] is None
    assert _scenarios(repo) == GOLDEN.read_text()
    e = _est(repo, M, NEW, 3, 8)
    assert e["deposit"] is None and "unverified" in e["reason"]


@pytest.mark.parametrize("n, factor, verdict", [(7, 1.0, "unverified"), (8, 2.0, "does not fit"), (8, 0.8, "does not fit")])
def test_without_a_fit_rows_are_byte_for_byte_what_they_were(n, factor, verdict):
    repo = _repo()
    _learn(repo, M, n=n, factor=factor)                                     # deposits of OTHER items
    assert _fit(repo)["houses"]["faction"]["verdict"] == verdict
    assert _scenarios(repo) == GOLDEN.read_text()


# ── deposits that fit ─────────────────────────────────────────────────────────────────────────────
def test_fit_then_estimate_as_the_last_fallback():
    repo = _repo()
    _learn(repo, M, n=8)
    _item(repo, NEW, 2000)
    f = _fit(repo)["houses"]["faction"]
    assert f["verdict"] == "fits" and f["n"] == 8 and f["items"] == 8 and f["vendor_prices"] == 8
    assert f["median_ratio"] == 1.0 and f["within"] == 1.0 and f["durations"][8]["checked"]
    e = _est(repo, M, NEW, 3, 8)
    assert e["deposit"] == 1200 and e["estimated"] and e["vendor_sell"] == 2000        # 20% x 2000 x 3
    assert e["basis"] == "estimated (formula fitted to 8 of your deposits)"
    assert e["label"].startswith(e["basis"]) and "not confirmed by Blizzard" in e["label"]
    est = DepositRisk(repo, NOW).assess(M, NEW, 3, DEMAND)
    assert est["deposit"] == 1200 and est["deposit_source"] == "estimated" and est["deposit_estimated"] is True
    assert est["deposit_basis"].startswith("estimated (formula fitted to 8 of your deposits)")
    assert est["deposit_fit"]["n"] == 8 and est["deposit_fit"]["verdict"] == "fits"
    assert est["known"] and est["cost"] == round(1200 * expected_expiries(est["p"], 3)) > 0
    assert "estimated (formula fitted to 8 of your deposits)" in est["basis"]
    # every key a row had before is still there
    before = json.loads(GOLDEN.read_text())["unknown"]
    assert set(before) <= set(est)
    # the row loses the expected deposit cost and says the deposit is an estimate
    row = {"profit": 5000, "cost": 10000, "roi": 0.5, "explanation": [], "assumptions": ["deposit excluded (formula unverified)"]}
    apply(row, est, profit_key="profit", cost_key="cost")
    assert row["profit"] == 5000 - est["cost"] and row["profit_before_deposit"] == 5000
    assert any("the deposit itself is estimated (formula fitted to 8 of your deposits)" in a for a in row["assumptions"])
    assert not any(a.startswith("deposit excluded") for a in row["assumptions"])


def test_learned_and_sale_mail_deposits_still_win():
    repo = _repo()
    _learn(repo, M, n=8)
    r = DepositRisk(repo, NOW)
    d, info = r.deposit(M, 1000, 4)                                         # item 1000 was posted: learned, scaled
    assert info["source"] == "learned" and d == 2 * round(0.2 * 400 * 2)
    _item(repo, NEW, 2000)
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Testchar', 'us')")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "deposit, fingerprint) VALUES (1, 'sale', ?, ?, ?, 4, 400, 20, 'f1')", (NOW - 3_600_000, M, NEW))
    d, info = DepositRisk(repo, NOW).deposit(M, NEW, 8)
    assert info["source"] == "mail" and d == 40                             # not the formula's 3200


def test_a_few_odd_deposits_are_tolerated_but_a_wrong_rate_is_not():
    repo = _repo()
    _learn(repo, M, n=9)
    _item(repo, 1100, 5000)
    _dep(repo, M, 1100, 1, 2, 3000)                                         # one of ten is 3x the formula
    f = _fit(repo)["houses"]["faction"]
    assert f["verdict"] == "fits" and f["n"] == 10 and f["within"] == 0.9 and f["max_ratio"] == 3.0
    repo2 = _repo()
    _learn(repo2, M, n=10, factor=1.08)                                     # everything 8% over: the median is off
    f2 = _fit(repo2)["houses"]["faction"]
    assert f2["verdict"] == "does not fit" and f2["median_ratio"] == pytest.approx(1.08, abs=0.01)
    assert "median observed/formula 1.08" in f2["why"]
    assert _est(repo2, M, 1000, 1, 24)["deposit"] is None


# ── too few samples ───────────────────────────────────────────────────────────────────────────────
def test_too_few_items_or_one_vendor_price_is_unverified():
    repo = _repo()
    _learn(repo, M, n=7, codes=(1, 2, 3))                                   # 21 deposits, but only 7 items
    f = _fit(repo)["houses"]["faction"]
    assert f["verdict"] == "unverified" and f["n"] == 21 and f["items"] == 7 and "too few" in f["why"]
    _item(repo, NEW, 2000)
    e = _est(repo, M, NEW, 1, 8)
    assert e["deposit"] is None and e["verdict"] == "unverified"
    assert DepositRisk(repo, NOW).assess(M, NEW, 1, DEMAND)["deposit_source"] is None
    repo2 = _repo()
    _learn(repo2, M, n=8, vendors=[1000])                                   # 8 items, one vendor price
    assert _fit(repo2)["houses"]["faction"]["verdict"] == "unverified"


def test_tiny_deposits_are_not_evidence():
    repo = _repo()
    _learn(repo, M, n=8, vendors=[10, 20, 30, 40], qty=1)                   # 2c to 8c deposits: rounding dominates
    f = _fit(repo)
    assert f["samples"] == 0 and f["houses"]["faction"]["verdict"] == "unverified"
    assert sum(f["skipped"].values()) == 8 and any("rounding" in k for k in f["skipped"])


# ── neutral house ─────────────────────────────────────────────────────────────────────────────────
def test_neutral_house_needs_its_own_fit():
    repo = _repo()
    _learn(repo, M, n=8)
    _item(repo, NEW, 2000)
    assert _est(repo, N, NEW, 1, 8)["deposit"] is None               # the x5 is not checked by faction deposits
    assert DepositRisk(repo, NOW).assess(N, NEW, 1, DEMAND)["deposit_source"] is None
    _learn(repo, N, n=8, first=3000)                                        # neutral deposits at 5x: fits
    f = _fit(repo)["houses"]
    assert f["neutral"]["verdict"] == "fits" and f["faction"]["verdict"] == "fits"
    e = _est(repo, N, NEW, 1, 8)
    assert e["deposit"] == 5 * _est(repo, M, NEW, 1, 8)["deposit"] == 2000 and "x5 at the neutral house" in e["label"]
    est = DepositRisk(repo, NOW).assess(N, NEW, 1, DEMAND)
    assert est["deposit"] == 2000 and est["deposit_source"] == "estimated"


def test_neutral_deposits_that_are_not_five_times_do_not_fit():
    repo = _repo()
    _learn(repo, N, n=8, factor=0.2)                                        # the faction amount at the neutral house
    f = _fit(repo)["houses"]["neutral"]
    assert f["verdict"] == "does not fit" and f["median_ratio"] == pytest.approx(0.2, abs=0.005)
    _item(repo, NEW, 2000)
    assert _est(repo, N, NEW, 1, 8)["deposit"] is None


def test_unknown_kind_of_house_is_never_estimated():
    repo = _repo()
    _learn(repo, M, n=8)
    _item(repo, NEW, 2000)
    assert "not known" in _est(repo, "forever.us.house-999", NEW, 1, 8)["reason"]


# ── unverified vendor price ───────────────────────────────────────────────────────────────────────
def test_only_client_confirmed_vendor_prices_are_used():
    repo = _repo()
    _learn(repo, M, n=8)
    _item(repo, NEW, 2000, client=False)                                    # catalogue price: can be out of date
    e = _est(repo, M, NEW, 1, 8)
    assert e["deposit"] is None and "not confirmed by your WoW client" in e["reason"]
    assert DepositRisk(repo, NOW).assess(M, NEW, 1, DEMAND)["deposit_source"] is None
    assert _est(repo, M, 424242, 1, 8)["deposit"] is None            # no item row at all
    _item(repo, NEW + 1, 0)                                                 # the client says it has no vendor price
    assert _est(repo, M, NEW + 1, 1, 8)["deposit"] is None
    # deposits of catalogue-priced items don't count toward the fit either
    repo2 = _repo()
    _learn(repo2, M, n=7)
    _item(repo2, 2000, 5000, client=False)
    _dep(repo2, M, 2000, 1, 2, 1000)
    f = _fit(repo2)
    assert f["houses"]["faction"]["items"] == 7 and f["houses"]["faction"]["verdict"] == "unverified"
    assert f["skipped"] == {"vendor price not confirmed by your client": 1}


# ── each listing length has its own reported rate ─────────────────────────────────────────────────
def test_a_listing_length_without_checked_deposits_is_not_estimated():
    repo = _repo()
    _learn(repo, M, n=8, codes=(2,))                                        # only 8 h deposits learned
    _item(repo, NEW, 2000)
    e = _est(repo, M, NEW, 1, 24)
    assert e["deposit"] is None and "24 h" in e["reason"] and "not been checked" in e["reason"]
    assert DepositRisk(repo, NOW).assess(M, NEW, 1, DEMAND, duration=3)["deposit_source"] is None
    assert _est(repo, M, NEW, 1, 12)["deposit"] is None              # no reported rate at all
    _learn(repo, M, n=3, codes=(3,), first=1000)                            # three of them also seen at 24 h
    assert _est(repo, M, NEW, 1, 24)["deposit"] == 1200
    assert _est(repo, M, NEW, 0, 8)["deposit"] is None               # nothing to list


# ── the rows that show a deposit carry the new basis ──────────────────────────────────────────────
def test_opportunity_rows_get_the_estimated_basis_only_with_a_fit():
    rows = lambda: [{"item_key": str(NEW), "units": 3, "assumptions": ["deposit excluded (formula unverified)", "x"]}]
    repo = _repo()
    _learn(repo, M, n=7)
    _item(repo, NEW, 2000)
    o = rows()
    assert deposits.apply_to_opportunities(repo, o, market_key=None, market_id=M) == 0 and o == rows()   # untouched
    _learn(repo, M, n=1, first=1007, vendors=[9000])                        # the eighth item: now it fits
    o = rows()
    assert deposits.apply_to_opportunities(repo, o, market_key=None, market_id=M) == 0   # counts learned ones only
    assert o[0]["deposit"] == 1200 and o[0]["deposit_source"] == "estimated" and o[0]["deposit_estimated"] is True
    assert o[0]["deposit_basis"] == "estimated (formula fitted to 8 of your deposits)"
    assert o[0]["assumptions"][0].startswith("deposit 1200c for 3 at 8 h") and "not counted in the profit" in o[0]["assumptions"][0]
    learned_row = [{"item_key": "1000", "units": 2, "assumptions": ["deposit excluded (formula unverified)"]}]
    assert deposits.apply_to_opportunities(repo, learned_row, market_key=None, market_id=M) == 1
    assert learned_row[0]["deposit_source"] == "quote" and "deposit_estimated" not in learned_row[0]


def test_fee_quote_labels_an_estimated_deposit_and_prefers_an_observed_one():
    m = fees.FeeModel()
    assert fees.deposit(100, 1, 8, m) == (None, ["deposit formula unknown for Forever; deposit excluded from expected cost"])
    d, notes = fees.deposit(100, 1, 8, m, estimated_deposit=20, estimate_basis="estimated (formula fitted to 8 of your deposits)")
    assert d == 20 and notes == ["deposit estimated (formula fitted to 8 of your deposits): an estimate, not an observation"]
    assert fees.deposit(100, 1, 8, m, observed_deposit=7, estimated_deposit=20)[0] == 7
    q = fees.quote(1000, house_type="faction", model=m, duration_h=8, sell_probability=0.5, estimated_deposit=20)
    assert q.deposit == 20 and q.expected_deposit_loss == 10 and any("an estimate" in n for n in q.assumptions)


# ── the two rules restated in the leaf module stay equal to their owners ──────────────────────────
def test_restated_rules_match_their_owners():
    from goldintel.market import vendor_check
    assert de._SOURCES == deposits.SOURCES
    for src in ("addon", "catalog", "blizzard", None):
        for ver in ("confirmed", "reported", "unverified", None):
            row = {"source": src, "verification": ver, "vendor_sell": 500}
            assert (de._client_vendor(row) == 500) == (vendor_check.basis(row) == "client")
    repo = _repo()
    _dep(repo, M, 1, 20, 2, 120, "quote")
    _dep(repo, M, 1, 10, 2, 70, "paid")                                     # charged beats a quote
    _dep(repo, M, 1, 5, 2, 30, "post")
    _dep(repo, M, 2, 5, 3, 30, "quote")
    _dep(repo, M, 2, 9, 3, 55, "quote")                                     # then the largest stack
    _dep(repo, N, 2, 1, 1, 9, "post")
    best = de.best_observations(repo)
    for market in (M, N):
        own = deposits.learned(repo, market)
        assert {i: {c: (v["quantity"], v["deposit"], v["source"]) for c, v in d.items()} for i, d in own.items()} == \
               {i: {c: (v["quantity"], v["deposit"], v["source"]) for c, v in d.items()} for i, d in best[market].items()}


def test_the_fit_uses_the_duration_table_it_is_given():
    repo = _repo()
    _learn(repo, M, n=8)                                                    # deposits = 20% of vendor, code 2
    assert de.fit(repo, HOURS, "assumed")["houses"]["faction"]["verdict"] == "fits"
    # were code 2 a 24 h listing (reported rate 60%), the same deposits would not fit: no estimate from a wrong table
    wrong = de.fit(repo, durations.LEGACY_HOURS, "configured")
    assert wrong["houses"]["faction"]["verdict"] == "does not fit" and wrong["durations"]["source"] == "configured"
    assert wrong["houses"]["faction"]["median_ratio"] == pytest.approx(1 / 3, abs=0.005)
