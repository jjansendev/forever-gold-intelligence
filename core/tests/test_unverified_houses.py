"""A database whose markets are only Blizzard houses (forever.us.house-NNN: data repo / Blizzard API,
no addon scan matched yet, like the realistic dv2 database) wrote no in-game markets at all: the data
file kept only ids ending in horde/alliance/neutral, so every in-game tab was empty.

Now a house kind with no verified market gets ONE provisional house of that faction, labelled
unverified (markets[kind].uv = the Blizzard house id, uvn = how many such houses had data), chosen
as a character's home house, else the busiest (most recent price history). Nothing is merged: the
house keeps its own market id and data, and a verified market of that kind always wins.

Data: tools/make_sample_db.py (SYNTHETIC) plus provisional houses copied from its Horde prices.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db

from goldintel.companion import datafile
from goldintel.companion.trustexport import market_ids
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.market.history import epoch_day
from goldintel.markets import provisional_blizzard_house
from goldintel.services import Services

HORDE = "forever.us.pvp.horde"


def _house(repo, hid: int, name: str, rows: int | None, *, flag: bool = True) -> str:
    m = provisional_blizzard_house("us", hid, name)
    repo.upsert_market(m)
    if not flag:                     # older databases (dv2) have provisional=0 on house-NNN markets
        repo.conn.execute("UPDATE market SET provisional=0 WHERE market_id=?", (m.market_id,))
    cols = [r["name"] for r in repo.conn.execute("PRAGMA table_info(price_daily)").fetchall() if r["name"] != "market_id"]
    lim = "" if rows is None else f" LIMIT {int(rows)}"
    repo.conn.execute(f"INSERT INTO price_daily (market_id, {', '.join(cols)}) SELECT ?, {', '.join(cols)} "
                      f"FROM price_daily WHERE market_id=? ORDER BY day DESC, item_key{lim}", (m.market_id, HORDE))
    return m.market_id


@pytest.fixture()
def repo(tmp_path):
    r = SQLiteRepository(sample_db(str(tmp_path / "s.db")))
    yield r
    r.close()


def test_a_kind_with_only_blizzard_houses_gets_the_busiest_labelled_unverified(repo):
    small = _house(repo, 110, "Alliance Auction House", 40)
    busy = _house(repo, 111, "Alliance Auction House", 200, flag=False)
    _house(repo, 114, "Horde Auction House", None)             # more data than ours: still not used
    repo.commit()
    before = {r["market_id"]: r["n"] for r in repo.query("SELECT market_id, COUNT(*) n FROM price_daily GROUP BY 1")}
    now = now_ms()
    d = datafile.build(Services(repo, clock=lambda: now), now)
    mk = d["markets"]
    assert set(mk) == {"horde", "neutral", "alliance"}
    assert mk["horde"]["id"] == HORDE and "uv" not in mk["horde"]               # the verified market wins
    assert mk["alliance"]["id"] == busy and mk["alliance"]["uv"] == 111 and mk["alliance"]["uvn"] == 2
    assert mk["alliance"]["items"], "the house's prices reach the game"
    # nothing merged or moved
    after = {r["market_id"]: r["n"] for r in repo.query("SELECT market_id, COUNT(*) n FROM price_daily GROUP BY 1")}
    assert after == before and repo.get_market(small) and repo.get_market(busy)
    # the sections see the same houses, and the cart's trust uses the same mapping
    assert d["ext"]  # built
    assert market_ids(repo, epoch_day(now)) == {k: v["id"] for k, v in mk.items()}


def test_a_characters_home_house_beats_the_busiest(repo):
    _house(repo, 111, "Alliance Auction House", 200)
    home = _house(repo, 112, "Alliance Auction House", 10)
    repo.conn.execute("INSERT INTO character (name, region, faction, home_market_id) VALUES ('Alt', 'us', 'alliance', ?)",
                      (home,))
    repo.commit()
    uv = datafile.unverified_houses(repo, epoch_day(now_ms()), {"horde", "neutral"})
    assert uv == {"alliance": {"id": home, "house": 112, "of": 2}}


def test_only_blizzard_houses_like_dv2(tmp_path):
    """No verified market at all (the data repo only): every kind still gets a house."""
    repo = SQLiteRepository(sample_db(str(tmp_path / "s.db")))
    try:
        _house(repo, 113, "Horde Auction House", None, flag=False)
        _house(repo, 118, "Blackwater Auction House", 50, flag=False)
        repo.conn.execute("DELETE FROM price_daily WHERE market_id LIKE 'forever.us.pvp.%'")
        repo.commit()
        got = [(k, m, (uv or {}).get("house")) for k, m, uv in datafile.file_markets(repo, epoch_day(now_ms()))]
        assert sorted(got) == [("horde", "forever.us.house-113", 113), ("neutral", "forever.us.house-118", 118)]
    finally:
        repo.close()
