"""UI review wave 3, H2: the Farming page's Rankings ("Realised GPH (actual)", farming/realized.by_zone) and
Recorded sessions ("Realised so far", attribution._finish) must use one rule. A zone figure pools only the
sessions whose own realised figure is shown (match confidence not low, a sale mail exists); a zone with none
of them gets no number and the sessions' own note."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from gph_attribution_fixture import H, ORE, T0, World

from goldintel.farming import attribution as A
from goldintel.farming.realized import by_zone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build  # noqa: E402

HORDE = "forever.us.pvp.horde"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("farmagree") / "sample.db"))


def _pooled(sessions: list[dict]) -> int | None:
    shown = [x for x in sessions if x["gph"]["gph_realised_so_far"] is not None and x["realized"]["hours"]]
    hours = sum(x["realized"]["hours"] for x in shown)
    return round(sum(x["realized"]["realized_total"] for x in shown) / hours) if hours else None


def test_rankings_and_sessions_agree_on_the_sample_data(sample, tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    from goldintel.db.repository import SQLiteRepository
    from goldintel.services import Services
    db = str(tmp_path / "gi.db")
    shutil.copy(sample, db)
    d = Services(SQLiteRepository(db)).farming(HORDE)
    zones = d["rankings"]["highest_gph"]
    assert zones and d["sessions"]
    for z in zones:
        mine = [x for x in d["sessions"] if (x.get("zone") or "unknown") == z["zone"]]
        assert mine, z["zone"]
        assert z["realized_gph"] == _pooled(mine), z["zone"]
        if all(x["gph"]["gph_realised_so_far"] is None for x in mine):
            # no session shows a number: neither does the zone, and it carries the sessions' own note
            assert z["realized_gph"] is None and z["sold_share"] is None and z["realised_status"] == "none"
            assert z["realised_note"] in {x["gph"]["realised_note"] for x in mine}
    # the sample has no auction sale mail: before H2 the Rankings showed a coin-only figure here (2g 25s for
    # Sample Marsh) while its session row said "no sales data"
    marsh = next(z for z in zones if z["zone"] == "Sample Marsh")
    assert marsh["realized_gph"] is None and marsh["realised_note"].startswith("no sales data")


def test_zone_pools_only_the_sessions_whose_figure_is_shown():
    w = World()
    ok = w.session(T0, 2, {ORE: 40}, coin=3000, zone="Durotar")
    w.mail("sale", T0 + 5 * H, ORE, 40, gross=8000)
    low = w.session(T0 + 20 * H, 1, {ORE: 100}, coin=900, zone="Durotar")   # nothing of it sold or seen: low
    res = A.attribute(w.repo)["sessions"]
    assert res[ok]["gph_realised_so_far"] == 5300 and res[low]["gph_realised_so_far"] is None
    z = by_zone([{"session_id": ok, "zone": "Durotar"}, {"session_id": low, "zone": "Durotar"}], res)["Durotar"]
    assert z["realized_gph"] == 5300 and z["sold_share"] == 1.0          # the low-confidence session is left out
    assert z["realised_status"] == "partial" and (z["realised_sessions"], z["sessions_with_hours"]) == (1, 2)
    assert "1 of 2 sessions" in z["realised_note"]
    only_low = by_zone([{"session_id": low, "zone": "Barrens"}], res)["Barrens"]
    assert only_low["realized_gph"] is None and only_low["realised_status"] == "none"
    assert only_low["realised_note"] == res[low]["realised_note"]
