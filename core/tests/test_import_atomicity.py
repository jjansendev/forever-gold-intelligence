"""Atomic SavedVariables import (GI-011, GI-023, GI-010; P2-04, P2-05).

Reproductions from the audit (APP-001, REL-004, INT-005, INT-007) ported to the real fixture format."""
from pathlib import Path

import pytest

from goldintel.companion import importer
from goldintel.companion.importer import ImportSectionError, import_export, orphan_batches, refresh_after_import
from goldintel.db.repository import SQLiteRepository

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()
SAVED = 1795004000                                       # after every time in the fixture
TABLES = ["character", "gold_snapshot", "gold_transaction", "auction_observation", "ingest_batch", "auction_mail",
          "farming_session", "inventory_snapshot", "world_position", "vendor_price", "loot_table_entry",
          "own_auction", "character_profession", "item", "price_daily"]


def with_save(text: str, saved: int = SAVED, key: str = "acc-1") -> str:
    return text.replace('["schema"] = 1,', f'["schema"] = 1,\n\t["accountKey"] = "{key}",\n\t["savedAt"] = {saved},', 1)


def counts(repo):
    return {t: repo.one(f"SELECT COUNT(*) n FROM {t}")["n"] for t in TABLES}


def disk_repo(tmp_path, name="a.db"):
    return SQLiteRepository(tmp_path / name)


def test_section_failure_rolls_back_everything_then_writes_status(tmp_path, monkeypatch):
    """APP-001: mark_transfers raising used to leave the earlier sections committed (and the rollups lost)."""
    repo = disk_repo(tmp_path)
    before = counts(repo)

    def boom(_repo):
        raise RuntimeError("simulated failure late in the import")
    monkeypatch.setattr(importer.ledger, "mark_transfers", boom)
    with pytest.raises(ImportSectionError) as e:
        import_export(repo, with_save(FIX).encode())
    assert e.value.section == "transfers"
    assert counts(repo) == before                                   # nothing of the file is stored
    assert not repo.conn.in_transaction
    st = repo.get_setting("last_addon_import")
    assert st["ok"] is False and "transfers" in st["error"]
    assert repo.get_setting("sv_ack") in (None, {})                 # no ack: the addon keeps everything
    rc = repo.get_setting("sv_receipt")["acc-1"]
    assert rc["ok"] == 0 and "nothing stored" in rc["msg"]
    # a second connection sees the same: the status write did not commit half an import
    other = SQLiteRepository(tmp_path / "a.db")
    assert other.one("SELECT COUNT(*) n FROM ingest_batch")["n"] == 0
    # fixed: the same file imports completely
    monkeypatch.undo()
    rep = import_export(repo, with_save(FIX).encode())
    assert rep.scans_imported == 1 and repo.get_setting("sv_ack")["acc-1"]["t"] == SAVED


def test_helpers_that_commit_do_not_commit_the_import(tmp_path, monkeypatch):
    """write_batch (`with conn`), upsert_market and set_setting commit on their own: inside an import
    they must not, or a later failure leaves their rows behind (REL-004)."""
    repo = disk_repo(tmp_path)
    seen = {}

    def boom(_repo):
        other = SQLiteRepository(tmp_path / "a.db")              # what another connection can see right now
        seen["batches"] = other.one("SELECT COUNT(*) n FROM ingest_batch")["n"]
        seen["markets"] = other.one("SELECT COUNT(*) n FROM market WHERE market_id LIKE 'forever.us.%'")["n"]
        other.close()
        raise RuntimeError("late")
    monkeypatch.setattr(importer.ledger, "mark_transfers", boom)
    with pytest.raises(ImportSectionError):
        import_export(repo, with_save(FIX).encode())
    assert seen == {"batches": 0, "markets": 0}
    assert repo.one("SELECT COUNT(*) n FROM market WHERE market_id LIKE 'forever.us.%'")["n"] == 0


def test_future_scan_is_skipped_and_the_rest_imports():
    """INT-007 / GI-023: a scan dated after the file's own save time is skipped with a warning; sessions,
    diagnostics, the status and the ack (with the scan in skip) still happen. The Mac clock is not used."""
    future = FIX.replace('["id"] = "Player-0-0A1B2C3D-1795001000",\n\t\t\t["t"] = 1795001000,',
                         '["id"] = "Player-0-0A1B2C3D-1795009000",\n\t\t\t["t"] = 1795009000,', 1)
    assert future != FIX
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(future).encode())
    assert rep.scans_imported == 0
    assert "Player-0-0A1B2C3D-1795009000" in rep.skipped_scans
    assert any("in the future" in w for w in rep.warnings)
    assert rep.sessions == 1 and repo.one("SELECT COUNT(*) n FROM addon_diagnostic")["n"] == 2
    assert repo.get_setting("last_addon_import")["ok"] is True
    ack = repo.get_setting("sv_ack")["acc-1"]
    assert ack == {"t": SAVED, "skip": ["Player-0-0A1B2C3D-1795009000"]}
    assert repo.one("SELECT COUNT(*) n FROM ingest_batch")["n"] == 0


def test_clock_skew_against_the_mac_does_not_matter(monkeypatch):
    """Scan times come from the realm (GetServerTime); a Mac clock that is behind must not reject them."""
    import goldintel.companion.importer as imp
    monkeypatch.setattr(imp, "now_ms", lambda: (SAVED - 3600) * 1000)    # Mac an hour behind the realm
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(FIX).encode())
    assert rep.scans_imported == 1 and not rep.skipped_scans


def test_empty_location_clears_stale_stock():
    """INT-005 / GI-010: WoW writes an emptied table as {} (parsed as []): the location is empty now.
    SPEC-1 C1: only when it says it read slots (`slots` > 0); an empty record without them is unknown."""
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    cid = repo.one("SELECT character_id FROM character WHERE name='Testchar'")["character_id"]
    assert {r["location"]: r["quantity"] for r in repo.latest_inventory(cid)} == {"bags": 40}
    emptied = FIX.replace('["t"] = 1795003600,\n\t\t\t\t\t["items"] = {\n\t\t\t\t\t\t[9000001] = 40,\n\t\t\t\t\t},',
                          '["t"] = 1795003700,\n\t\t\t\t\t["slots"] = 16,\n\t\t\t\t\t["items"] = {\n\t\t\t\t\t},', 1)
    assert emptied != FIX
    import_export(repo, with_save(emptied, SAVED + 200).encode())
    assert repo.latest_inventory(cid) == []
    # an OLDER file with an empty bag must not wipe the newer state, nor the history
    import_export(repo, with_save(FIX, SAVED + 300).encode())        # bags 40 at 1795003600 (older)
    assert repo.latest_inventory(cid) == []


def test_reimport_is_still_idempotent():
    repo = SQLiteRepository()
    a = import_export(repo, with_save(FIX).encode())
    c1 = counts(repo)
    b = import_export(repo, with_save(FIX).encode())
    assert counts(repo) == c1
    assert a.scans_imported == 1 and b.scans_imported == 0 and b.scans_skipped == 2   # duplicate + failed/empty
    assert b.skipped_scans == []                                    # a duplicate is stored: fine to prune


def test_rollups_heal_for_batches_stored_without_them(tmp_path):
    """GI-011: an import whose rollup step never ran left price_daily empty for good (the re-import is a
    duplicate). The next import's refresh (or any refresh) builds them."""
    repo = disk_repo(tmp_path)
    rep = import_export(repo, with_save(FIX).encode())
    assert rep.batch_ids and repo.one("SELECT COUNT(*) n FROM price_daily")["n"] == 0   # rollup not run ("crash")
    assert repo.get_setting("rollup_pending") == rep.batch_ids
    rep2 = import_export(repo, with_save(FIX).encode())             # duplicate: no new batch ids
    assert rep2.batch_ids == []
    n = refresh_after_import(repo, rep2)
    assert n > 0 and repo.one("SELECT COUNT(*) n FROM price_daily")["n"] > 0
    assert repo.get_setting("rollup_pending") == []


def test_orphan_batches_found_without_pending_marker(tmp_path):
    """Databases from before this fix have no rollup_pending list: batches without a rollup are found."""
    import time
    repo = disk_repo(tmp_path)
    now = int(time.time())
    fresh = FIX.replace("1795001000", str(now - 600))
    rep = import_export(repo, with_save(fresh, now).encode())
    repo.set_setting("rollup_pending", [])                           # as an old database would look
    assert orphan_batches(repo) == rep.batch_ids
    refresh_after_import(repo, None)
    assert orphan_batches(repo) == []


def test_dispatch_rolls_back_a_failed_handler(tmp_path):
    """api/server.py dispatch used to COMMIT whatever a failing handler had written."""
    from goldintel.api.server import App, ApiError
    app = App(str(tmp_path / "s.db"))
    s = app.services()

    def bad(svc, q, b):
        svc.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES ('half', '1')")
        raise ApiError(400, "boom")
    app._dispatch = lambda svc, *a, **k: bad(svc, None, None)
    app.services = lambda: s
    with pytest.raises(ApiError):
        app.dispatch("POST", "/api/x", {}, b"")
    assert s.repo.get_setting("half") is None


def test_import_endpoint_maps_any_failure_to_400(tmp_path, monkeypatch):
    from goldintel.api.server import App, ApiError
    app = App(str(tmp_path / "s.db"))
    s = app.services()
    monkeypatch.setattr(importer.ledger, "mark_transfers", lambda r: (_ for _ in ()).throw(KeyError("x")))
    with pytest.raises(ApiError) as e:
        app.import_sv(s, {}, with_save(FIX).encode())
    assert e.value.status == 400 and "transfers" in str(e.value)
    assert s.repo.one("SELECT COUNT(*) n FROM ingest_batch")["n"] == 0
