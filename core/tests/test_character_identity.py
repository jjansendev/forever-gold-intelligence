"""Character identity between the app and the game.
GB-031 (INT-008 remainder): the app stored "Name Surname", which never matches the game's UnitName; the
GUID now goes with every character reference (crafting chars, mail plan), the plain name is the name.
GB-096 (DB-013): holdings grouped by name merged two same-named characters on two realms.
GB-176 (SVC-009, part): the crafting plan's holdings and crafters only from characters at that market.
GB-076 (INT-010): an older save overwrote newer character facts."""
from goldintel.companion.datafile import mail_plan
from goldintel.companion.importer import DISPLAY_SETTING, import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import canonical_market

G1, G2 = "Player-1-000A", "Player-2-000B"


def sv(chars, saved=1795600000):
    body = ", ".join(f'["{g}"] = {{ ["info"] = {{ {info} }} }}' for g, info in chars)
    return f'GoldIntelDB = {{ ["schema"] = 2, ["accountKey"] = "a", ["savedAt"] = {saved}, ["characters"] = {{ {body} }} }}'.encode()


def test_plain_name_is_the_name_and_the_surname_is_kept_for_display(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    # a row an older version stored under "Name Surname"
    old = repo.upsert_character("Jarragar Lodeglimmer", "us", faction="horde", guid=G1)
    repo.commit()
    import_export(repo, sv([(G1, '["name"] = "Jarragar", ["nameSuffix"] = "Lodeglimmer", ["faction"] = "Horde", '
                                 '["region"] = "us", ["level"] = 40, ["t"] = 1795600000')]))
    row = repo.one("SELECT character_id, name, guid FROM character WHERE guid=?", (G1,))
    assert row["character_id"] == old and row["name"] == "Jarragar"
    assert repo.get_setting(DISPLAY_SETTING)[str(old)] == "Jarragar Lodeglimmer"
    assert repo.one("SELECT COUNT(*) n FROM character")["n"] == 1
    repo.close()


def test_mail_plan_names_the_plain_name_and_guid_and_holdings_per_character(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "b.db"))
    a = repo.upsert_character("Grukk", "us", faction="horde", guid=G1, realm="Realm A")
    b = repo.upsert_character("Grukk", "us", faction="horde", guid=G2, realm="Realm B")
    j = repo.upsert_character("Jarragar", "us", faction="horde", guid="Player-3-000C")
    repo.set_setting(DISPLAY_SETTING, {str(j): "Jarragar Lodeglimmer"})
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (a, "bags", 2840, 5, 1))
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (b, "bags", 2840, 50, 1))
    repo.set_setting("craft_plan", {"saved_at": 9, "crafts": [{"name": "Bolts", "crafter": "Grukk (Realm A)"},
                                                              {"name": "Ring", "crafter": "Jarragar Lodeglimmer"}],
                                    "shopping": [{"item_id": 2840, "for": [{"recipe": "Bolts", "qty": 8}]},
                                                 {"item_id": 2841, "for": [{"recipe": "Ring", "qty": 2}]}]})
    repo.commit()
    mp = mail_plan(repo)
    assert {"to": "Grukk", "g": G1, "id": 2840, "q": 3} in mp["items"]        # 8 - Realm A's 5, not - 55
    assert {"to": "Jarragar", "g": "Player-3-000C", "id": 2841, "q": 2} in mp["items"]
    repo.close()


def test_crafting_plan_counts_only_characters_at_that_market(tmp_path):
    from goldintel.services import Services
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    for f in ("horde", "alliance"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    h = repo.upsert_character("Orc", "us", faction="horde")
    al = repo.upsert_character("Human", "us", faction="alliance")
    repo.commit()
    svc = Services(repo)
    assert svc.characters_at("forever.us.pvp.horde") == {h}
    assert svc.characters_at("forever.us.pvp.alliance") == {al}
    repo.close()


def test_older_save_does_not_overwrite_newer_character_facts(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    info = '["name"] = "Jarragar", ["faction"] = "Horde", ["region"] = "us", ["level"] = %d, ["class"] = "%s"'
    import_export(repo, sv([(G1, info % (60, "WARRIOR"))], saved=1795600000))
    rep = import_export(repo, sv([(G1, info % (52, "ROGUE"))], saved=1795500000))     # a restored older WTF
    row = repo.one("SELECT level, class FROM character WHERE guid=?", (G1,))
    assert row["level"] == 60 and row["class"] == "WARRIOR"
    assert rep.older_ignored.get("character facts") == 1
    import_export(repo, sv([(G1, info % (61, "WARRIOR"))], saved=1795700000))
    assert repo.one("SELECT level FROM character WHERE guid=?", (G1,))["level"] == 61
    repo.close()


def test_auctions_place_is_dated_by_the_older_house(tmp_path):
    """GB-078 (INT-015): the auctions place was stamped now while including the other house's old snapshot."""
    repo = SQLiteRepository(str(tmp_path / "e.db"))
    info = '["name"] = "Jarragar", ["faction"] = "Horde", ["region"] = "us"'
    extra = ('["owned"] = { ["n"] = { ["t"] = 1795000000, ["list"] = {}, ["items"] = { [2589] = 5 } }, '
             '["f"] = { ["t"] = 1795600000, ["list"] = {}, ["items"] = { [2592] = 2 } } }, '
             '["inventory"] = { ["auctions"] = { ["t"] = 1795600000, ["items"] = { [2589] = 5, [2592] = 2 } } }')
    data = (f'GoldIntelDB = {{ ["schema"] = 2, ["accountKey"] = "a", ["savedAt"] = 1795600100, ["characters"] = {{ '
            f'["{G1}"] = {{ ["info"] = {{ {info} }}, {extra} }} }} }}').encode()
    import_export(repo, data)
    t = repo.one("SELECT MAX(observed_at) t FROM inventory_snapshot WHERE location='auctions'")["t"]
    assert t == 1795000000 * 1000
    repo.close()


def test_a_reset_of_the_addons_saved_data_is_detected(tmp_path):
    """GB-145 (INT-018): two account keys for one WTF account; the app said nothing."""
    from goldintel.companion.importer import ACCOUNT_RESET_SETTING
    repo = SQLiteRepository(str(tmp_path / "f.db"))
    info = '["name"] = "Jarragar", ["faction"] = "Horde", ["region"] = "us"'
    one = sv([(G1, info)]).replace(b'"a"', b'"6b072ea0-0"')
    two = sv([(G1, info)], saved=1795700000).replace(b'"a"', b'"6b0735b2-0"')
    assert not any("reset" in w for w in import_export(repo, one).warnings)
    rep = import_export(repo, two)
    assert any("was reset" in w for w in rep.warnings)
    assert repo.get_setting(ACCOUNT_RESET_SETTING)["old"] == ["6b072ea0-0"]
    assert not any("reset" in w for w in import_export(repo, two).warnings)       # said once
    repo.close()


def _two_houses(tmp_path):
    """A Horde character on realm A (Enchanting, 5 Copper Bar, knows Bolts) and an Alliance one on realm B
    (Enchanting, 50 Copper Bar, knows Rough Scope)."""
    repo = SQLiteRepository(str(tmp_path / "e.db"))
    ha = canonical_market("us", "pvp", "horde", "Realm A")
    ab = canonical_market("us", "pvp", "alliance", "Realm B")
    for m in (ha, ab):
        repo.upsert_market(m)
    h = repo.upsert_character("Orc", "us", faction="horde", realm="Realm A", guid=G1)
    al = repo.upsert_character("Human", "us", faction="alliance", realm="Realm B", guid=G2)
    ench = repo.profession_id("Enchanting")
    eng = repo.profession_id("Engineering")
    repo.set_profession(al, ench, 150, 225, 1)                    # the only enchanter: on realm B
    repo.conn.execute("INSERT INTO item (item_id, name, quality, vendor_sell, source, updated_at) VALUES (2840, 'Copper Bar', 1, 10, 't', 1)")
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (h, "bags", 2840, 5, 1))
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (al, "bags", 2840, 50, 1))
    repo.upsert_recipe(recipe_id=1, name="Bolts", profession_id=eng, reagents=[(2840, 1)], outputs=[(4359, 1, 1)],
                       source="addon", verification="confirmed")
    repo.upsert_recipe(recipe_id=2, name="Scope", profession_id=eng, reagents=[(2840, 2)], outputs=[(4361, 1, 1)],
                       source="addon", verification="confirmed")
    repo.set_known_recipes(h, [1], 1)
    repo.set_known_recipes(al, [2], 1)
    repo.commit()
    return repo, ha.market_id, ab.market_id


def test_holdings_recipes_and_enchanter_are_scoped_to_the_market(tmp_path):
    """GB-176 (SVC-009) remainder: item page, My items, shopping list / shuffles recipe owners and 'has an
    enchanter' count only characters who can trade at the selected market (realm and faction)."""
    from goldintel.services import Services
    repo, ha, ab = _two_houses(tmp_path)
    svc = Services(repo)
    assert svc.has_enchanter(ab) and not svc.has_enchanter(ha)
    assert svc.has_enchanter()                                     # no market: the account (the addon's file)
    assert svc.item_detail(ha, "2840")["held_units"] == 5
    assert svc.item_detail(ab, "2840")["held_units"] == 50
    mi = svc.my_items(ha)
    assert [(e["item_id"], e["total"]) for e in mi["items"]] == [(2840, 5)] and mi["enchanter"] is False
    assert svc.my_items(None)["items"][0]["total"] == 55           # no market: everything
    sh = svc.shopping_list(ha, [(1, 1), (2, 1)])
    assert {c["recipe_id"]: c["known_by"] for c in sh["crafts"]} == {1: "Orc", 2: None}   # Scope: realm B only
    sh = svc.shopping_list(ab, [(1, 1), (2, 1)])
    assert {c["recipe_id"]: c["known_by"] for c in sh["crafts"]} == {1: None, 2: "Human"}
    repo.close()


def test_shuffles_use_only_recipes_of_characters_at_the_market(tmp_path, monkeypatch):
    from goldintel.crafting import shuffle as sh_mod
    from goldintel.services import Services
    repo, ha, ab = _two_houses(tmp_path)
    seen = {}
    real = sh_mod.ShuffleEngine.__init__

    def spy(self, *a, **kw):
        seen["recipes"] = sorted(r.recipe_id for r in kw["recipes"])
        seen["de"] = kw.get("can_disenchant")
        real(self, *a, **kw)
    monkeypatch.setattr(sh_mod.ShuffleEngine, "__init__", spy)
    svc = Services(repo)
    svc.shuffles(ha)
    assert seen["recipes"] == [1]
    svc.shuffles(ab)
    assert seen["recipes"] == [2]
    repo.close()
