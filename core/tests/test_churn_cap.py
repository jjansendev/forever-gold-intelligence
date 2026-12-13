"""0.26.0: the scan-churn demand proxy compares only the newest CHURN_MAX_SCANS full scans of its window. Reading
every full scan of a week kept the Trading Desk building for hours on an 8.4 GB database."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import analysis
from goldintel.markets import canonical_market

H = 3_600_000
NOW = 1_797_000_000_000
M = "forever.us.pvp.horde"


def _repo_with_scans(n):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for i in range(n):                                  # one 20-stack fewer in every scan, 2 h apart
        obs = [{"item_id": 2589, "quantity": 20, "unit_buyout": 100 + j, "auction_ref": f"s{i}:{j}"}
               for j in range(n - i)]
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - (n - i) * 2 * H, "complete": True,
                                              "observations": obs}, sort_keys=True).encode(),
                         parser="json", market_id=M, scope="all")
    return repo


def test_only_the_newest_scans_are_compared(monkeypatch):
    repo = _repo_with_scans(6)
    full = analysis._scan_churn(repo, M, "2589", NOW, 7)
    assert full["snapshots"] == 6
    monkeypatch.setattr(analysis, "CHURN_MAX_SCANS", 3)
    capped = analysis._scan_churn(repo, M, "2589", NOW, 7)
    assert capped["snapshots"] == 3 and capped["span_days"] < full["span_days"]
    assert capped["method"] == "scan_churn_upper_bound" and capped["units_per_day"] > 0


def test_the_cap_is_a_day_of_scans_or_more():
    assert analysis.CHURN_MAX_SCANS >= 24
