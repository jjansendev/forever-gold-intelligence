"""House mapping, step 2: the promotion rules never merge on thin, ambiguous or contradicted evidence, and
a mapping that later scans contradict is flagged or taken out again (sources/house_match.py)."""
from goldintel.sources import house_match as hm

from house_fixture import DAY, H, HORDE, MINE, T0, audit, book, churn, new_repo, round_, scan, similar, snapshot

H110, H111 = "forever.us.house-110", "forever.us.house-111"


def good_round(repo, n, at, extra=()):
    mine = book(100 + n)
    round_(repo, at, mine, [(110, HORDE, churn(mine, n)), (111, HORDE, book(200 + n)), *extra])
    return hm.match_houses(repo, at + 2 * H)


def provisional_rows(repo, market=H110):
    return repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id=?", (market,))["n"]


def blizzard_rows_in_mine(repo):
    return repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id=? AND source='blizzard_api'", (MINE,))["n"]


def status(repo, house="us:house:110", now=None):
    return [h for h in hm.houses(repo, now) if h["house"] == house][0]


def test_below_the_threshold_nothing_is_merged_and_the_data_stays_provisional():
    repo = new_repo()
    good_round(repo, 0, T0 + 8 * H)                      # one scan
    good_round(repo, 1, T0 + 10 * H)                     # a second one two hours later: the same observation
    good_round(repo, 2, T0 + 16 * H)                     # a second independent one, same day
    assert audit(repo) == [] and blizzard_rows_in_mine(repo) == 0 and provisional_rows(repo) > 900
    assert repo.get_market(H110).provisional
    assert repo.one("SELECT verified FROM market_alias WHERE external_id='us:house:110'")["verified"] == 0
    st = status(repo, now=T0 + 18 * H)
    assert st["status"] == "collecting" and st["pairs"][0]["supports"] == 2 and st["pairs"][0]["support_days"] == 1
    assert "1 more scan(s)" in st["text"] and "2 different days (have 1)" in st["text"]
    good_round(repo, 3, T0 + 22 * H)                     # three independent scans, still one day
    assert audit(repo) == [] and status(repo, now=T0 + 24 * H)["pairs"][0]["supports"] == 3
    good_round(repo, 4, T0 + DAY + 9 * H)                # the second day: now the rule is met
    assert audit(repo) == [("promote", "auto", "us:house:110", MINE)]
    assert provisional_rows(repo) == 0 and blizzard_rows_in_mine(repo) > 1500 and repo.get_market(H110) is None
    assert status(repo)["status"] == "matched" and status(repo)["market"] == MINE


def test_two_houses_with_nearly_the_same_book_are_never_merged_on_overlap():
    """Same faction type, another ruleset, the same items at the same prices: both share most of your scan.
    However many scans agree, the best is never far enough ahead of the runner-up."""
    repo = new_repo()
    for n in range(6):
        at = T0 + n * 12 * H
        mine = book(100 + n)
        true = churn(mine, n)
        round_(repo, at, mine, [(110, HORDE, true), (111, HORDE, similar(true, n, same=0.9))])
        hm.match_houses(repo, at + 2 * H)
    rows = repo.query("SELECT house, overlap, margin, verdict FROM house_audit WHERE kind='evidence' AND rank=1")
    assert len(rows) == 6 and all(r["verdict"] == "ambiguous" and r["overlap"] > 0.7 and r["margin"] < 1.3 for r in rows)
    assert audit(repo) == [] and repo.get_market(H110).provisional and repo.get_market(H111).provisional
    assert blizzard_rows_in_mine(repo) == 0
    best = hm.pair_state(repo, rows[0]["house"], MINE, T0 + 4 * DAY)
    assert not best["eligible"] and any("too similar" in m for m in best["missing"])


def test_a_lone_candidate_is_never_promoted_automatically():
    repo = new_repo()
    for n in range(4):
        at = T0 + n * 12 * H
        mine = book(100 + n)
        round_(repo, at, mine, [(110, HORDE, churn(mine, n))])
        rep = hm.match_houses(repo, at + 2 * H)
    assert {r["verdict"] for r in repo.query("SELECT verdict FROM house_audit WHERE kind='evidence'")} == {"unopposed"}
    assert audit(repo) == [] and "no other house to compare" in rep[0]["result"]
    assert any("runner-up is unknown" in m for m in hm.pair_state(repo, "us:house:110", MINE, T0 + 3 * DAY)["missing"])


def test_a_contradicting_scan_blocks_promotion_and_is_recorded():
    repo = new_repo()
    good_round(repo, 0, T0 + 8 * H)
    good_round(repo, 1, T0 + 16 * H)
    mine = book(300)                                     # this scan matches house 111, not 110
    round_(repo, T0 + DAY + 8 * H, mine, [(110, HORDE, book(301)), (111, HORDE, churn(mine, 3))])
    hm.match_houses(repo, T0 + DAY + 10 * H)
    assert audit(repo) == [("reject", "auto", "us:house:110", MINE)]
    good_round(repo, 2, T0 + DAY + 16 * H)               # the third supporting scan on a second day: still blocked
    good_round(repo, 3, T0 + 2 * DAY + 8 * H)
    st = hm.pair_state(repo, "us:house:110", MINE, T0 + 2 * DAY + 10 * H)
    assert st["supports"] == 4 and st["support_days"] == 3 and st["contradictions"] == 1 and not st["eligible"]
    assert [a for a in audit(repo) if a[0] != "reject"] == [] and repo.get_market(H110).provisional
    assert status(repo, now=T0 + 2 * DAY + 10 * H)["status"] == "blocked"
    # the contradiction ages out after CONTRA_DAYS; fresh evidence then promotes
    late = T0 + DAY + 8 * H + hm.CONTRA_DAYS * DAY + H
    for n, at in enumerate((late, late + 8 * H, late + DAY)):
        good_round(repo, 10 + n, at)
    assert ("promote", "auto", "us:house:110", MINE) in audit(repo)


def promoted(repo):
    for n, at in enumerate((T0 + 8 * H, T0 + 16 * H, T0 + DAY + 8 * H)):
        good_round(repo, n, at)
    assert audit(repo) == [("promote", "auto", "us:house:110", MINE)]
    return T0 + DAY + 10 * H


def later_round(repo, at, rows_mine, rows_house):
    """After the promotion the house's snapshots are filed under your market by the importer."""
    scan(repo, at, rows_mine)
    assert snapshot(repo, 110, HORDE, at + H // 2, rows_house) == MINE
    return hm.match_houses(repo, at + 2 * H)


def test_later_contradicting_scans_flag_then_demote_an_automatic_mapping():
    repo = new_repo()
    t = promoted(repo)
    before = blizzard_rows_in_mine(repo)
    mine = book(500)
    later_round(repo, t + 8 * H, mine, churn(mine, 1))                    # still matches: nothing happens
    assert status(repo)["disputed"] is False and len(audit(repo)) == 1
    rep = later_round(repo, t + 16 * H, book(501), book(502))             # one scan that does not match
    assert status(repo)["status"] == "matched" and status(repo)["disputed"] is True
    assert "disputed" in rep[0]["result"] and len(audit(repo)) == 1 and blizzard_rows_in_mine(repo) > before
    later_round(repo, t + 17 * H, book(503), book(504))                   # an hour later: the same observation
    assert len(audit(repo)) == 1
    rep = later_round(repo, t + DAY, book(505), book(506))                # a second independent one: taken out
    assert audit(repo)[-1] == ("demote", "auto", "us:house:110", MINE)
    assert blizzard_rows_in_mine(repo) == 0 and repo.get_market(H110).provisional and provisional_rows(repo) > before
    assert repo.one("SELECT verified, market_id FROM market_alias WHERE external_id='us:house:110'") == \
        {"verified": 0, "market_id": H110}
    assert not rep[0]["result"].startswith("matched")
    num = hm.audit_trail(repo, "us:house:110")[0]["detail"]["numbers"]
    assert [c["overlap"] < hm.CONTRA_OVERLAP for c in num["contradicting_scans"]] == [True, True]
    # evidence from before the demotion no longer counts: one good scan does not put it back
    good_round(repo, 20, t + DAY + 8 * H)
    assert audit(repo)[-1][0] == "demote" and hm.pair_state(repo, "us:house:110", MINE, t + 2 * DAY)["supports"] <= 1


def test_your_confirmation_is_flagged_but_never_taken_out_automatically():
    repo = new_repo()
    good_round(repo, 0, T0 + 8 * H)
    r = hm.confirm(repo, "110", MINE, yes=True, now=T0 + 11 * H)
    assert r["applied"] and any("does not meet the automatic rule" in w for w in r["warnings"])
    t = T0 + 12 * H
    for n in range(3):
        later_round(repo, t + n * 8 * H, book(600 + n), book(700 + n))
    assert audit(repo) == [("confirm", "user", "us:house:110", MINE)]
    st = status(repo)
    assert st["status"] == "confirmed" and st["disputed"] and st["contradictions_since"] == 3
    assert "your confirmation stays until you undo it" in st["text"]


def test_your_undo_is_not_overruled_by_the_automatic_rule():
    repo = new_repo()
    t = promoted(repo)
    assert hm.undo(repo, "us:house:110", yes=True, now=t)["applied"]
    for n, at in enumerate((t + 8 * H, t + 16 * H, t + DAY + 8 * H, t + 2 * DAY)):
        good_round(repo, 30 + n, at)
    st = hm.pair_state(repo, "us:house:110", MINE, t + 2 * DAY + 2 * H)
    assert st["eligible"] and audit(repo) == [("promote", "auto", "us:house:110", MINE), ("undo", "user", "us:house:110", MINE)]
    assert status(repo, now=t + 2 * DAY + 2 * H)["status"] == "undone" and repo.get_market(H110).provisional
    assert hm.confirm(repo, "us:house:110", MINE, yes=True, now=t + 3 * DAY)["applied"]         # only you put it back
    assert audit(repo)[-1] == ("confirm", "user", "us:house:110", MINE)


def test_a_house_that_fits_two_of_your_markets_is_not_promoted():
    repo = new_repo(("us", "pvp", "horde"), ("us", "normal", "horde"))
    other = "forever.us.normal.horde"
    for n, at in enumerate((T0 + 8 * H, T0 + 16 * H, T0 + DAY + 8 * H)):
        mine = book(100 + n)
        scan(repo, at, mine)
        scan(repo, at, churn(mine, 40 + n), market=other)
        snapshot(repo, 110, HORDE, at + H // 2, churn(mine, n))
        snapshot(repo, 111, HORDE, at + H // 2, book(200 + n))
        hm.match_houses(repo, at + 2 * H)
    assert hm.pair_state(repo, "us:house:110", MINE, T0 + 2 * DAY)["eligible"]
    assert hm.pair_state(repo, "us:house:110", other, T0 + 2 * DAY)["eligible"]
    assert audit(repo) == [] and repo.get_market(H110).provisional


def test_one_house_per_market_and_the_faction_type_bind_your_confirmation_too():
    repo = new_repo()
    promoted(repo)
    r = hm.confirm(repo, "us:house:111", MINE, yes=True)
    assert not r["ok"] and not r["applied"] and "already has house us:house:110" in r["errors"][0]
    snapshot(repo, 120, "Alliance Auction House", T0, book(1))
    r = hm.confirm(repo, "us:house:120", MINE, yes=True)
    assert not r["applied"] and any("faction type differs" in e for e in r["errors"])
    assert repo.get_market("forever.us.house-120").provisional
