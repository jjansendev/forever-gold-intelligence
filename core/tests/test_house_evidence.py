"""House mapping, step 1: evidence (sources/house_match.collect_evidence). What one scan says about each
candidate house, how the best and the runner-up are recorded, the faction-type constraint, and your own
auctions' ids. Separation numbers measured on the real shared data are in docs/HOUSE_MAPPING.md; here the
same shapes are rebuilt from synthetic books."""
from collections import Counter

import pytest

from goldintel.markets import (blizzard_house_alias, canonical_market, house_faction_consistent, parse_blizzard_house,
                               provisional_blizzard_house)
from goldintel.sources import house_match as hm

from house_fixture import ALLIANCE, DAY, H, HORDE, MINE, NEUTRAL, T0, audit, book, churn, new_repo, round_, scan, similar, snapshot


def ev(repo, house=None):
    q = "SELECT * FROM house_audit WHERE kind='evidence'" + (" AND house=?" if house else "") + " ORDER BY scan_at, rank"
    return repo.query(q, (house,) if house else ())


def test_overlap_is_a_multiset_share_of_the_smaller_book():
    a = Counter({("1", 5, 100): 3, ("2", 1, 50): 1})
    b = Counter({("1", 5, 100): 2, ("2", 1, 51): 4, ("3", 1, 9): 4})
    assert hm.overlap(a, b) == (2, 0.5)                 # two of the three identical stacks match; 2 / min(4, 10)
    assert hm.overlap(a, a) == (4, 1.0)
    assert hm.overlap(a, Counter()) == (0, 0.0)


def test_house_ids_parse_and_the_name_is_a_constraint_only():
    assert parse_blizzard_house("us:house:113") == parse_blizzard_house("forever.us.house-113") == ("us", 113)
    assert parse_blizzard_house("113", "us") == ("us", 113) and blizzard_house_alias("US", 113) == "us:house:113"
    for bad in ("113", "forever.us.pvp.horde", "xx:house:1", ""):
        with pytest.raises(ValueError):
            parse_blizzard_house(bad)
    horde, pvp = provisional_blizzard_house("us", 113, HORDE), canonical_market("us", "pvp", "horde")
    assert horde.ruleset is None and horde.provisional                         # the name never gives the ruleset
    assert house_faction_consistent(horde, pvp) is True
    assert house_faction_consistent(horde, canonical_market("us", "normal", "horde")) is True      # ... so both fit
    assert house_faction_consistent(horde, canonical_market("us", "pvp", "alliance")) is False
    assert house_faction_consistent(horde, canonical_market("eu", "pvp", "horde")) is False
    assert house_faction_consistent(provisional_blizzard_house("us", 9, "Auction House"), pvp) is None


def test_one_scan_records_best_and_runner_up_and_merges_nothing():
    repo = new_repo()
    mine = book(1)
    round_(repo, T0, mine, [(110, HORDE, churn(mine, 1)), (111, HORDE, book(2)), (112, HORDE, book(3))])
    hm.match_houses(repo, T0 + 2 * H)
    rows = ev(repo)
    assert (rows[0]["house"], rows[0]["rank"], rows[0]["verdict"]) == ("us:house:110", 1, "support")
    assert sorted((r["house"], r["verdict"]) for r in rows[1:]) == [("us:house:111", "contradict"), ("us:house:112", "contradict")]
    best = rows[0]
    assert best["candidates"] == 3 and best["runner_up"] in ("us:house:111", "us:house:112")
    assert best["overlap"] > 0.7 and best["runner_up_overlap"] < 0.05 and best["margin"] >= hm.MIN_MARGIN
    assert best["mine"] == 400 and best["shared"] == round(best["overlap"] * min(best["mine"], best["theirs"]))
    assert best["snapshot_at"] == T0 + H // 2 and best["rule_version"] == hm.RULE_VERSION and best["actor"] == "auto"
    assert all(r["runner_up"] == "us:house:110" for r in rows[1:])             # for the others the runner-up is the best
    assert repo.get_market("forever.us.house-110").provisional and audit(repo) == []
    st = [h for h in hm.houses(repo, T0 + 2 * H) if h["house"] == "us:house:110"][0]
    assert st["status"] == "collecting" and st["candidate"] == MINE and "2 more scan(s)" in st["text"]
    hm.match_houses(repo, T0 + 3 * H)                                           # judged once: no second row
    assert len(ev(repo)) == 3


def test_only_houses_of_the_same_region_and_faction_type_are_candidates():
    repo = new_repo()
    mine = book(1)
    scan(repo, T0, mine)
    snapshot(repo, 120, ALLIANCE, T0 + H // 2, mine)                            # identical books, wrong type
    snapshot(repo, 130, NEUTRAL, T0 + H // 2, mine)
    snapshot(repo, 140, "Auction House", T0 + H // 2, mine)                     # no faction in the name: unknown
    snapshot(repo, 110, HORDE, T0 + H // 2, mine, region="eu")                  # another region
    rep = hm.match_houses(repo, T0 + 2 * H)
    assert ev(repo) == [] and rep[0]["result"] == "no Blizzard house of this faction type imported yet"
    assert sum(1 for h in hm.houses(repo) if h["status"] == "provisional") == 4


def test_a_snapshot_outside_the_window_is_not_evidence():
    repo = new_repo()
    mine = book(1)
    scan(repo, T0, mine)
    snapshot(repo, 110, HORDE, T0 + hm.WINDOW_MS + 60_000, mine)
    hm.match_houses(repo, T0 + 4 * H)
    assert ev(repo) == []


def own_auction(repo, auction_id, item, qty, buyout, at, market=MINE):
    repo.conn.execute(
        "INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, buyout, first_seen, "
        "last_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)", (auction_id, 1, "f", market, item, qty, buyout, at, at, at))
    repo.conn.commit()


def test_your_own_auction_in_exactly_one_house_promotes_with_one_overlap_confirmation():
    """Two Horde houses with nearly the same book: overlap cannot tell them apart ('ambiguous'). Your own
    auction, found under its id with the same item and price in house 110 only, settles it (rule B)."""
    repo = new_repo()
    mine = book(1)
    a = churn(mine, 1)
    b = similar(a, 5, same=0.95)
    scan(repo, T0, mine)
    own_auction(repo, 777_001, a[0][0], a[0][1], a[0][1] * a[0][2], T0 - H)
    snapshot(repo, 110, HORDE, T0 + H // 2, a, ids=[777_001] + list(range(1, len(a))))
    snapshot(repo, 111, HORDE, T0 + H // 2, b, ids=list(range(50_000, 50_000 + len(b))))
    hm.match_houses(repo, T0 + 2 * H)
    r110, r111 = ev(repo, "us:house:110")[0], ev(repo, "us:house:111")[0]
    assert r110["verdict"] == "ambiguous" and r110["margin"] < hm.MIN_MARGIN
    assert (r110["own_checked"], r110["own_found"], r110["own_elsewhere"]) == (1, 1, 0)
    assert (r111["own_found"], r111["own_elsewhere"]) == (0, 1) and r111["verdict"] == "contradict"
    assert audit(repo) == [("promote", "auto", "us:house:110", MINE)]
    assert repo.get_market("forever.us.house-110") is None and repo.get_market("forever.us.house-111").provisional
    num = hm.audit_trail(repo, "us:house:110")[0]["detail"]["numbers"]
    assert num["rule"] == "B" and num["own_auction_matches"] == 1 and num["rules"]["version"] == hm.RULE_VERSION


def test_an_auction_id_with_another_item_or_price_is_not_your_auction():
    repo = new_repo()
    mine = book(1)
    a = churn(mine, 1)
    scan(repo, T0, mine)
    own_auction(repo, 777_001, a[0][0] + 1, a[0][1], a[0][1] * a[0][2], T0 - H)          # same id, another item
    own_auction(repo, 777_002, a[1][0], a[1][1], a[1][1] * a[1][2] * 2, T0 - H)          # same id, another price
    snapshot(repo, 110, HORDE, T0 + H // 2, a, ids=[777_001, 777_002] + list(range(2, len(a))))
    snapshot(repo, 111, HORDE, T0 + H // 2, book(9))
    hm.match_houses(repo, T0 + 2 * H)
    r = ev(repo, "us:house:110")[0]
    assert (r["own_checked"], r["own_found"]) == (2, 0) and audit(repo) == []


def test_separation_on_books_shaped_like_the_measured_ones():
    """The shapes measured on the real data (docs/HOUSE_MAPPING.md): the true house an hour later, an unrelated
    house, and a decoy sharing a fifth of the listings. Only the first is 'support'; the decoy alone would pass
    MIN_OVERLAP-like levels on a looser rule, which is why the margin over the runner-up is required."""
    repo = new_repo()
    mine = book(1, n=3000, items=500)
    true = churn(mine, 1, keep=0.8, new=450)
    decoy = [x if k % 5 == 0 else (x[0], x[1], x[2] + 1 + k % 3) for k, x in enumerate(mine)]
    round_(repo, T0, mine, [(110, HORDE, true), (111, HORDE, book(2, n=3000, items=500)), (112, HORDE, decoy)])
    hm.match_houses(repo, T0 + 2 * H)
    got = {r["house"]: (r["overlap"], r["verdict"]) for r in ev(repo)}
    assert got["us:house:110"][0] > 0.75 and got["us:house:111"][0] < 0.02 and 0.15 < got["us:house:112"][0] < 0.25
    assert got["us:house:110"][1] == "support" and got["us:house:112"][1] == "contradict"
    assert ev(repo, "us:house:110")[0]["runner_up"] == "us:house:112"


def test_two_scans_within_six_hours_are_one_observation():
    repo = new_repo()
    for n, at in enumerate((T0, T0 + 2 * H, T0 + 4 * H, T0 + DAY, T0 + DAY + 3 * H)):
        mine = book(10 + n)
        round_(repo, at, mine, [(110, HORDE, churn(mine, n)), (111, HORDE, book(50 + n))])
        hm.collect_evidence(repo, at + 2 * H)
    st = hm.pair_state(repo, "us:house:110", MINE, T0 + 2 * DAY)
    assert st["scans"] == 5 and st["supports"] == 2 and st["support_days"] == 2 and not st["eligible"]
