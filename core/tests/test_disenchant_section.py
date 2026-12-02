"""In-game Trackers tab, Disenchant view: the section's de / dsum (companion/ingame/auctions.py), the same numbers
as /api/disenchant-tracker, trust fields, cap and budget, and the view rendered by the mock client
(TabAuctions.lua). All ids, names and prices SYNTHETIC except the Classic material ids."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ingame_harness as H  # noqa: E402
import test_auctions_section as A  # noqa: E402

from goldintel.companion.ingame import auctions  # noqa: E402
from goldintel.disenchanting import records  # noqa: E402

needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")
NOW, HR = A.NOW, A.HR
DUST, SHARD = 10940, 10978
DAY = 86_400_000


def make(path=":memory:", extra=0):
    svc = A.make(path)
    repo = svc.repo
    repo.upsert_item(A.CRAFTED, source="test", updated_at=NOW, name="Gizmo", quality=2, item_level=20, class_id=4,
                     subclass_id=1)
    for iid, name in ((DUST, "Strange Dust"), (SHARD, "Small Glimmering Shard")):
        repo.upsert_item(iid, source="test", updated_at=NOW, name=name)

    def de(key, at, item, mats):
        rec = records.parse({"k": key, "t": at // 1000, "id": item, "m": mats, "src": "loot", "q": 2 if item else None,
                             "il": 20 if item else None}, lambda v: int(v) * 1000)
        records.store(repo, 1, rec, NOW)
    de("a.1", NOW - DAY, A.CRAFTED, {DUST: 2})          # a crafted Gizmo (Craft Tracker basis)
    de("a.2", NOW - DAY + HR, None, {SHARD: 1})        # item not known
    for i in range(extra):                              # many different looted items
        de(f"x.{i}", NOW - 2 * DAY + i * 60_000, 9_500_000 + i, {DUST: 1})
    repo.commit()
    return svc


def section(svc):
    return A.section(svc)


def test_rows_summary_trust_and_parity_with_the_api(tmp_path):
    from goldintel.api.server import App
    path = tmp_path / "de.db"
    svc = make(path)
    sec = section(svc)
    rows = {r["id"]: r for r in sec["de"]["rows"]}
    assert set(rows) == {f"d:{A.CRAFTED}", "d:unknown"}
    g = rows[f"d:{A.CRAFTED}"]
    assert g["item"] == A.CRAFTED and g["n"] == "Gizmo" and g["cnt"] == 1 and g["m"] == [[DUST, 2]]
    u = rows["d:unknown"]
    assert "item" not in u and u["n"] == "(item not known)" and u["cu"] == 1 and "c" not in u
    api = App(str(path), clock=lambda: NOW).dispatch("GET", "/api/disenchant-tracker", {"days": "60"}, b"")
    items = {auctions.de_id(i["item_key"]): i for i in api["items"]}
    for rid, r in rows.items():
        i = items[rid]
        assert (r["cnt"], r.get("c"), r["rv"], r["pv"], r.get("rp"), r.get("pp")) == \
               (i["count"], i["cost"] if i["cost_known"] else None, i["realised"], i["projected"],
                i["realised_profit"], i["projected_profit"])
        if r["pv"]:
            assert {"cf", "fl"} <= set(r)                 # projected: the sell quote's trust goes with it
    s = api["summary"]
    assert (sec["dsum"]["n"], sec["dsum"]["rv"], sec["dsum"]["pv"], sec["dsum"]["days"]) == \
           (s["count"], s["realised"], s["projected"], 60)
    assert g.get("c") == api["items"][[i["item_key"] for i in api["items"]].index(str(A.CRAFTED))]["cost"]


def test_cap_and_budget_with_many_items():
    sec = section(make(extra=80))
    assert len(sec["de"]["rows"]) == auctions.LIMIT_DE and sec["de"]["total"] == 82
    from goldintel.companion import ingame
    assert ingame._size(sec) < auctions.BUDGET and "warn" not in sec


def test_no_disenchants_no_rows():
    sec = section(A.make())
    assert sec["de"]["rows"] == [] and sec["dsum"]["n"] == 0


@needs_lua
def test_disenchant_view_renders(tmp_path):
    p = H.write_file(tmp_path, [("auctions", auctions)], svc=make(), now_ms=NOW, houses=A.HOUSES)
    script = '''return function(ns, snap)
      ns.tabAuctions.select(6)
      local s = ns.tabs.snapshot("TabAuctions")
      return { t = s.tables[6], sum = ns.shell.page("TabAuctions").sum:GetText() } end'''
    s = H.render_tab(p, "TabAuctions", now=NOW // 1000 + 600, script=script)
    assert not s["errors"], s["errors"]
    t = s["script"]["t"]
    assert t["header"][:2] == ["Item", "DE"] and t["actions"] == ["Check"]
    names = {A.H_plain(r[0]) for r in t["rows"]}
    assert names == {"Gizmo", "(item not known)"}
    assert "2 disenchanted (60 days)" in s["script"]["sum"]
