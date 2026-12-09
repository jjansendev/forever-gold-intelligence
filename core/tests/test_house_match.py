"""Matching Blizzard's numbered houses to your markets from your own scans: the whole path, from evidence over
several days to the merge and where later syncs land (rules: sources/house_match.py, docs/HOUSE_MAPPING.md)."""
import json

from goldintel.sources import house_match as hm
from goldintel.sources.blizzard import BlizzardClient, sync_auctions
from goldintel.sources.house_match import match_houses
from goldintel.sources.http import HttpClient, Response

from house_fixture import ALLIANCE, DAY, H, HORDE, MINE, T0, audit, book, churn, new_repo, round_


def three_rounds(repo, extra=()):
    """Three scans on two days, 8 h and 24 h apart: house 110 is yours, 111 another Horde house."""
    for n, at in enumerate((T0 + 10 * H, T0 + 18 * H, T0 + DAY + 10 * H)):
        mine = book(100 + n)
        round_(repo, at, mine, [(110, HORDE, churn(mine, n)), (111, HORDE, book(200 + n)),
                                (120, ALLIANCE, mine), *extra])       # a different faction is never considered
        yield match_houses(repo, at + 2 * H)


def test_clear_match_over_two_days_is_merged_and_future_syncs_land_in_your_market():
    repo = new_repo()
    reports = list(three_rounds(repo))
    assert [r[0]["result"] for r in reports[:2]] == ["collecting evidence: 1 of 3 scans on 1 of 2 days",
                                                     "collecting evidence: 2 of 3 scans on 1 of 2 days"]
    assert reports[2][0]["result"] == f"matched forever.us.house-110 -> {MINE}"
    assert [c["house"] for c in reports[2][0]["candidates"]] == ["forever.us.house-110", "forever.us.house-111"]
    assert repo.get_market("forever.us.house-110") is None
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id=? AND source='blizzard_api'", (MINE,))["n"] > 900
    assert repo.get_market("forever.us.house-111") is not None and repo.get_market("forever.us.house-120") is not None
    assert audit(repo) == [("promote", "auto", "us:house:110", MINE)]
    assert repo.get_setting("house_match")["rule_version"] == hm.RULE_VERSION

    # next sync imports house 110 directly into your market
    def transport(method, url, headers, body, timeout):
        if "oauth" in url:
            return Response(200, b'{"access_token":"t","expires_in":3600}')
        if url.split("?")[0].endswith("/auctions/"):
            return Response(200, json.dumps({"auctions": [{"id": 110, "name": "Horde Auction House"}]}).encode())
        return Response(200, json.dumps({"auctions": [{"id": 5, "item": {"id": 2589}, "quantity": 1, "unit_price": 7,
                                                       "time_left": "LONG"}]}).encode())
    res = sync_auctions(repo, BlizzardClient(http=HttpClient(transport, sleep=lambda s: None), client_id="a", client_secret="b"))
    assert {m for m, _, _ in res} == {MINE}


def test_ambiguous_or_weak_overlap_is_not_merged():
    repo = new_repo()
    for n, at in enumerate((T0 + 10 * H, T0 + 18 * H, T0 + DAY + 10 * H)):
        mine = book(1 + n)
        round_(repo, at, mine, [(110, HORDE, mine[:150] + book(30 + n, 250)), (111, HORDE, mine[150:290] + book(40 + n, 260))])
        rep = match_houses(repo, at + 2 * H)
        assert rep[0]["result"] == "no clear match yet"
    assert repo.get_market("forever.us.house-110") and repo.get_market("forever.us.house-111")
    assert audit(repo) == []


def test_small_scan_is_not_used():
    repo = new_repo()
    round_(repo, T0, book(1, 50), [(110, HORDE, book(1, 50))])
    assert match_houses(repo, T0 + 2 * H)[0]["result"] == "scan too small to match"
    assert repo.one("SELECT COUNT(*) n FROM house_audit")["n"] == 0


def test_a_scan_is_judged_only_once_the_snapshots_around_it_are_in():
    repo = new_repo()
    mine = book(1)
    round_(repo, T0, mine, [(110, HORDE, churn(mine, 1)), (111, HORDE, book(2))])
    assert "compared once the Blizzard snapshots" in match_houses(repo, T0 + hm.SETTLE_MS - 1)[0]["result"]
    assert repo.one("SELECT COUNT(*) n FROM house_audit")["n"] == 0
    match_houses(repo, T0 + hm.SETTLE_MS)
    assert repo.one("SELECT COUNT(*) n FROM house_audit WHERE kind='evidence'")["n"] == 2
