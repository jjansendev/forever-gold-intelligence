"""0.26.0: the house-wide scan-churn read has a time budget. Past it the proxy is unavailable for that build (no
estimate, never zero) instead of holding the disk for hours."""
from goldintel.market import analysis, prefetch
from test_churn_cap import M, NOW, _repo_with_scans


def _churn(repo):
    with prefetch.scope(repo, M, ["2589"], NOW):
        return analysis._scan_churn(repo, M, "2589", NOW, 7)


def test_within_the_budget_the_estimate_is_unchanged():
    repo = _repo_with_scans(6)
    plain = analysis._scan_churn(repo, M, "2589", NOW, 7)
    assert _churn(repo) == plain and plain["units_per_day"] > 0


def test_past_the_budget_there_is_no_estimate_and_never_zero(monkeypatch):
    repo = _repo_with_scans(6)
    monkeypatch.setattr(prefetch, "CHURN_BUDGET_S", [-1.0])
    before = prefetch.CHURN_GAVE_UP[0]
    assert _churn(repo) is None
    assert prefetch.CHURN_GAVE_UP[0] == before + 1
    # the connection still works afterwards (the interrupt does not leak into later statements)
    assert repo.conn.execute("SELECT COUNT(*) FROM auction_observation").fetchone()[0] > 0


def test_a_statement_running_past_the_budget_is_interrupted(monkeypatch):
    repo = _repo_with_scans(6)
    monkeypatch.setattr(prefetch, "CHURN_BUDGET_S", [0.05])
    real = prefetch.HousePrefetch._timed

    def slow(self, cur, sql, params):
        cur.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT COUNT(*) FROM n").fetchall()
        return real(self, cur, sql, params)
    monkeypatch.setattr(prefetch.HousePrefetch, "_timed", slow)
    assert _churn(repo) is None
