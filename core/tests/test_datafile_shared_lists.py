"""One data-file build computes each heavy per-house list once (datafile.BuildMemo).

The core file (deals, cross, vendor flips, recipes) and the in-game sections (ext.deals: flips,
Neutral/Faction, vendor flips; ext.crafting: crafts) ask for the same service results per house.
They were computed twice per house; now the second caller gets a copy of the first result, and the
file is byte-for-byte what it was. Data: tools/make_sample_db.py (SYNTHETIC)."""
import functools
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.services import Services


def _count(monkeypatch, calls: Counter):
    for name in datafile.BuildMemo.SHARED:
        f = getattr(Services, name)

        @functools.wraps(f)
        def w(self, *a, _f=f, _n=name, **k):
            calls[_n] += 1
            return _f(self, *a, **k)
        monkeypatch.setattr(Services, name, w)


def test_each_list_is_computed_once_per_house_and_the_file_is_unchanged(tmp_path, monkeypatch):
    repo = SQLiteRepository(sample_db(str(tmp_path / "s.db")))
    now = now_ms()
    datafile.build(Services(repo, clock=lambda: now), now)
    from goldintel.sources import catalog_fetch      # the planner loads the bundled recipe database once
    catalog_fetch.wait(repo.path, 30)
    calls: Counter = Counter()
    _count(monkeypatch, calls)
    shared = datafile.build(Services(repo, clock=lambda: now), now)
    houses = len(shared["markets"])
    assert houses == 2
    # crafting: the file's own list (catalog=True, shared by the core file and ext.crafting) plus the Trading Desk's
    # "Best actions now" (opportunity_rows -> best_actions: the layer's board asks for crafting(m), another list)
    assert calls["flips"] == houses and calls["vendor_flips_both"] == houses and calls["crafting"] == 2 * houses, calls
    # the same file without sharing (every call computed)
    calls.clear()
    monkeypatch.setattr(datafile.BuildMemo, "SHARED", ())
    plain = datafile.build(Services(repo, clock=lambda: now), now)
    # the file's own list and the board's build; Best actions ranks that same build (opportunities.current_build,
    # perf pass 2: one build per refresh), so it no longer builds Flipping and Crafting a third time
    assert calls["flips"] == 2 * houses and calls["crafting"] == 2 * houses, calls
    assert datafile.render(shared) == datafile.render(plain)
    repo.close()


def test_callers_get_their_own_copy():
    class Svc:
        def __init__(self):
            self.n = 0

        def flips(self, market_id, strategy="balanced"):
            self.n += 1
            return {"opportunities": [{"p": 1}]}

        def crafting(self, market_id, **kw):
            raise RuntimeError("boom")

    s = Svc()
    m = datafile.BuildMemo(s)
    a = m.flips("x")
    a["opportunities"][0]["p"] = 99                 # a caller changing its result
    b = m.flips("x", "balanced")                    # the same call with the default spelled out
    c = m.flips("x", strategy="balanced")
    assert s.n == 1 and b == {"opportunities": [{"p": 1}]} and c == b and b is not c
    assert m.flips("y") and s.n == 2                # another house: computed
    for _ in range(2):                              # a failure is not kept
        try:
            m.crafting("x")
        except RuntimeError:
            pass
    assert m.computed == {"flips": 2} and m.reused == {"flips": 2}
