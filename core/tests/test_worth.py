"""Characters: named inventory, stack values and net worth. All ids and prices are SYNTHETIC."""
import json

from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market

NOW = 1_795_000_000_000
H = 3_600_000
MKT = "forever.us.pvp.horde"
SILK, CAT_ONLY, NOTHING = 9_500_001, 9_500_002, 9_500_003


def test_characters_worth_names_values_and_unpriced(tmp_path):
    path = str(tmp_path / "w.db")
    repo = SQLiteRepository(path)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_item(SILK, name="Silk", quality=1, item_level=20, vendor_sell=5, class_id=7, subclass_id=0,
                     source="test", updated_at=NOW)
    repo.conn.execute("INSERT INTO catalog_item (item_id, name, sell, quality) VALUES (?,?,?,?)",
                      (CAT_ONLY, "Catalog Thing", 40, 2))
    repo.conn.execute("INSERT INTO catalog_item (item_id, name, sell, quality) VALUES (?,?,?,?)",
                      (NOTHING, "No Price", None, 1))
    obs = [{"item_id": SILK, "quantity": 20, "unit_buyout": 120, "auction_ref": "s"}]
    IngestService(repo, clock=lambda: NOW).import_bytes(
        "addon", json.dumps({"observed_at": NOW - H, "complete": True, "observations": obs}).encode(),
        parser="json", market_id=MKT, scope="all")
    a = repo.upsert_character("Alt", "us", faction="horde", level=40)
    b = repo.upsert_character("Bank", "us", faction="horde", level=1)
    repo.upsert_character("New", "us", faction="horde", level=1)              # nothing seen yet
    repo.replace_inventory(a, "bags", {SILK: 10, CAT_ONLY: 2, NOTHING: 3}, NOW - H)
    repo.replace_inventory(b, "bank", {SILK: 5}, NOW - H)
    repo.conn.execute("INSERT INTO gold_snapshot VALUES (?,?,?,?)", (a, NOW - H, 50_000, "addon"))
    repo.commit()
    app = App(path, clock=lambda: NOW)
    r = app.dispatch("GET", "/api/characters/worth", {"market": MKT}, b"")
    ch = {c["name"]: c for c in r["characters"]}
    rows = {x["item_id"]: x for x in ch["Alt"]["inventory"]}
    assert rows[SILK]["name"] == "Silk" and rows[SILK]["basis"] == "ah_now" and rows[SILK]["value"] == 1200
    assert rows[CAT_ONLY]["name"] == "Catalog Thing" and rows[CAT_ONLY]["basis"] == "vendor" and rows[CAT_ONLY]["value"] == 80
    assert rows[NOTHING]["value"] is None and rows[NOTHING]["basis"] is None          # unpriced, not 0
    w = ch["Alt"]["worth"]
    assert w["stock_value"] == 1280 and w["unpriced_rows"] == 1 and w["net_worth"] == 51_280
    assert ch["Bank"]["worth"]["gold_known"] is False and ch["Bank"]["worth"]["net_worth"] == 600
    assert ch["New"]["worth"]["net_worth"] is None                            # unknown, not 0
    acct = r["account"]
    assert acct["stock_value"] == 1880 and acct["gold"] == 50_000 and acct["net_worth"] == 51_880
    assert acct["unpriced_types"] == 1 and acct["by_basis"] == {"ah_now": 1800, "vendor": 80}


def test_item_name_search_falls_back_to_the_catalog():
    """Posting rules / item finder: items only Forever's catalog names can still be picked by name."""
    from goldintel.services import Services
    repo = SQLiteRepository()
    repo.upsert_item(SILK, name="Silk Cloth", quality=1, item_level=20, vendor_sell=5, class_id=7, subclass_id=0,
                     source="test", updated_at=NOW)
    repo.conn.execute("INSERT INTO catalog_item (item_id, name, sell, quality) VALUES (?,?,?,?)", (CAT_ONLY, "Silky Rune", 4, 2))
    repo.conn.execute("INSERT INTO catalog_item (item_id, name, sell, quality) VALUES (?,?,?,?)", (SILK, "Silk Cloth", 5, 1))
    got = Services(repo, clock=lambda: NOW).item_names("silk")
    assert [g["item_id"] for g in got] == [SILK, CAT_ONLY] and got[1]["name"] == "Silky Rune"
