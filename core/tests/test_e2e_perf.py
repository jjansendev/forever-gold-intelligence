"""M14: end-to-end pipeline and performance budgets.

E2E: addon SavedVariables -> companion import -> DB -> rollups -> engines -> HTTP API, all with
the same SYNTHETIC fixture, checking values survive every hop unchanged."""
import json
import random
import time
from pathlib import Path

import pytest

from goldintel.api.server import App
from goldintel.cli import main as cli
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market

FIX = Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua"


def test_addon_to_api_pipeline(tmp_path, capsys):
    db = str(tmp_path / "e2e.db")
    assert cli(["--db", db, "import-sv", str(FIX)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scans_imported"] == 1 and report["recipes"] == 1
    app = App(db)
    s = app.dispatch("GET", "/api/status", {}, b"")
    assert s["counts"]["recipes"] == 1 and s["default_market"] == "forever.us.pvp.horde"
    # the scan rows survive: Test Ore listed at 2000c/20 and 1100c/10 -> units 100c and 110c
    detail = app.dispatch("GET", "/api/items/9000001", {}, b"")
    assert sorted(l["unit"] for l in detail["listings"]) == [100, 110]
    # the recipe from GetRecipeSchematic is priced from those observations (stale relative to now
    # -> must be reported incomplete, not silently priced)
    craft = app.dispatch("GET", "/api/crafting", {}, b"")
    assert craft["recipes_considered"] == 1
    assert craft["incomplete"] and craft["incomplete"][0]["profit"] is None
    bp = craft["by_profession"][0]
    assert bp["recipes"] == 1 and bp["missing_prices"] == 1 and craft["missing_items"]
    # ledger: transfer between alts excluded, loot and repair kept
    led = app.dispatch("GET", "/api/ledger", {"days": "100000"}, b"")
    assert led["lifetime"]["income"] == 2500 and led["lifetime"]["expense"] == 500
    # characters + diagnostics visible
    assert {c["name"] for c in app.dispatch("GET", "/api/characters", {}, b"")} == {"Testchar", "Bankalt"}
    assert any(d["check_name"] == "skillLines" and not d["ok"] for d in s["diagnostics"])


@pytest.mark.perf
def test_large_house_import_budget(tmp_path):
    rnd = random.Random(3)
    auctions = [{"id": i, "item": {"id": 9_000_000 + rnd.randint(1, 1500)}, "quantity": rnd.randint(1, 20),
                 "unit_price": rnd.randint(100, 100_000), "time_left": "LONG"} for i in range(70_000)]
    raw = json.dumps({"auctions": auctions}).encode()
    repo = SQLiteRepository(str(tmp_path / "perf.db"))
    repo.upsert_market(canonical_market("us", "pvp", "alliance"))
    t = time.perf_counter()
    r = IngestService(repo, clock=lambda: 2_000_000_000_000).import_bytes(
        "blizzard_api", raw, market_id="forever.us.pvp.alliance", observed_at=1_795_000_000_000)
    elapsed = time.perf_counter() - t
    assert r.accepted == 70_000
    assert elapsed < 10, f"70k-auction import took {elapsed:.1f}s (budget 10s)"


def test_watch_once_imports_and_rolls_up(tmp_path):
    import re
    from goldintel.companion.importer import watch
    from goldintel.db.repository import now_ms
    # shift fixture timestamps to "now" so the 3-day rollup window covers the scan
    shift = now_ms() // 1000 - 1795003600
    text = re.sub(r'(\["(?:t|startT|endT)"\] = )(\d+)', lambda m: f"{m.group(1)}{int(m.group(2)) + shift}", FIX.read_text())
    sv = tmp_path / "GoldIntel.lua"
    sv.write_text(text)
    db = str(tmp_path / "w.db")
    watch(db, str(sv), interval_s=0, once=True)
    repo = SQLiteRepository(db)
    assert repo.one("SELECT COUNT(*) n FROM price_daily")["n"] > 0
    assert repo.one("SELECT COUNT(*) n FROM character")["n"] == 2


def test_watch_missing_file_waits_quietly(tmp_path, caplog):
    from goldintel.companion.importer import watch
    watch(str(tmp_path / "x.db"), str(tmp_path / "nope.lua"), interval_s=0, once=True)
    assert "waiting for" in caplog.text
