"""Your Auctionator scans from the addon's save (GoldIntelDB.atr) into auctionator_price: per house, newest wins,
bad entries skipped; shown beside Umbral's numbers; never published."""
from __future__ import annotations

from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.sources import external_sales as xs

T1 = 1_797_180_000          # seconds (the addon's clock)


def sv(atr: str) -> bytes:
    return ('GoldIntelDB = { ["schema"] = 1, ["chars"] = { ["Tester-PvP"] = { ["info"] = { ["name"] = "Tester", '
            '["realm"] = "PvP", ["faction"] = "Horde", ["region"] = "us" } } }, ["atr"] = ' + atr + ' }').encode()


def test_kept_scans_import_and_the_newest_wins():
    repo = SQLiteRepository()
    rep = import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["n"] = 3, ["p"] = { [2589] = 95, [4306] = 700, '
                                 '[0] = 5, ["x"] = 1, [2996] = -3 } }, ["bogus"] = { ["t"] = 1 } }' % T1),
                         skip_unchanged=False)
    rows = {r["item_id"]: dict(r) for r in repo.query("SELECT * FROM auctionator_price")}
    assert set(rows) == {2589, 4306} and rows[2589]["price"] == 95 and rows[2589]["scanned_at"] == T1 * 1000
    assert rep.auctionator == 2
    assert "horde" in rows[2589]["market_id"]
    # an older scan never replaces a newer one; a newer one does
    import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["p"] = { [2589] = 50 } } }' % (T1 - 3600)), skip_unchanged=False)
    assert repo.one("SELECT price FROM auctionator_price WHERE item_id=2589")["price"] == 95
    import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["p"] = { [2589] = 80 } } }' % (T1 + 3600)), skip_unchanged=False)
    assert repo.one("SELECT price FROM auctionator_price WHERE item_id=2589")["price"] == 80


def test_never_published():
    assert "auctionator_price" in xs.NEVER_PUBLISH


# ── SPEC-2 C1: each item has its own time (ts); t only for a record without ts ──
def _by_item(repo, house=None):
    return {r["item_id"]: dict(r) for r in repo.query("SELECT * FROM auctionator_price")
            if house is None or house in r["market_id"]}


def _imp(repo, atr):
    return import_export(repo, sv(atr), skip_unchanged=False)


def test_each_item_gets_its_own_time():
    repo = SQLiteRepository()
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100, [20] = 200 }, ["ts"] = { [10] = %d, [20] = %d } } }'
         % (T1, T1 - 7200, T1))
    rows = _by_item(repo)
    assert rows[10]["scanned_at"] == (T1 - 7200) * 1000 and rows[20]["scanned_at"] == T1 * 1000


def test_small_later_search_leaves_other_items_untouched():
    repo = SQLiteRepository()
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100, [20] = 200 }, ["ts"] = { [10] = %d, [20] = %d } } }'
         % (T1, T1 - 7200, T1 - 7000))
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 90, [20] = 200 }, ["ts"] = { [10] = %d, [20] = %d } } }'
         % (T1 + 3600, T1 + 3600, T1 - 7000))
    rows = _by_item(repo)
    assert rows[10]["price"] == 90 and rows[10]["scanned_at"] == (T1 + 3600) * 1000
    assert rows[20]["price"] == 200 and rows[20]["scanned_at"] == (T1 - 7000) * 1000   # not re-dated to t


def test_item_missing_from_ts_or_with_bad_ts_is_skipped_never_given_t():
    repo = SQLiteRepository()
    rep = _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100, [20] = 200, [30] = 300, [40] = 400, [50] = 500 }, '
                     '["ts"] = { [10] = %d, [30] = 0, [40] = "x", [50] = -5 } } }' % (T1, T1))
    assert set(_by_item(repo)) == {10}
    assert rep.auctionator == 1 and rep.missing_time.get("auctionator") == 3   # [20], absent from ts, is not counted


def test_older_time_never_replaces_newer_row_from_an_older_save():
    repo = SQLiteRepository()
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100 }, ["ts"] = { [10] = %d } } }' % (T1, T1))
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 50 }, ["ts"] = { [10] = %d } } }' % (T1 - 60, T1 - 60))
    assert _by_item(repo)[10]["price"] == 100
    # equal time: today's behaviour (the stored row stays)
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 70 }, ["ts"] = { [10] = %d } } }' % (T1, T1))
    assert _by_item(repo)[10]["price"] == 100


def test_record_without_ts_imports_with_t_as_before():
    repo = SQLiteRepository()
    rep = _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100, [20] = 200 } } }' % T1)
    rows = _by_item(repo)
    assert rep.auctionator == 2 and {r["scanned_at"] for r in rows.values()} == {T1 * 1000}


def test_both_houses_on_one_day_stay_apart():
    repo = SQLiteRepository()
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100 }, ["ts"] = { [10] = %d } }, '
               '["neutral"] = { ["t"] = %d, ["p"] = { [10] = 40 }, ["ts"] = { [10] = %d } } }' % (T1, T1, T1 + 600, T1 + 600))
    h, nn = _by_item(repo, "horde"), _by_item(repo, "neutral")
    assert h[10]["price"] == 100 and nn[10]["price"] == 40 and nn[10]["scanned_at"] == (T1 + 600) * 1000
    assert h[10]["market_id"] != nn[10]["market_id"]


def test_keys_as_int_str_and_arrays_are_handled_alike():
    repo = SQLiteRepository()
    # string keys in p and ts, and ts as a Lua array (item 1 = first entry) beside p keyed by number
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { ["10"] = 100, [20] = 200 }, ["ts"] = { [10] = %d, ["20"] = %d } } }'
         % (T1, T1 - 5, T1 - 6))
    rows = _by_item(repo)
    assert rows[10]["scanned_at"] == (T1 - 5) * 1000 and rows[20]["scanned_at"] == (T1 - 6) * 1000
    repo = SQLiteRepository()
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { 111, 222 }, ["ts"] = { %d, %d } } }' % (T1, T1 - 5, T1 - 6))
    rows = _by_item(repo)
    assert rows[1]["price"] == 111 and rows[1]["scanned_at"] == (T1 - 5) * 1000
    assert rows[2]["scanned_at"] == (T1 - 6) * 1000


def test_future_ts_is_cut_to_the_files_cap():
    repo = SQLiteRepository()
    far = T1 + 10 * 86400
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100 }, ["ts"] = { [10] = %d } } }' % (T1, far))
    assert _by_item(repo)[10]["scanned_at"] < far * 1000


def test_an_old_record_merged_by_the_new_addon_does_not_warn():
    repo = SQLiteRepository()
    old = ", ".join("[%d] = 5" % i for i in range(100, 200))
    rep = _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100, %s }, ["ts"] = { [10] = %d } } }' % (T1, old, T1))
    assert set(_by_item(repo)) == {10} and rep.auctionator == 1
    assert not rep.missing_time.get("auctionator")


def test_future_t_of_a_record_without_ts_is_cut_too():
    repo = SQLiteRepository()
    far = T1 + 10 * 86400
    _imp(repo, '{ ["horde"] = { ["t"] = %d, ["p"] = { [10] = 100 } } }' % far)
    assert _by_item(repo)[10]["scanned_at"] < far * 1000
