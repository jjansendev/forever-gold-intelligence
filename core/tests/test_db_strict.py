"""S4: tables created from now on are STRICT (SQLite enforces column types); SQLite before 3.37 gets them plain."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from goldintel.db import health
from goldintel.db import repository as R
from goldintel.db.repository import SQLiteRepository

SCHEMA = Path(R.__file__).with_name("schema.sql")
CODE = Path(R.__file__).parents[1]

# Every table that existed before STRICT became the rule (2026-12), as it was: rebuilding them STRICT would rewrite
# their rows (and a value of a stray type would stop the migration). Never add a name here: new tables are STRICT.
GRANDFATHERED = frozenset({
    "schema_migrations", "market", "market_alias", "item", "ingest_batch", "ingest_rejection", "auction_observation",
    "price_daily", "data_quality_issue", "profession", "recipe", "recipe_reagent", "recipe_output", "vendor",
    "vendor_price", "farm_location", "loot_table_entry", "character", "character_profession", "character_recipe",
    "farming_session", "farming_session_item", "gold_transaction", "watchlist", "inventory_snapshot",
    "addon_diagnostic", "price_alert", "portfolio_position", "user_setting", "advisor_message", "world_position",
    "gold_snapshot", "recipe_difficulty_obs", "external_daily", "community_sales", "community_scan",
    "opportunity_snapshot", "trade_prediction", "external_fetch", "map_bounds", "map_name", "guide_source", "guide",
    "disenchant_band", "disenchant_material", "deal_alert", "auction_mail", "content_event", "craft_log",
    "quest_item", "npc_coin", "addon_drop_total", "npc_level", "recipe_catalog", "catalog_item", "trainer_service",
    "demand2_daily", "tracker_removal", "own_auction", "own_auction_track", "demand_calibration", "demand_share",
    "supply_flow_daily", "supply_flow_batch", "own_auction_hist_match", "price_hourly", "price_hourly_batch",
    "character_gear", "item_link_stats", "character_talents", "signal_tag", "auction_deposit", "rekey_pending",
    "de_event", "de_mat",
})
def _tables(sql: str) -> dict[str, bool]:
    """{table: STRICT?} for every CREATE TABLE in schema.sql (the options after its closing parenthesis)."""
    out = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \(", sql):
        close = sql.index("\n)", m.end())
        options = sql[close + 2:sql.index(";", close)]
        out[m.group(1)] = "STRICT" in options.upper()
    return out


def test_new_tables_in_schema_sql_are_strict():
    found = _tables(SCHEMA.read_text(encoding="utf-8"))
    assert found["db_slow_query"] is True and len(found) >= len(GRANDFATHERED) - 2   # 2 are made in code
    plain = sorted(t for t, strict in found.items() if t not in GRANDFATHERED and not strict)
    assert not plain, f"new tables must end with ') STRICT;' (docs/DATABASE.md): {plain}"


def test_tables_created_in_code_are_strict_too():
    """A table some module creates itself (as flipping/scorecard.py and market/deposits.py do) follows the rule."""
    bad = []
    for f in CODE.rglob("*.py"):
        for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\)\s*(STRICT)?\s*[;\"']", f.read_text(encoding="utf-8"), re.S):
            name = m.group(1)
            if name in GRANDFATHERED or "{" in name or not m.group(2):
                continue
            if not m.group(3):
                bad.append(f"{f.relative_to(CODE)}: {name}")
    assert not bad, bad


@pytest.mark.skipif(not health.supports_strict(), reason="SQLite before 3.37")
def test_a_fresh_database_has_them_strict_and_strict_enforces_types():
    repo = SQLiteRepository(":memory:")
    tables = {r[0]: r[1] for r in repo.conn.execute(
        "SELECT name, strict FROM pragma_table_list WHERE schema='main' AND type='table' AND name NOT LIKE 'sqlite_%'")}
    new = {t for t in tables if t not in GRANDFATHERED}
    assert new and all(tables[t] == 1 for t in new), {t: tables[t] for t in new}
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("INSERT INTO db_slow_query VALUES ('x', 'many', 1.0, 1.0, 1, '{}')")


def test_older_sqlite_gets_plain_tables(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "supports_strict", lambda: False)
    sql = R.schema_text()
    assert "STRICT" not in re.sub(r"--.*", "", sql)
    assert R._schema_ddl(sql, "db_slow_query").rstrip().endswith("\n);")
    R._MIGRATED.clear()
    repo = SQLiteRepository(str(tmp_path / "old.db"))          # the whole schema and every step run without it
    assert repo.one("SELECT strict FROM pragma_table_list WHERE name='db_slow_query'")["strict"] == 0
    repo.close()


def test_schema_ddl_reads_strict_tables():
    ddl = R._schema_ddl(SCHEMA.read_text(encoding="utf-8"), "db_slow_query")
    assert ddl.startswith("CREATE TABLE IF NOT EXISTS db_slow_query (") and ddl.endswith(") STRICT;")
