"""GB-049: the cache warmer rebuilds pages for new price data only once the data has settled (no new batch or rollup
for SETTLE_S, or MAX_SETTLE_S after the first change), only the pages the dashboard asked for in the last
RECENT_S, and at most MAX_PAGES of them. A save of yours (no new data) is rebuilt at once. SYNTHETIC scans."""
from __future__ import annotations

from test_performance_paths import NOW, scan, setup

from goldintel.api.server import App
from goldintel.workers.warmer import CacheWarmer
from goldintel.services import Services

H = 3_600_000
HORDE = "forever.us.pvp.horde"


def test_new_data_waits_until_it_has_settled(tmp_path):
    db, repo, ing = setup(tmp_path)
    b = scan(ing, HORDE, NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    w = CacheWarmer(app)
    s = app.services()
    assert w.settled(s, now=1000.0)                        # a fresh start builds at once
    assert w.settled(s, now=1005.0)                        # nothing new: still settled
    t = 2000.0
    for i in range(12):                                    # a catch-up: a batch every 50 s for 10 minutes
        scan(ing, HORDE, NOW - H + (i + 1) * 60_000, range(1, 21), f"c{i}")
        assert not w.settled(s, now=t) or t - 2000.0 >= w.MAX_SETTLE_S
        t += 50.0
    assert w.settled(s, now=t)                             # ... at most MAX_SETTLE_S after it began
    scan(ing, HORDE, NOW, range(1, 21), "last")
    assert not w.settled(s, now=t + 1)
    assert not w.settled(s, now=t + 1 + w.SETTLE_S - 1)
    assert w.settled(s, now=t + 1 + w.SETTLE_S)            # a minute without new data
    # a save of yours changes no price data: no wait
    app.dispatch("POST", "/api/settings", {}, b'{"ruleset": "pvp"}')
    assert w.settled(s, now=t + 2 + w.SETTLE_S)


def test_only_recent_pages_and_at_most_max_pages(tmp_path, monkeypatch):
    db, repo, ing = setup(tmp_path)
    b = scan(ing, HORDE, NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    w = CacheWarmer(app)
    pages = [("/api/items", {"market": HORDE, "q": str(i)}) for i in range(10)]
    for path, q in pages:
        app.dispatch("GET", path, q, b"")
    old = pages[0]
    key = (old[0], tuple(sorted(old[1].items())))
    app._recent_at[key] -= w.RECENT_S + 1                   # asked for 30 minutes ago: not open any more
    b2 = scan(ing, HORDE, NOW, range(21, 31), "b")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b2.batch_id])
    built = []
    real = app.dispatch

    def spy(method, path, q, body, **k):
        if k.get("warming"):
            built.append(q["q"])
        return real(method, path, q, body, **k)
    monkeypatch.setattr(app, "dispatch", spy)
    assert w.run_once() == w.MAX_PAGES
    assert built == [str(i) for i in range(9, 9 - w.MAX_PAGES, -1)]          # the most recent first
    assert "0" not in built
