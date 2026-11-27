"""Addon scans with identical listings merged into one row with a count (addon 0.10.8+), and the
older one-row-per-listing format: both import to the same observations. SYNTHETIC rows."""
from goldintel.companion.importer import import_export, parse_scan_row
from goldintel.db.repository import SQLiteRepository

T = 1_795_000_000


def sv(entries, sid, merged=False):
    rows = ", ".join('"%s"' % e for e in entries)
    return ('GoldIntelDB = { ["schema"] = 1, ["scans"] = { { ["id"] = "%s", ["t"] = %d, ["tEnd"] = %d, '
            '["status"] = "complete", ["faction"] = "horde", ["mode"] = "replicate", %s["entries"] = { %s } } } }'
            % (sid, T, T + 60, '["merged"] = 1, ' if merged else "", rows)).encode()


def observations(repo):
    return sorted((r["item_id"], r["quantity"], r["unit_buyout"]) for r in repo.query(
        "SELECT item_id, quantity, unit_buyout FROM auction_observation WHERE source='addon'"))


def test_parse_row_with_and_without_count():
    old = parse_scan_row("2589,20,2000,0,1,5,")
    assert old["times"] == 1 and old["count"] == 20 and old["buyout"] == 2000
    merged = parse_scan_row("2589,20,2000,0,1,5,,3")
    assert merged["times"] == 3 and merged["count"] == 20 and merged["variant"] is None
    linked = parse_scan_row("15211,1,90000,0,2,25,item:15211:0:0:0:0:0:1017:0,2")
    assert linked["times"] == 2 and linked["variant"] == "sfx:1017"
    assert parse_scan_row("15211,1,90000,0,2,25,item:15211:0:0:0:0:0:1017:0")["times"] == 1


def test_old_and_merged_scans_import_the_same_listings():
    old_rows = ["2589,20,2000,0,1,5,"] * 3 + ["2589,5,600,0,1,5,", "15211,1,90000,0,2,25,item:15211:0:0:0:0:0:1017:0"] * 1
    merged_rows = ["2589,20,2000,0,1,5,,3", "2589,5,600,0,1,5,", "15211,1,90000,0,2,25,item:15211:0:0:0:0:0:1017:0"]
    a, b = SQLiteRepository(), SQLiteRepository()
    ra = import_export(a, sv(old_rows, "Me-1"))
    rb = import_export(b, sv(merged_rows, "Me-1", merged=True))
    assert ra.scans_imported == rb.scans_imported == 1
    assert observations(a) == observations(b)
    assert len(observations(b)) == 5 and rb.scan_rows == 5 and rb.scan_rows_rejected == 0
    # each expanded listing keeps its own ref, so re-importing the same file adds nothing
    again = import_export(b, sv(merged_rows, "Me-1", merged=True))
    assert again.scans_imported == 0 and len(observations(b)) == 5


def test_bad_count_is_rejected_not_imported():
    repo = SQLiteRepository()
    rep = import_export(repo, sv(["2589,20,2000,0,1,5,,0", "2589,5,600,0,1,5,"], "Me-2", merged=True))
    assert len(observations(repo)) == 1 and rep.scan_rows_rejected == 1
