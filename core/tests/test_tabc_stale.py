"""Tab audit batch C (stale data shown as current, look-back windows, the cart's price basis, in-game event
countdown). All ids, names and prices are SYNTHETIC.

  TAB-APPA-001  /api/status sources carry full_at: the newest complete (whole-house) batch per market
  TAB-APPA-004  Auction House "Buy 20 (avg)" is not worked out from a days-old scan
  TAB-APPB-010  My Auctions: ended and sold rows carry no live cheapest / units ahead / days to sell / est. pay
  TAB-APPC-005  Flip and Craft Tracker: lots matched over all history; the look-back only filters what is listed
  TAB-APPC-014  a cart line priced from the last price seen says so (basis last_seen), not "no price"
  TAB-PAR-008   the in-game event line carries the event's epoch day and sell window"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services

sys.path.insert(0, str(Path(__file__).parent))

D = 86_400_000
H = 3_600_000
T0 = 1_795_000_000_000
HO, AL, N = "forever.us.pvp.horde", "forever.us.pvp.alliance", "forever.us.pvp.neutral"


def _import(ing, market, ts, item, price, complete=True, scope="all", tag=""):
    obs = [{"item_id": item, "quantity": 5, "unit_buyout": price + i, "auction_ref": f"{tag}{ts}-{i}"} for i in range(4)]
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": complete, "observations": obs}).encode(),
                     parser="json", market_id=market, scope=scope, complete=complete)


# ── TAB-APPA-001 ───────────────────────────────────────────────────────────
def test_status_sources_carry_each_markets_latest_full_scan():
    repo = SQLiteRepository()
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    now = T0 + 10 * D
    ing = IngestService(repo, clock=lambda: now)
    _import(ing, HO, now - 12 * 60_000, 2589, 100)                       # Horde: 12 min ago
    _import(ing, N, now - 3 * D, 2589, 120)                              # Neutral: 3 days ago (complete)
    _import(ing, N, now - 60_000, 2589, 130, complete=False, scope="item-list", tag="p")   # + a partial 1 min ago
    repo.commit()
    st = Services(repo, lambda: now).status(full=False)
    by = {}
    for s in st["sources"]:
        by.setdefault(s["market_id"], []).append(s)
    assert max(s["full_at"] or 0 for s in by[HO]) == now - 12 * 60_000
    assert max(s["full_at"] or 0 for s in by[N]) == now - 3 * D, "the partial batch is not the house's latest full scan"
    assert max(s["at"] for s in by[N]) == now - 60_000


# ── TAB-APPA-004 ───────────────────────────────────────────────────────────
def test_buy20_is_not_worked_out_from_a_stale_scan():
    from test_trust_scenarios import MAT, M, build
    svc, _ = build("stale")                                              # newest scan 14 h old: not live
    row = next(r for r in svc.search_items(M, "") if r["item_key"] == str(MAT))
    assert row["live"] is False and row["buy20_avg"] is None
    svc2, _ = build("baseline")                                          # a scan 30 min old: live
    row2 = next(r for r in svc2.search_items(M, "") if r["item_key"] == str(MAT))
    assert row2["live"] is True and row2["buy20_avg"] is not None



# ── TAB-APPB-010 ───────────────────────────────────────────────────────────
def test_ended_and_sold_auctions_carry_no_live_estimates(tmp_path):
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    now = 1_795_000_000 * 1000 + 3 * D                                  # the 2 h auction ended long ago
    ing = IngestService(repo, clock=lambda: now)
    _import(ing, HO, now - 10 * 60_000, 2589, 3000)                      # a current scan: competitors at 3000+
    sv = ('GoldIntelDB = {schema = 1, items = {[2589] = {name = "Linen Cloth", stack = 20}}, '
          'characters = {["Me-Forever"] = {info = {name = "Me", faction = "Horde", region = "us"}, '
          'owned = {f = {t = 1795000000, list = {"2589,20,4000,0,7200,111", "2589,5,500,1,0,112"}}}}}}')
    import_export(repo, sv.encode())
    repo.commit()
    d = Services(repo, lambda: now).my_auctions()
    by = {a["status"]: a for a in d["auctions"]}
    assert set(by) == {"ended", "sold"}
    for st in ("ended", "sold"):
        a = by[st]
        assert a["cheapest"] is None and a["units_ahead"] is None and a["days_to_sell"] is None, (st, a)
    assert by["ended"]["net"] is None and by["ended"]["expected_profit"] is None
    assert by["sold"]["net"] is not None                                 # what the sale paid: actual


# ── TAB-APPC-005 ───────────────────────────────────────────────────────────
def _flip_world(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "f.db"))
    for f in ("neutral", "horde"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    cid = repo.upsert_character("Me", "us", faction="horde")
    now = T0 + 100 * D
    rows = [(cid, "purchase", now - 70 * D, HO, 2589, "Linen", 20, 20000, None, None, None, None, "a"),
            (cid, "purchase", now - 40 * D, HO, 2589, "Linen", 10, 12000, None, None, None, None, "b"),
            (cid, "sale", now - 30 * D, N, 2589, "Linen", 15, 25500, 1275, None, None, None, "c")]
    repo.conn.executemany(
        "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, "
        "deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    repo.conn.execute("INSERT INTO tracker_removal (tracker, item_id, quantity, reason, note, value, created_at) "
                      "VALUES ('flip', 2589, 3, 'used', NULL, 0, ?)", (now - 20 * D,))
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 2589, 12, now - 10 * D))
    repo.commit()
    return repo, now


def test_flip_tracker_lots_do_not_depend_on_the_look_back(tmp_path):
    from goldintel.flipping.tracker import track
    repo, now = _flip_world(tmp_path)
    svc = Services(repo, lambda: now)
    t90, t60, t14 = track(svc, 90), track(svc, 60), track(svc, 14)
    # 90 days: the sale (30 d ago) matched to the 70-day-old lot first
    assert sum(f["qty"] for f in t90["flips"]) == 15 and t90["all"]["cost"] == 15000
    # 60 days: the same sale, the same cost (FIFO over all your mail), not re-matched to the 40-day-old lot
    assert t60["all"]["cost"] == 15000 and t60["all"]["profit"] == t90["all"]["profit"]
    # 14 days: the sale is older: not listed
    assert t14["flips"] == [] and t14["all"]["flips"] == 0
    # the units you still hold never vanish: 30 bought - 15 sold - 3 used = 12, whatever the look-back
    for t in (t90, t60, t14):
        assert {p["item_id"]: p["qty"] for p in t["open"]}.get(2589) == 12, t["open"]
        assert t["removed"][0]["qty"] == 3, "the removal took its 3 units ('0 *' before)"


def test_craft_tracker_keeps_stock_and_costs_outside_the_look_back(tmp_path):
    from goldintel.crafting.tracker import track
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Me", "us", faction="horde")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=3922, name="Handful of Copper Bolts", profession_id=pid, reagents=[(2840, 1)],
                       outputs=[(4359, 2, 2)], source="test", verification="confirmed")
    now = T0 + 100 * D
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, "
                      "cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, "purchase", now - 60 * D, HO, 2840, "Bar", 10, 1000, None, None, None, None, "p"))
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 3922, 10, now - 15 * D, "a"))   # 20 bolts
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, "
                      "cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, "sale", now - 5 * D, HO, 4359, "Bolt", 16, 1600, 80, None, None, None, "s"))
    repo.commit()
    svc = Services(repo, lambda: now)
    t14, t30 = track(svc, 14), track(svc, 30)
    # the craft is 15 days old: not listed with 14 days, but its 4 unsold bolts are still yours
    assert t14["summary"]["batches"] == 0 and t14["crafts_ever"] == 1
    assert {s["item_id"]: s["qty"] for s in t14["open"]}.get(4359) == 4
    # the sale 5 days ago is in both windows, at the material cost of units crafted before the window
    assert t14["summary"]["profit"] == t30["summary"]["profit"] == 1520 - 800
    assert t30["summary"]["batches"] == 1


# ── TAB-APPC-014 ───────────────────────────────────────────────────────────
def test_cart_line_priced_from_the_last_price_seen_says_so():
    from goldintel import cartcheck
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    now = T0 + 10 * D
    ing = IngestService(repo, clock=lambda: now)
    _import(ing, HO, now - 2 * D, 2589, 500)                              # one scan 2 days ago, no history
    repo.commit()
    svc = Services(repo, lambda: now)
    items = [{"k": "c1", "id": 2589, "q": 5, "max": 900, "from": "horde", "to": "", "group": "item"}]
    cartcheck.fill_prices(svc, items, {}, HO, now)
    it = items[0]
    assert it["price"] > 0
    assert it["basis"] == "last_seen", it
    assert it["seen"] and it["seen"] <= now


# ── TAB-PAR-008 ────────────────────────────────────────────────────────────
def test_in_game_event_line_carries_its_epoch_day_and_sell_window():
    from goldintel.companion.ingame import deals
    from goldintel.eventplaybook import load
    up = {"event": {"name": "Raids unlock: Test", "day": 20_800}, "days": 0, "playbooks": ["raid_general"]}
    ev = deals.event_line(SimpleNamespace(svc=None), HO, up)
    assert ev["e"] == 20_800 and ev["d"] == 0
    assert ev["w"] == int(load()["timing"]["sell_window_days"])


def test_in_game_cart_trust_uses_the_last_price_seen_too():
    """TAB-GAMEA-012: the data file's cart line badge agrees with the cart line's price basis."""
    from goldintel.companion import trustexport as TX
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    now = T0 + 10 * D
    ing = IngestService(repo, clock=lambda: now)
    _import(ing, HO, now - 2 * D, 2589, 500)
    repo.commit()
    svc = Services(repo, lambda: now)
    f = TX.cart_trust(svc, [{"k": "c1", "id": 2589, "q": 5, "max": 900, "from": "horde"}], {"horde": HO}, now)[0]
    assert f["fl"][:1] == "S", f                                         # basis last seen, not X (no price)
