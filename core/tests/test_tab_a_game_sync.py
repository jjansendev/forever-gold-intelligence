"""What the game gets from the app (tab audit, batch A).
TAB-PAR-001: the game's Deals tab, Home deals and tooltip signals follow the saved Flipping strategy.
TAB-PAR-002: settings and watchlist changes the game uses reach the next data file without new price data."""
import sys
from pathlib import Path
from types import SimpleNamespace

from goldintel.companion import datafile
from goldintel.companion.ingame import deals
from goldintel.db.repository import SQLiteRepository
from goldintel.flipping.engine import saved_strategy

sys.path.insert(0, str(Path(__file__).parent))


def test_saved_strategy_is_validated():
    repo = SQLiteRepository()
    assert saved_strategy(repo) == "balanced"
    repo.set_setting("flip_strategy", "aggressive")
    assert saved_strategy(repo) == "aggressive"
    repo.set_setting("flip_strategy", "nonsense")
    assert saved_strategy(repo) == "balanced"


class _Svc:
    def __init__(self, repo):
        self.repo, self.asked = repo, []

    def flips(self, market_id, strategy="balanced", **kw):
        self.asked.append(strategy)
        return {"opportunities": [], "signals": [], "short_history": False}

    def cross_ah(self, *a, **k):
        return {"opportunities": [], "pairs": 1}

    def vendor_flips_both(self, *a, **k):
        return {}

    def clock(self):
        return 1_795_000_000_000


def test_deals_section_uses_the_saved_strategy():
    repo = SQLiteRepository()
    repo.set_setting("flip_strategy", "aggressive")
    svc = _Svc(repo)
    ctx = SimpleNamespace(svc=svc, houses={"horde": "forever.us.pvp.horde"}, cap=lambda rows, n: {"rows": rows[:n]})
    sec = deals.build(ctx)
    assert sec["st"] == "aggressive" and svc.asked == ["aggressive"]


def test_data_file_flips_use_the_saved_strategy(monkeypatch):
    from test_cross_ah import build
    svc = build()
    svc.repo.set_setting("flip_strategy", "conservative")
    asked = []
    real = type(svc).flips

    def spy(self, market_id, strategy="balanced", *a, **k):
        asked.append(strategy)
        return real(self, market_id, strategy, *a, **k)
    monkeypatch.setattr(type(svc), "flips", spy)
    datafile.build(svc)
    assert asked and set(asked) == {"conservative"}, asked


def test_game_settings_and_watchlist_change_the_writer_token(tmp_path):
    from test_cross_ah import build
    svc = build()
    db = tmp_path / "q.db"
    svc.repo.conn.commit()
    svc.repo.conn.execute(f"VACUUM INTO '{db}'")
    sv = tmp_path / "_forever_" / "WTF" / "Account" / "A" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    (tmp_path / "_forever_" / "Interface" / "AddOns" / "GoldIntel").mkdir(parents=True)
    w = datafile.DataFileWorker(str(db), lambda: str(sv), min_gap_s=0)

    def run():
        w._last_secs = 0                           # no "wait three builds' time" between these small builds
        return w.run_once()["state"]
    assert w.run_once(force=True)["state"] == "ok"
    assert run() == "unchanged"
    repo = SQLiteRepository(str(db))
    for k, v in (("reserve", 2_500_000), ("de.my_rates", False), ("de.min_n", 30), ("flip_strategy", "aggressive"),
                 ("capital", 9_000_000)):
        repo.set_setting(k, v)
        repo.commit()
        assert run() == "ok", k
        assert run() == "unchanged", k
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)",
                      ("forever.us.pvp.horde", "2589", 1))
    repo.commit()
    assert run() == "ok", "watch add"
    repo.conn.execute("DELETE FROM watchlist")
    repo.commit()
    assert run() == "ok", "watch removal"
    repo.close()


def test_settings_and_watchlist_writes_wake_the_writer(tmp_path):
    import json

    from goldintel.api.server import App
    from test_cross_ah import build
    svc = build()
    db = tmp_path / "w.db"
    svc.repo.conn.commit()
    svc.repo.conn.execute(f"VACUUM INTO '{db}'")
    calls = []
    app = App(str(db))
    old = App.datafile_worker
    App.datafile_worker = SimpleNamespace(trigger=lambda: calls.append("t"))
    try:
        app.dispatch("POST", "/api/settings", {}, json.dumps({"reserve": "250g"}).encode())
        app.dispatch("POST", "/api/watchlist", {}, json.dumps({"market_id": "forever.us.pvp.horde", "item_key": "2589"}).encode())
        app.dispatch("POST", "/api/watchlist/delete", {}, json.dumps({"market_id": "forever.us.pvp.horde", "item_key": "2589"}).encode())
    finally:
        App.datafile_worker = old
    assert calls == ["t", "t", "t"]
