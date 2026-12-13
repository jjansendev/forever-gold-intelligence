"""Trainer payback (services/crafting.trainer_payback): training fee / profit per craft, rounded up; unknown recipes
only; no payback for a loss or an incomplete price (None, never 0)."""
from __future__ import annotations

from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services

NOW = 1_795_600_000_000


def _svc(monkeypatch, rows):
    s = Services(SQLiteRepository(), lambda: NOW)
    monkeypatch.setattr(Services, "crafting", lambda self, m, **kw: {"all": rows, "fees": {"cut_rate": 0.05}})
    for name, cost in (("Bolt of Silk Cloth", 2000), ("Heavy Silk Bandage", 5000), ("Losing Thing", 100),
                       ("Half Priced", 300), ("Not In Database", 50), ("Known Already", 10)):
        s.repo.conn.execute("INSERT INTO trainer_service VALUES ('Tailoring', ?, 100, ?, 20, ?)", (name, cost, NOW))
    s.repo.commit()
    return s


def test_payback_rows(monkeypatch):
    rows = [{"recipe_id": 1, "name": "Bolt of Silk Cloth", "profit": 300, "complete": True, "known": False, "demand_sizing": 4},
            {"recipe_id": 2, "name": "Heavy Silk Bandage", "profit": 5000, "complete": True, "known": False},
            {"recipe_id": 3, "name": "Losing Thing", "profit": -20, "complete": True, "known": False},
            {"recipe_id": 4, "name": "Half Priced", "profit": None, "complete": False, "known": False,
             "incomplete_reason": "no price for Silk"},
            {"recipe_id": 5, "name": "Known Already", "profit": 900, "complete": True, "known": True}]
    d = _svc(monkeypatch, rows).trainer_payback("m")
    by = {r["name"]: r for r in d["rows"]}
    assert "Known Already" not in by
    assert by["Heavy Silk Bandage"]["payback_crafts"] == 1 and by["Heavy Silk Bandage"]["payback_days_est"] is None
    assert by["Bolt of Silk Cloth"]["payback_crafts"] == 7 and by["Bolt of Silk Cloth"]["payback_days_est"] == 1.8
    assert by["Losing Thing"]["payback_crafts"] is None and by["Losing Thing"]["profit"] == -20
    assert by["Half Priced"]["profit"] is None and by["Half Priced"]["why"] == "no price for Silk"
    assert by["Not In Database"]["why"] == "not in the recipe database"
    assert [r["name"] for r in d["rows"]][:2] == ["Heavy Silk Bandage", "Bolt of Silk Cloth"]


def test_no_trainers_seen(monkeypatch):
    s = Services(SQLiteRepository(), lambda: NOW)
    assert "open a profession trainer" in s.trainer_payback("m")["note"]
