"""The external-demand marker and the provider credit on every payload that shows a demand rate
(market/demand.external_keys / add_credits; docs/EXTERNAL_SALES.md "Where the credit shows").

The provider terms need a visible credit wherever TSM's figures appear. With a source on, a list row's sold-per-day
can be TSM's figure ("house"), be blended with it ("prior"), or be flagged against TSM's region figure ("flag"):
such rows carry `demand_method` / `demand_external`, and the payload carries `credits` once at its top level.
With the sources off, no payload gains a key (the golden board is byte-equal: test_opportunity_scenarios).

How the external layer is switched on here: SYNTHETIC. `_force` replaces market/demand._with_external with a stand-in
that marks every estimate the way the real layer does (via the real _external_substitute / _external_use), so the
real payload code runs end to end without downloading anything. Data: tools/make_sample_db.py (SYNTHETIC) and the
synthetic fixtures of test_price_gaps.py, test_signals.py, alts_fixture.py and test_external_sales.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.market import demand as dm
from goldintel.services import Services
from goldintel.sources.external_read import CREDITS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db  # noqa: E402

HORDE = "forever.us.pvp.horde"
UMBRAL_CREDITS = [CREDITS["umbral"], CREDITS["tsm"]]
TSM_CREDITS = [CREDITS["tsm"]]


def _force(monkeypatch, kind: str = "house") -> None:
    """Every estimate with a rate gets the external layer's marks (SYNTHETIC figures: twice the own rate, so no
    row drops out of a list for a lower low end)."""
    def fake(repo, market_id, est, today, now, missing, days=14):
        for d in est.values():
            if not d or d.get("units_per_day") is None:
                continue
            hf = {"sold_per_day": max(1.0, 2.0 * float(d["units_per_day"])), "source": "umbral", "age_h": 2.0}
            if kind == "house":
                dm._external_substitute(d, hf)
            elif kind == "prior":
                dm._external_use(d, hf, "prior", {k: d.get(k) for k in dm._BEFORE_KEYS})
                d["external_use"]["weight"] = 0.05
            else:
                d["external_check"] = {"region_sold_per_day": 1.0, "ratio": 9.9, "flag": True, "threshold": 5.0,
                                       "source": "tsm", "scope": "region", "text": "this estimate is 9.9x TSM's region"}
            d["external"] = {"figures": [], "credits": dm.external_credits([kind])}
    monkeypatch.setattr(dm, "_external_on", lambda repo: True)
    monkeypatch.setattr(dm, "_with_external", fake)


def _marked(o) -> list[dict]:
    """Every dict anywhere in a payload that carries the marker key (set or not)."""
    out: list[dict] = []

    def walk(x):
        if isinstance(x, dict):
            if "demand_external" in x:
                out.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(o)
    return out


def _external_payload(p: dict, kind: str = "house", credits=None) -> list[dict]:
    rows = _marked(p)
    assert rows, "no row carries the marker"
    assert all(r["demand_external"] == kind for r in rows)
    assert p["credits"] == (credits or (TSM_CREDITS if kind == "flag" else UMBRAL_CREDITS))
    return rows


def _plain_payload(p) -> None:
    assert not _marked(p), "sources off: no row gains the marker"
    assert not any("demand_method" in r for r in _all_dicts(p))
    if isinstance(p, dict):
        assert "credits" not in p


def _all_dicts(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _all_dicts(v)
    elif isinstance(o, list):
        for v in o:
            yield from _all_dicts(v)


# ── the helpers ────────────────────────────────────────────────────────────────────────────────────────────────
def test_kind_keys_and_credits():
    assert dm.external_kind(None) is None and dm.external_kind({"method": "lifecycle_v2"}) is None
    assert dm.external_kind({"method": "external_house"}) == "house"
    assert dm.external_kind({"method": "lifecycle_v2", "external_use": {"mode": "prior"}}) == "prior"
    assert dm.external_kind({"method": "lifecycle_v2", "external_check": {"flag": False}}) is None
    assert dm.external_kind({"method": "lifecycle_v2", "external_check": {"flag": True}}) == "flag"
    # attached figures alone (demand.external off) change nothing: no marker
    assert dm.external_keys({"method": "lifecycle_v2", "external": {"figures": [{}]}}) == {}
    assert dm.external_keys({"method": "external_house"}) == {"demand_method": "external_house", "demand_external": "house"}
    assert dm.external_credits(["house"]) == UMBRAL_CREDITS and dm.external_credits(["flag"]) == TSM_CREDITS
    assert dm.external_credits(["flag", "prior"]) == [CREDITS["tsm"], CREDITS["umbral"]]
    assert dm.payload_credits([{"demand_external": None}], [{}]) == []
    p = dm.add_credits({"rows": []}, [{"demand_external": None}])
    assert "credits" not in p
    assert dm.add_credits({}, [{"demand_external": "prior"}])["credits"] == UMBRAL_CREDITS


# ── the sample database: lists that have rows there ─────────────────────────────────────────────────────────────
def _catalog(repo):
    """A cooldown recipe (SYNTHETIC) for the cooldown list: 2 Sample Herb + 1 Sample Vial -> Sample Potion, 20 h."""
    repo.conn.execute("INSERT INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, makes_item, makes_qty, "
                      "learn, yellow, green, grey, cooldown_ms) VALUES (?,?,?,0,?,?,?,'trainer',1,1,1,?)",
                      (9200101, "Sample Transmute", "Alchemy", json.dumps([[9000005, 2], [9000003, 1]]), 9000006, 1.0,
                       20 * 3_600_000))
    repo.commit()


@pytest.fixture()
def sample(tmp_path):
    """A factory: each call is a NEW sample database (the item analyses are memoised per database and data, so a
    payload read with the sources off and one read with them on never share an analysis)."""
    repos: list = []
    now = now_ms()

    def make() -> Services:
        repo = SQLiteRepository(sample_db(str(tmp_path / f"s{len(repos)}.db")))
        _catalog(repo)
        repos.append(repo)
        return Services(repo, clock=lambda: now)
    yield make
    for r in repos:
        r.close()


def _lists(svc) -> dict:
    from goldintel.services import opportunities as opp
    return {"crafting": svc.crafting(HORDE), "cooldowns": svc.cooldown_crafts(HORDE), "catalog": svc.catalog_scan(HORDE),
            "dips": svc.signals_dips(HORDE), "jumps": svc.signals_demand_jumps(HORDE), "cross": svc.cross_ah(HORDE),
            "board": opp.build(svc, HORDE)}


def test_sources_off_no_payload_gains_a_key(sample):
    got = _lists(sample())
    for name, p in got.items():
        _plain_payload(p)
    assert got["crafting"]["all"] and got["cooldowns"]["rows"] and got["dips"]["items"] and got["cross"]["opportunities"]


def test_house_figure_marks_every_list_and_credits_it_once(sample, monkeypatch):
    _force(monkeypatch, "house")
    got = _lists(sample())
    for name in ("crafting", "cooldowns", "catalog", "dips", "jumps", "cross", "board"):
        if name == "jumps" and not _marked(got[name]):
            # in the first 2 h of a UTC day the sample is built as of the previous day's end (make_sample_db), and
            # its demand-jump list can be empty: nothing to mark, nothing to credit (asserted just below)
            assert "credits" not in got[name]
            continue
        rows = _external_payload(got[name])
        assert all(r["demand_method"] == "external_house" for r in rows if "demand_method" in r), name
    # crafting: the row's own keys; the budget plan's lines keep them
    c = got["crafting"]["all"][0]
    assert c["demand_external"] == "house" and c["liquidity_units_per_day"] is not None
    # catalog scan: the paged rows carry it, and the credit is the page's (not a stale one of the memo)
    cat = got["catalog"]
    assert any(r.get("demand_external") for r in cat["can_craft"]["rows"] + cat["needs_recipe"]["rows"])
    # flips: the marker says what the layer did (external_use, numbers before it) and its caveat codes
    sd = next(o["sell_demand"] for o in got["cross"]["opportunities"] if (o.get("sell_demand") or {}).get("demand_external"))
    assert sd["external_use"]["mode"] == "substitute" and "units_per_day" in sd["before_external"]
    assert "external_house" in sd["caveats"] and sd["method"].startswith("external:")
    # the board: only rows whose page row was external, credit at the top level
    b = got["board"]
    assert any(r.get("demand_external") == "house" for r in b["rows"])


@pytest.mark.parametrize("kind", ["prior", "flag"])
def test_prior_and_flag_kinds(sample, monkeypatch, kind):
    _force(monkeypatch, kind)
    svc = sample()
    _external_payload(svc.crafting(HORDE), kind)
    d = svc.cross_ah(HORDE)
    rows = _external_payload(d, kind)
    if kind == "flag":
        assert any((r.get("external_check") or {}).get("flag") for r in rows)
        assert any("external_disagrees" in (r.get("caveats") or []) for r in rows)


def test_item_signals_demand_carries_external_credits(sample, monkeypatch):
    plain = sample().item_signals(HORDE, "9000006")["demand"]
    assert "external" not in plain and "demand_external" not in plain
    _force(monkeypatch, "house")
    d = sample().item_signals(HORDE, "9000006")["demand"]
    assert d["demand_external"] == "house" and d["demand_method"] == "external_house"
    assert d["external"]["credits"] == UMBRAL_CREDITS
    assert d["external_use"]["mode"] == "substitute" and "external_house" in {c["code"] for c in d["caveats"]}


def test_item_tip_sales_line(sample, monkeypatch):
    from goldintel.services.itemtip import item_tip
    t = item_tip(sample(), HORDE, "9000006")
    assert "demand_external" not in t and "credits" not in t
    _force(monkeypatch, "prior")
    t = item_tip(sample(), HORDE, "9000006")
    assert t["demand_external"] == "prior" and t["credits"] == UMBRAL_CREDITS


def _with_vendor(svc: Services) -> Services:
    # SYNTHETIC: a vendor sells Sample Vial (AH ~20c) for 2c, unlimited
    svc.repo.add_vendor_price(1, "Sample Vendor", 9000003, 2, 1, False, svc.clock(), "addon")
    svc.repo.commit()
    return svc


def test_vendor_to_ah_sells_a_day(sample, monkeypatch):
    off = _with_vendor(sample()).vendor_flips_both(HORDE)
    _plain_payload(off)
    if not off["vendor_to_ah"]:
        pytest.skip("the sample has no vendor flip today (time-of-day dependent sample)")
    _force(monkeypatch, "house")
    _external_payload(_with_vendor(sample()).vendor_flips_both(HORDE))


# ── lists the sample has no rows for: their own synthetic fixtures ─────────────────────────────────────────────
def test_price_gaps(monkeypatch):
    import test_price_gaps as G
    from goldintel.market import gaps
    from goldintel.market.history import HistoryService
    repo = G._market()
    off = gaps.layers(repo, HistoryService(repo), G.M, G.NOW, cut=G.CUT)
    assert off["items"]
    _plain_payload(off)
    _force(monkeypatch, "house")
    repo = G._market()
    on = gaps.layers(repo, HistoryService(repo), G.M, G.NOW, cut=G.CUT)
    rows = _external_payload(on)
    assert {r["item_key"] for r in rows} >= {r["item_key"] for r in on["items"]}


def _shortage_repo():
    import test_signals as S
    from goldintel.ingest.service import IngestService
    repo = S._repo()
    ing = IngestService(repo, clock=lambda: S.NOW)
    for j in range(4):
        q = 5 if j == 3 else 50
        S._bz(ing, S.NOW - (4 - j) * S.H, [(100 * j + 1, S.ITEM, q, 100)])
    for d in range(3):
        S._demand(repo, S.HERE.market_id, S.ITEM, S.TODAY - d, 30)
    repo.commit()
    return repo, S


def test_shortage_watch(monkeypatch):
    from goldintel.market.history import HistoryService
    from goldintel.market.watch import shortage
    repo, S = _shortage_repo()
    off = shortage(repo, HistoryService(repo), S.HERE.market_id, S.NOW)
    assert off["items"]
    _plain_payload(off)
    _force(monkeypatch, "prior")
    repo, S = _shortage_repo()
    _external_payload(shortage(repo, HistoryService(repo), S.HERE.market_id, S.NOW), "prior")


def test_alts(monkeypatch):
    import alts_fixture as F
    from goldintel.services.alts import alt_opportunities
    off = alt_opportunities(F.build())
    assert off["rows"]
    _plain_payload(off)
    # the fixture's demand is the scan-churn fallback (no snapshot pairs), which the external layer never touches:
    # mark the analyses the alts read the way the layer marks an estimate (SYNTHETIC)
    from goldintel.services import alts as A
    real = A.Pricer.analysis

    def marked(self, market, item_id):
        a = real(self, market, item_id)
        d = a.demand or {}
        if d.get("units_per_day") is not None and not d.get("external_use"):
            dm._external_substitute(d, {"sold_per_day": max(1.0, 2.0 * d["units_per_day"]), "source": "umbral",
                                        "age_h": 1.0})
            dm.annotate(d)
        return a
    monkeypatch.setattr(A.Pricer, "analysis", marked)
    on = alt_opportunities(F.build())
    rows = _external_payload(on)
    kinds = {r.get("kind") for r in on["rows"] if r.get("demand_external") or (r.get("demand") or {}).get("demand_external")}
    assert kinds & {"wrong_house", "idle_stock", "mats_to_alt"}, kinds
    assert rows


# ── the advisor: a tool result with external figures carries the credit and a note the model sees ──────────────
def test_advisor_tool_results_credit_external_figures(sample, monkeypatch):
    from goldintel.advisor.tools import XS_NOTE, build_tools, credit_external
    assert credit_external({"rows": [{"demand_external": None}]}) == {"rows": [{"demand_external": None}]}
    assert credit_external(["not", "a", "dict"]) == ["not", "a", "dict"]
    plain = credit_external(build_tools(sample(), HORDE, None, "balanced")["get_market_signals"].fn(kind="dips"))
    assert "credits" not in plain and "external_note" not in plain
    _force(monkeypatch, "house")
    out = credit_external(build_tools(sample(), HORDE, None, "balanced")["get_market_signals"].fn(kind="dips"))
    assert out["credits"] == UMBRAL_CREDITS and out["external_note"] == XS_NOTE
    assert any((r.get("demand") or {}).get("demand_external") == "house" for r in out["dips"])
    # the advisor applies it to every tool result
    src = (ROOT / "core/goldintel/advisor/advisor.py").read_text(encoding="utf-8")
    assert "out = credit_external(out)" in src


# ── the external-sales payloads: names on the bias check, caveats on the item view's briefs ──────────────────────
def test_check_largest_gaps_have_item_names(monkeypatch):
    import test_external_sales as X
    from goldintel.sources import external_sales_view as xv
    repo = X._repo(monkeypatch)
    rows = {}
    for i in range(5):
        k = str(9830000 + i)
        for d in range(6, -1, -1):
            X._demand_day(repo, k, X.TODAY - d, 5 + i)
        rows[k] = ((5 + i) / 2.0, 0.3, 100, 100, None)
    repo.upsert_item(9830000, name="Synthetic Gap Item", quality=1, source="sample", verification="unverified",
                     updated_at=X.NOW)
    repo.commit()
    X._put(repo, "umbral", "house", "us:house:113", rows)
    X._on(repo)
    gaps = xv.check(repo, X.M, X.NOW)["largest_gaps"]
    by = {g["item_key"]: g for g in gaps}
    assert by["9830000"]["name"] == "Synthetic Gap Item" and by["9830001"]["name"] is None      # unknown stays None
    got = xv.check(repo, X.M, X.NOW, names=lambda keys: {k: f"n{k}" for k in keys})["largest_gaps"]
    assert all(g["name"] == "n" + g["item_key"] for g in got)


def test_item_view_briefs_carry_their_caveats(monkeypatch):
    import test_external_sales as X
    from goldintel.sources import external_sales_view as xv
    repo = X._layer_repo(monkeypatch)
    X._on(repo)
    v = xv.item_view(repo, X.M, X.POOR, X.NOW)
    own, used = v["own_estimate"], v["estimate_in_use"]
    assert own["demand_external"] is None and "external_house" not in {c["code"] for c in own["caveats"]}
    assert {c["code"] for c in own["caveats"]} >= {"includes_cancels"}
    assert used["demand_external"] == "house" and used["caveats"][0]["code"] == "external_house"
    assert all(set(c) == {"code", "text"} for c in own["caveats"] + used["caveats"])


# ── 0.26.0 review follow-up: the other payloads that show a demand rate ─────────────────────────────────────────────
def _kinds(o) -> list:
    out: list = []

    def w(x):
        if isinstance(x, dict):
            if x.get("demand_external"):
                out.append(x["demand_external"])
            for v in x.values():
                w(v)
        elif isinstance(x, list):
            for v in x:
                w(v)
    w(o)
    return out


def test_shuffles_mark_sells_and_route_nodes(sample, monkeypatch):
    plain = sample().shuffles(HORDE)
    assert plain["shuffles"] and not _kinds(plain) and "credits" not in plain
    _force(monkeypatch, "house")
    d = sample().shuffles(HORDE)
    assert any(x.get("demand_external") == "house" for f in d["shuffles"] for x in f["sells"])
    assert any(_kinds(f["route"]) for f in d["shuffles"]) and d["credits"] == UMBRAL_CREDITS


def test_content_event_plan_rows(sample, monkeypatch):
    from goldintel import events
    plain = events.plan(sample(), HORDE, 3)
    assert plain["items"] and not _kinds(plain) and "credits" not in plain
    _force(monkeypatch, "prior")
    p = events.plan(sample(), HORDE, 3)
    assert all(r.get("demand_external") == "prior" for r in p["items"] if r.get("demand_per_day"))
    assert p["credits"] == UMBRAL_CREDITS


def test_my_sales_estimate_here(sample, monkeypatch):
    from goldintel.market.calibration import item_sales
    svc = sample()
    plain = item_sales(svc.repo, HORDE, "9000006", svc.clock())
    assert "demand_external" not in plain and "credits" not in plain
    _force(monkeypatch, "house")
    svc = sample()
    d = item_sales(svc.repo, HORDE, "9000006", svc.clock())
    assert d["demand_external"] == "house" and d["credits"] == UMBRAL_CREDITS


def test_swing_inventory_guides_playbook_carry_the_marker():
    """These need a forecast history, stock, guides or playbook items the sample has none of: their rows take the
    marker from the same estimate the rate comes from (external_keys) and the payload its credits (add_credits)."""
    for rel, marks in (("core/goldintel/services/flips.py", ("**_xs_keys(a.demand)", "add_credits({\"horizon_days\"")),
                       ("core/goldintel/inventory_health.py", ("**external_keys(d)", "return add_credits({")),
                       ("core/goldintel/services/guides.py", ("**(_xs(a.demand) if a else {})", "add_credits(out, items")),
                       ("core/goldintel/eventplaybook.py", ("r.update(external_keys(a.demand))", "add_credits(base, rows)"))):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert all(m in src for m in marks), rel
