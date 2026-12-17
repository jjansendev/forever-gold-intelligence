"""SPEC-1 (core C1-C3): unknown vs empty bags/bank, the inventory.read proof, and net worth completeness.
All ids and prices are SYNTHETIC."""
from test_import_atomicity import FIX, SAVED, with_save

from goldintel.api.server import App
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository

BAGS_40 = '["t"] = 1795003600,\n\t\t\t\t\t["items"] = {\n\t\t\t\t\t\t[9000001] = 40,\n\t\t\t\t\t},'
NOW = 1_795_100_000_000


def _cid(repo):
    return repo.one("SELECT character_id FROM character WHERE name='Testchar'")["character_id"]


def _with_bags(extra: str, t: int, items: str):
    out = FIX.replace(BAGS_40, f'["t"] = {t},\n{extra}\t\t\t\t\t["items"] = {{\n{items}\t\t\t\t\t}},', 1)
    assert out != FIX
    return out


def test_legacy_empty_bags_without_slots_delete_and_stamp_nothing():
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    cid = _cid(repo)
    seen = dict(repo.get_setting("inventory.seen"))
    read = dict(repo.get_setting("inventory.read"))
    assert read == {f"{cid}:bags": 1795003600 * 1000}
    import_export(repo, with_save(_with_bags("", 1795003700, ""), SAVED + 200).encode())
    assert {r["location"]: r["quantity"] for r in repo.latest_inventory(cid)} == {"bags": 40}
    assert repo.get_setting("inventory.seen") == seen and repo.get_setting("inventory.read") == read


def test_empty_bags_with_slots_clear_and_count_as_read():
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    cid = _cid(repo)
    import_export(repo, with_save(_with_bags("\t\t\t\t\t[\"slots\"] = 16,\n", 1795003700, ""), SAVED + 200).encode())
    assert repo.latest_inventory(cid) == []
    assert repo.get_setting("inventory.read")[f"{cid}:bags"] == 1795003700 * 1000


def test_unknown_empty_bags_on_a_fresh_character_stamp_nothing():
    repo = SQLiteRepository()
    import_export(repo, with_save(_with_bags("", 1795003700, "")).encode())
    assert repo.get_setting("inventory.seen") in (None, {}) or not any(
        k.endswith(":bags") for k in repo.get_setting("inventory.seen"))
    assert not (repo.get_setting("inventory.read") or {})


def test_non_empty_legacy_snapshot_without_slots_imports_and_counts_as_read():
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    cid = _cid(repo)
    assert repo.get_setting("inventory.read")[f"{cid}:bags"] == 1795003600 * 1000


def _worth_app(tmp_path, read=None, rows=(), seen=False):
    path = str(tmp_path / "w.db")
    repo = SQLiteRepository(path)
    a = repo.upsert_character("Alt", "us", faction="horde", level=40)
    repo.conn.execute("INSERT INTO gold_snapshot VALUES (?,?,?,?)", (a, NOW - 1000, 50_000, "addon"))
    for loc, item, q, t in rows:
        repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (a, loc, item, q, t))
    if read is not None:
        repo.set_setting("inventory.read", {k.format(a): v for k, v in read.items()} if isinstance(read, dict) else read)
    if seen:
        repo.set_setting("inventory.seen", {f"{a}:bags": NOW, f"{a}:bank": NOW})
    repo.commit()
    return a, App(path, clock=lambda: NOW)


def _worth(app):
    r = app.dispatch("GET", "/api/characters/worth", {}, b"")
    return r["characters"][0]["worth"], r["account"]


def test_poisoned_seen_alone_is_never_read(tmp_path):
    a, app = _worth_app(tmp_path, seen=True)
    w, acct = _worth(app)
    assert w["locations"] == {"bags": {"read_at": None}, "bank": {"read_at": None}}
    assert acct["bags_unread"] == 1 and acct["bank_unread"] == 1
    assert acct["net_worth_complete"] is False
    assert "bags never read on 1" in acct["net_worth_basis"] and "bank never read on 1" in acct["net_worth_basis"]


def test_unread_bank_alone_makes_net_worth_incomplete_with_a_reason(tmp_path):
    a, app = _worth_app(tmp_path, read={"{}:bags": NOW - 5000}, rows=())
    w, acct = _worth(app)
    assert w["locations"]["bags"]["read_at"] == NOW - 5000 and w["locations"]["bank"]["read_at"] is None
    assert (acct["bags_unread"], acct["bank_unread"]) == (0, 1)
    assert acct["net_worth_complete"] is False and "bank never read" in acct["net_worth_basis"]
    assert w["net_worth"] == 50_000                    # what is known, never an invented number
    assert w["net_worth_complete"] is False and w["net_worth_basis"] == "not counted: bank never read"


def test_fully_read_character_stays_complete_and_read_at_is_the_later(tmp_path):
    a, app = _worth_app(tmp_path, read={"{}:bags": NOW - 9000, "{}:bank": NOW - 8000},
                        rows=[("bags", 9_000_001, 3, NOW - 4000), ("bank", 9_000_001, 1, NOW - 20_000)])
    w, acct = _worth(app)
    assert w["locations"] == {"bags": {"read_at": NOW - 4000}, "bank": {"read_at": NOW - 8000}}
    assert (acct["bags_unread"], acct["bank_unread"]) == (0, 0)
    assert acct["net_worth_complete"] is False         # the item has no price: still unpriced
    assert "unpriced" in acct["net_worth_basis"] and "never read" not in acct["net_worth_basis"]


def test_complete_when_everything_read_and_priced(tmp_path):
    a, app = _worth_app(tmp_path, read={"{}:bags": NOW - 9000, "{}:bank": NOW - 8000})
    w, acct = _worth(app)
    assert w["net_worth_complete"] is True and "not counted" not in w["net_worth_basis"]
    assert acct["net_worth_complete"] is True and acct["net_worth_basis"].startswith("gold, bags and bank read")


def test_a_malformed_inventory_read_setting_is_never_read(tmp_path):
    a, app = _worth_app(tmp_path, read=["x"])
    _, acct = _worth(app)
    assert acct["bags_unread"] == 1 and acct["net_worth_complete"] is False


def test_malformed_items_with_slots_are_unknown_not_empty():
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX).encode())
    cid = _cid(repo)
    bad = _with_bags("\t\t\t\t\t[\"slots\"] = 16,\n", 1795003700, '\t\t\t\t\t\t["junk"] = "x",\n')
    import_export(repo, with_save(bad, SAVED + 200).encode())
    assert {r["location"]: r["quantity"] for r in repo.latest_inventory(cid)} == {"bags": 40}


def test_empty_auctions_without_slots_still_clear_and_are_not_a_bag_read():
    """GI-010 for "auctions": the addon writes no `slots` there, so C1's unknown rule must not reach it."""
    repo = SQLiteRepository()
    auctions = FIX.replace(BAGS_40, BAGS_40 + '\n\t\t\t\t},\n\t\t\t\t["auctions"] = {\n' + BAGS_40, 1)
    import_export(repo, with_save(auctions).encode())
    cid = _cid(repo)
    assert {r["location"] for r in repo.latest_inventory(cid)} == {"bags", "auctions"}
    assert set(repo.get_setting("inventory.read")) == {f"{cid}:bags"}
    empty = '["t"] = 1795003700,\n\t\t\t\t\t["items"] = {\n\t\t\t\t\t},'
    emptied = FIX.replace(BAGS_40, BAGS_40 + '\n\t\t\t\t},\n\t\t\t\t["auctions"] = {\n' + empty, 1)
    import_export(repo, with_save(emptied, SAVED + 200).encode())
    assert {r["location"] for r in repo.latest_inventory(cid)} == {"bags"}


HOUR = 3_600_000
LINEN = 9_000_777


def _auction_worth(tmp_path, *, own, bags=0, held=20, gold=True):
    """One character, 10,000c gold, `held` units recorded in auctions (a vendor price of 100c each)."""
    a, app = _worth_app(tmp_path, read={"{}:bags": NOW - 1000, "{}:bank": NOW - 1000})
    repo = SQLiteRepository(str(tmp_path / "w.db"))
    repo.conn.execute("UPDATE gold_snapshot SET copper=10000" if gold else "DELETE FROM gold_snapshot")
    repo.upsert_item(LINEN, name="Linen", quality=1, item_level=1, vendor_sell=100, class_id=7, subclass_id=0,
                     source="test", updated_at=NOW)
    seen = NOW - 10 * HOUR
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (a, "auctions", LINEN, held, seen if own else NOW - 49 * HOUR))
    if bags:
        repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (a, "bags", LINEN, bags, NOW - 1000))
    for i, (qty, left_h) in enumerate(own):
        repo.conn.execute("INSERT INTO own_auction (character_id, house, auction_id, item_id, quantity, buyout, status,"
                          " time_left_s, seen_at) VALUES (?,?,?,?,?,?,?,?,?)",
                          (a, "f", i + 1, LINEN, qty, 100 * qty, 0, left_h * 3600, seen))
    repo.commit()
    w, acct = _worth(app)
    return w, acct


def test_expired_auction_back_in_the_bags_counts_once(tmp_path):
    w, acct = _auction_worth(tmp_path, own=[(20, 2)], bags=20)
    assert acct["net_worth"] == w["net_worth"] == 12_000
    assert acct["net_worth_complete"] is False and acct["ended_auction_items"] == 20
    assert "20 auctioned item(s) ended since last seen" in acct["net_worth_basis"]
    assert acct["unpriced_types"] == 0                 # ended is not "unpriced"


def test_running_auction_counts_and_a_partly_ended_item_counts_the_rest(tmp_path):
    w, acct = _auction_worth(tmp_path, own=[(15, 40), (5, 2)])
    assert w["net_worth"] == 10_000 + 1_500 and acct["ended_auction_items"] == 5


def test_auction_record_without_auction_rows_ends_after_48_hours(tmp_path):
    w, acct = _auction_worth(tmp_path, own=[])
    assert w["net_worth"] == 10_000 and acct["ended_auction_items"] == 20


def test_running_auctions_leave_the_total_complete_and_the_oldest_record_is_named(tmp_path):
    w, acct = _auction_worth(tmp_path, own=[(20, 40)])
    assert acct["net_worth"] == 12_000 and acct["net_worth_complete"] is True
    assert acct["oldest_read"]["location"] in ("bags", "bank") and acct["oldest_read"]["read_at"] == NOW - 1000


def _two_house_save(t_faction: int, faction: dict, neutral: dict, t_neutral: int, saved: int, bags: int = 0, sold=()):
    """A save whose `auctions` record is built as AHButton.lua builds it: both houses together."""
    def items(d):
        return "{ " + ", ".join(f"[{i}] = {q}" for i, q in d.items()) + " }"

    def house(t, d, sold=()):
        lines = [f'"{i},{q},{100 * q},0,{40 * 3600},{900 + i % 100},100"' for i, q in d.items()]
        lines += [f'"{i},{q},{100 * q},1,0,{900 + i % 100},100"' for i, q in sold]
        return f'{{ ["t"] = {t}, ["list"] = {{ {", ".join(lines)} }}, ["items"] = {items(d)} }}'
    both = dict(neutral)
    for i, q in faction.items():
        both[i] = both.get(i, 0) + q
    held = items({LINEN: bags}) if bags else "{}"
    out = FIX.replace(BAGS_40, f'["t"] = {t_faction},\n["slots"] = 16,\n["items"] = {held},\n}},\n["auctions"] = {{\n'
                      f'["t"] = {t_faction}, ["items"] = {items(both)},', 1)
    i = out.index('["inventory"]')
    out = (out[:i] + f'["owned"] = {{ ["n"] = {house(t_neutral, neutral)}, ["f"] = {house(t_faction, faction, sold)} }},\n'
           + out[i:])
    return with_save(out, saved)


def _auction_rows(repo):
    return {r["item_id"]: r["quantity"] for r in repo.latest_inventory(_cid(repo)) if r["location"] == "auctions"}


def test_item_gone_from_one_house_is_not_kept_by_the_other_houses_older_listing():
    """The combined record keeps the older house's time (GB-078), so a re-read of one house has the same stamp."""
    ore, t0 = 9_000_778, 1795003000
    for bags, sold in ((0, ()), (0, ((LINEN, 20),)), (20, ())):     # sold out, shown as sold, cancelled
        repo = SQLiteRepository()
        import_export(repo, _two_house_save(t0 + 100, {LINEN: 20}, {ore: 10}, t0, SAVED).encode())
        assert _auction_rows(repo) == {LINEN: 20, ore: 10}
        import_export(repo, _two_house_save(t0 + 800, {}, {ore: 10}, t0, SAVED + 200, bags, sold).encode())
        assert _auction_rows(repo) == {ore: 10}
        held = [r["quantity"] for r in repo.latest_inventory(_cid(repo)) if r["item_id"] == LINEN]
        assert held == ([20] if bags else [])


def test_unknown_gold_with_only_ended_auctions_is_unknown_not_zero(tmp_path):
    w, _ = _auction_worth(tmp_path, own=[(20, 2)], gold=False)
    assert w["net_worth"] is None and "gold not yet read" in w["net_worth_basis"]
