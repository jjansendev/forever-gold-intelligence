"""Import correctness and identity (GI-009, GI-029, GI-030, GI-031, GI-032, GI-055, GI-066; P2-03, P2-06,
P2-07, P2-08, P2-10). Cases from the integration audit's t_sync.py, inverted to the expected result."""
from pathlib import Path

from goldintel.companion.importer import import_export, parse_owned_line
from goldintel.db.repository import SQLiteRepository

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()
SAVED = 1795004000


def with_save(text, saved=SAVED, key="acc-1"):
    return text.replace('["schema"] = 1,', f'["schema"] = 1,\n\t["accountKey"] = "{key}",\n\t["savedAt"] = {saved},', 1)


def owned(text, t, line):
    return text.replace('["moneyLog"]', f'["owned"] = {{ ["f"] = {{ ["t"] = {t}, ["list"] = {{ "{line}" }} }} }},\n\t\t\t["moneyLog"]', 1)


def test_older_file_after_newer_keeps_the_newer_own_auctions():
    """t_older_file_after_newer: own auctions regressed from 111 back to 99."""
    repo = SQLiteRepository()
    import_export(repo, with_save(owned(FIX, 1795090000, "9000001,20,5000,0,172800,111"), 1795090100).encode())
    rep = import_export(repo, with_save(owned(FIX, 1795003600, "9000001,10,9000,0,172800,99")).encode())
    assert [r["auction_id"] for r in repo.query("SELECT auction_id FROM own_auction")] == [111]
    assert rep.older_ignored.get("own auctions") == 1
    # and an emptied list at a newer time still clears them
    import_export(repo, with_save(FIX.replace('["moneyLog"]', '["owned"] = { ["f"] = { ["t"] = 1795095000, ["list"] = {} } },\n\t\t\t["moneyLog"]', 1),
                                  1795095100).encode())
    assert repo.query("SELECT * FROM own_auction") == []


def test_older_file_does_not_roll_back_item_metadata_or_trainers():
    repo = SQLiteRepository()
    newer = FIX.replace('["name"] = "Test Ore",\n\t\t\t["q"] = 1,\n\t\t\t["sell"] = 5,', '["name"] = "Test Ore",\n\t\t\t["q"] = 1,\n\t\t\t["sell"] = 7,', 1) \
               .replace('["sell"] = 7,\n\t\t\t["stack"] = 20,\n\t\t\t["t"] = 1795000000,', '["sell"] = 7,\n\t\t\t["stack"] = 20,\n\t\t\t["t"] = 1795050000,', 1)
    assert "1795050000" in newer
    tr = '["trainers"] = { ["Mining"] = { ["Smelt Iron"] = { ["s"] = 125, ["c"] = %d, ["l"] = 10, ["t"] = %d } } },\n\t["settings"]'
    import_export(repo, with_save(newer.replace('["settings"]', tr % (500, 1795050000), 1)).encode())
    import_export(repo, with_save(FIX.replace('["settings"]', tr % (900, 1795000000), 1)).encode())
    it = repo.items([9000001])[9000001]
    assert it["vendor_sell"] == 7 and it["updated_at"] == 1795050000 * 1000
    assert repo.one("SELECT cost FROM trainer_service WHERE name='Smelt Iron'")["cost"] == 500


def test_drop_totals_are_kept_per_account():
    """Cumulative drops: the second account's file used to replace the first's totals."""
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX, key="acc-A").encode())
    other = FIX.replace('["object:9800001"] = { ["w"] = 20, ["items"] = { [9000005] = { ["d"] = 20, ["q"] = 50 }',
                        '["object:9800001"] = { ["w"] = 10, ["items"] = { [9000005] = { ["d"] = 5, ["q"] = 10 }', 1)
    assert other != FIX
    import_export(repo, with_save(other, key="acc-B").encode())
    r = repo.one("SELECT drop_rate, sample_size, avg_quantity FROM loot_table_entry WHERE object_id=9800001 AND item_id=9000005")
    assert r["sample_size"] == 30                                 # 20 + 10 nodes
    assert abs(r["drop_rate"] - 25 / 30) < 1e-9                   # (20 + 5) drops / 30 nodes
    assert abs(r["avg_quantity"] - round(60 / 25, 3)) < 1e-9      # (50 + 10) units / 25 drops
    # an older save of account A changes nothing
    import_export(repo, with_save(other, saved=SAVED - 100, key="acc-A").encode())
    assert repo.one("SELECT sample_size FROM loot_table_entry WHERE object_id=9800001 AND item_id=9000005")["sample_size"] == 30


def test_missing_timestamps_are_skipped_not_1970():
    """t_zero_vs_missing (INT-017): money without t was a snapshot at epoch 0."""
    txt = FIX.replace('["copper"] = 1234567,\n\t\t\t\t["t"] = 1795003600,', '["copper"] = 1234567,', 1) \
             .replace('["id"] = "Player-0-0A1B2C3D-1795001000",\n\t\t\t["t"] = 1795001000,', '["id"] = "Player-0-0A1B2C3D-1795001000",', 1)
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(txt).encode())
    assert repo.one("SELECT MIN(observed_at) t FROM gold_snapshot")["t"] > 0
    assert rep.missing_time.get("gold") == 1 and rep.missing_time.get("scan") == 1
    assert rep.scans_imported == 0 and rep.skipped_scans == ["Player-0-0A1B2C3D-1795001000"]
    assert repo.one("SELECT COUNT(*) n FROM ingest_batch WHERE observed_at < 1000")["n"] == 0
    assert any("without a time" in w for w in rep.warnings)


def test_scans_and_deposits_use_the_characters_region():
    """t_region (INT-008): an EU character's scan went into a US market."""
    txt = FIX.replace('["region"] = "us"', '["region"] = "eu"').replace(
        '\t["settings"]', '\t["deposits"] = { ["9000001:20:1:horde"] = "60,quote,1795001000" },\n\t["settings"]', 1)
    assert '"deposits"' in txt
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(txt).encode())
    assert rep.deposits == 1
    assert {r["market_id"] for r in repo.query("SELECT market_id FROM ingest_batch")} == {"forever.eu.pvp.horde"}
    assert {r["home_market_id"] for r in repo.query("SELECT home_market_id FROM character")} == {"forever.eu.pvp.horde"}
    assert {r["market_id"] for r in repo.query("SELECT market_id FROM auction_deposit")} == {"forever.eu.pvp.horde"}


def test_same_name_on_two_realms_are_two_characters():
    """t_same_name_two_realms (INT-009): 3 addon characters became 2; gold snapshots interleaved."""
    twin = '''		["Player-7-0BBBBBBB"] = {
			["info"] = { ["name"] = "Testchar", ["faction"] = "alliance", ["region"] = "us", ["realm"] = "Other",
			             ["guid"] = "Player-7-0BBBBBBB", ["t"] = 1795000000 },
			["money"] = { ["copper"] = 999, ["t"] = 1795003600 },
		},
		["Player-0-0FFFFFFF"] = {'''
    txt = FIX.replace('''		["Player-0-0FFFFFFF"] = {''', twin, 1).replace(
        '["guid"] = "Player-0-0A1B2C3D",', '["guid"] = "Player-0-0A1B2C3D",\n\t\t\t\t["realm"] = "Home",', 1)
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(txt).encode())
    assert rep.characters == 3
    rows = repo.query("SELECT character_id, name, realm, guid FROM character WHERE name='Testchar' ORDER BY realm")
    assert [(r["realm"], r["guid"]) for r in rows] == [("Home", "Player-0-0A1B2C3D"), ("Other", "Player-7-0BBBBBBB")]
    gold = {r["character_id"]: r["copper"] for r in repo.query("SELECT character_id, copper FROM gold_snapshot WHERE observed_at=1795003600000")}
    assert sorted(gold.values()) == [999, 1234567] and len(gold) == 2
    # re-import: same ids
    import_export(repo, with_save(txt).encode())
    assert repo.one("SELECT COUNT(*) n FROM character")["n"] == 3


def test_existing_character_rows_keep_their_ids_when_realms_arrive():
    repo = SQLiteRepository()
    old = repo.upsert_character("Testchar", "us", faction="horde")          # as an older import stored it
    import_export(repo, with_save(FIX.replace('["guid"] = "Player-0-0A1B2C3D",',
                                              '["guid"] = "Player-0-0A1B2C3D",\n\t\t\t\t["realm"] = "Home",', 1)).encode())
    r = repo.one("SELECT * FROM character WHERE name='Testchar'")
    assert r["character_id"] == old and r["realm"] == "Home" and r["guid"] == "Player-0-0A1B2C3D"


def test_owned_unit_price_contract():
    """t_owned_buyout_semantics (INT-010): one reading of the owned-auction line, an explicit unit."""
    assert parse_owned_line("9000001,20,500,0,172800,111,25") == {
        "item_id": 9000001, "quantity": 20, "buyout": 500, "status": 0, "time_left_s": 172800, "auction_id": 111, "unit": 25}
    assert parse_owned_line("9000001,20,150,0,172800,111")["unit"] is None          # older addon: unknown
    assert parse_owned_line("9000001,20,150,0,172800,111,")["unit"] is None         # commodity status not known yet
    assert parse_owned_line("9000001,0,150,0,1") is None
    from goldintel.services import Services
    repo = SQLiteRepository()
    import_export(repo, with_save(owned(FIX, 1795003600, "9000001,20,500,0,172800,111,25")).encode())
    a = repo.one("SELECT buyout, unit_price FROM own_auction")
    assert (a["buyout"], a["unit_price"]) == (500, 25)
    rows = Services(repo).my_auctions()
    rows = rows.get("auctions") if isinstance(rows, dict) else rows
    unit_fields = [v for k, v in rows[0].items() if k in ("unit", "unit_price", "unit_buyout")]
    assert 25 in unit_fields or 25.0 in unit_fields, rows[0]


def test_identical_mails_are_three_records_and_old_fingerprints_stay():
    """t_mail_collapse (INT-004) inverted: 3 identical sales -> 3 rows; a re-import adds none; a
    record without k (schema 1) keeps the fingerprint older imports stored."""
    sales = "".join('{ ["t"] = 1795002000, ["rt"] = 1795003000, ["id"] = 9000001, ["name"] = "Test Ore", ["qty"] = 20, '
                    f'["gross"] = 1000, ["cut"] = 50, ["net"] = 950, ["buyer"] = "B", ["house"] = "Horde Auction House", ["k"] = {k} }}, '
                    for k in (1, 2, 3))
    txt = FIX.replace('["moneyLog"]', f'["sales"] = {{ {sales} }},\n\t\t\t["moneyLog"]', 1)
    repo = SQLiteRepository()
    rep = import_export(repo, with_save(txt).encode())
    assert rep.mail == 3 and repo.one("SELECT COUNT(*) n FROM auction_mail")["n"] == 3
    assert import_export(repo, with_save(txt).encode()).mail == 0
    fps = sorted(r["fingerprint"] for r in repo.query("SELECT fingerprint FROM auction_mail"))
    cid = repo.one("SELECT character_id FROM character WHERE name='Testchar'")["character_id"]
    base = f"{cid}|sale|Test Ore|20|1000|{1795002000 // 600}"
    assert fps == [base, base + "#2", base + "#3"]


def test_addon_diagnostic_has_one_row_per_check():
    """GI-055: every import added every account-wide check again (NULL in the primary key)."""
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    import_export(repo, with_save(FIX, SAVED + 10).encode())
    assert repo.one("SELECT COUNT(*) n FROM addon_diagnostic")["n"] == 2


def _realm_fixture():
    txt = FIX.replace('["guid"] = "Player-0-0A1B2C3D",', '["guid"] = "Player-0-0A1B2C3D",\n\t\t\t\t["realm"] = "Living Flame",', 1)
    return with_save(txt.replace('\t["settings"]', '\t["deposits"] = { ["9000001:20:1:horde"] = "60,quote,1795001000" },\n\t["settings"]', 1))


def test_per_realm_markets_are_a_switch_off_by_default():
    """GI-030 remainder: per-realm markets exist in the data model behind markets.per_realm (off until
    the client shows each realm has its own auction houses, C-22). Off: the ids stay as they were."""
    repo = SQLiteRepository()
    import_export(repo, _realm_fixture().encode())
    assert {r["market_id"] for r in repo.query("SELECT market_id FROM ingest_batch")} == {"forever.us.pvp.horde"}
    assert repo.get_market("forever.us.pvp.horde").realm is None


def test_per_realm_markets_file_the_addons_data_by_realm():
    from goldintel.companion.datafile import export_markets
    from goldintel.markets import PER_REALM_SETTING, canonical_market, realm_slug
    from goldintel.services import Services
    assert realm_slug("Living Flame") == "living-flame" and realm_slug("") is None
    m = canonical_market("us", "pvp", "horde", "Living Flame")
    assert m.market_id == "forever.us.pvp.r-living-flame.horde" and m.realm == "living-flame" and m.house_type == "faction"
    repo = SQLiteRepository()
    repo.set_setting(PER_REALM_SETTING, True)
    repo.commit()
    rep = import_export(repo, _realm_fixture().encode())
    rid = "forever.us.pvp.r-living-flame.horde"
    assert {r["market_id"] for r in repo.query("SELECT market_id FROM ingest_batch")} == {rid}
    assert repo.get_market(rid).realm == "living-flame" and repo.get_market(rid).faction == "horde"
    assert {r["home_market_id"] for r in repo.query("SELECT home_market_id FROM character WHERE realm='Living Flame'")} == {rid}
    assert rep.deposits == 1 and {r["market_id"] for r in repo.query("SELECT market_id FROM auction_deposit")} == {rid}
    # the Neutral pair is the same realm's
    svc = Services(repo)
    assert svc.house_pairs(rid) == [(rid, "forever.us.pvp.r-living-flame.neutral")]
    assert svc.house_pairs("forever.us.pvp.horde") == [("forever.us.pvp.horde", "forever.us.pvp.neutral")]
    # the in-game file: the current realm's market wins over the regional one; switched off, regional only
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(canonical_market("us", "pvp", "horde", "Other"))
    ids = ["forever.us.pvp.horde", rid, "forever.us.pvp.r-other.horde", "forever.us.pvp.neutral"]
    assert export_markets(repo, ids) == [rid, "forever.us.pvp.neutral"]
    repo.set_setting(PER_REALM_SETTING, False)
    assert export_markets(repo, ids) == ["forever.us.pvp.horde", "forever.us.pvp.neutral"]
