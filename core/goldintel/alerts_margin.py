"""Margin alerts: tell me when a cross-house flip of an item, or a craft of a recipe, nets at least my floor.

    cross  target = item key, market_id = the house you buy at. The value is the best cross-house flip of the item
           from that house (services/crossah.cross_ah): profit per unit after the selling house's cut.
    craft  target = recipe id, market_id = the house you sell at. The value is the craft's expected profit
           (services/crafting.crafting): output after the cut, less materials, less the expected deposit loss.

Freshness first (an alert never fires on old prices): each check takes the age of the OLDEST price behind the value
(both houses' observations for a flip, every reagent and the output for a craft). Older than the alert's max_age_s,
or of unknown age, and the alert does not fire: its state says "stale" with that age, so the page can say why it is
quiet. An incomplete craft (a reagent with no price) or an item with no flip right now is "missing", never zero.

Every check records last_check_at, last_state, last_value and last_age_s on the alert; a fire also records
last_triggered_at. One alert fires at most once a day (the deal list's key carries the day).
"""
from __future__ import annotations

from typing import Any

DAY_MS = 86_400_000
DEFAULT_MAX_AGE_S = 3 * 3600
MAX_FLOOR = 10_000_000 * 10_000                 # 10 million gold: far above any real margin
KINDS = ("cross", "craft")
STATES = ("fired", "under", "stale", "missing")


class BadAlert(ValueError):
    pass


def add(repo, *, kind: str, market_id: str, target: str, floor: int, max_age_s: int | None, now: int) -> int:
    if kind not in KINDS:
        raise BadAlert("kind must be cross or craft")
    if repo.get_market(str(market_id or "")) is None:
        raise BadAlert("unknown market")
    t = str(target or "").strip()
    if kind == "craft" and not t.isdigit():
        raise BadAlert("a craft alert needs a recipe id")
    if kind == "cross" and not (t.split("|")[0].isdigit() and len(t) <= 64):
        raise BadAlert("a cross alert needs an item id")
    if isinstance(floor, bool) or not isinstance(floor, int) or not 0 < floor <= MAX_FLOOR:
        raise BadAlert("floor must be a positive amount of copper, at most 10,000,000 g")
    age = DEFAULT_MAX_AGE_S if max_age_s is None else max_age_s
    if isinstance(age, bool) or not isinstance(age, int) or not 300 <= age <= 7 * 86400:
        raise BadAlert("max age must be from 5 minutes to 7 days")
    cur = repo.conn.execute("INSERT INTO margin_alert (kind, market_id, target, floor, max_age_s, created_at) "
                            "VALUES (?,?,?,?,?,?)", (kind, market_id, t, floor, age, now))
    repo.commit()
    return int(cur.lastrowid)


def delete(repo, alert_id: int) -> None:
    repo.conn.execute("DELETE FROM margin_alert WHERE alert_id=?", (int(alert_id),))
    repo.commit()


def _age_s(now: int, *observed: Any) -> int | None:
    """Seconds since the OLDEST of these observation times (ms); None when any is unknown."""
    ts = [o for o in observed]
    if not ts or any(not isinstance(o, (int, float)) or isinstance(o, bool) or o <= 0 for o in ts):
        return None
    return max(0, int((now - min(ts)) // 1000))


def _cross_value(svc, al: dict, now: int, memo: dict) -> tuple[int | None, int | None, str | None]:
    """(net per unit, age s, why missing) of the best cross-house flip of the item bought at al.market_id."""
    if al["market_id"] not in memo:
        memo[al["market_id"]] = svc.cross_ah(al["market_id"])
    rows = [o for o in memo[al["market_id"]].get("opportunities", [])
            if str(o.get("item_key")) == al["target"] and o.get("buy_market") == al["market_id"]]
    if not rows:
        return None, None, "no cross-house flip of it from this house right now"
    best = max(rows, key=lambda o: o.get("profit_per_unit") or -10**15)
    return best.get("profit_per_unit"), _age_s(now, best.get("buy_observed_at"), best.get("sell_observed_at")), None


def _craft_value(svc, al: dict, now: int, memo: dict) -> tuple[int | None, int | None, str | None]:
    """(expected profit per craft, age s of the oldest market leg, why missing)."""
    if al["market_id"] not in memo:
        memo[al["market_id"]] = svc.crafting(al["market_id"])
    rid = int(al["target"])
    row = next((r for r in memo[al["market_id"]].get("all", []) if r.get("recipe_id") == rid), None)
    if row is None:
        return None, None, "the recipe isn't in your crafting data at this house"
    if not row.get("complete"):
        return None, None, row.get("incomplete_reason") or "a reagent or the output has no price"
    age = row.get("age")
    return row.get("profit"), (int(age) if isinstance(age, (int, float)) and not isinstance(age, bool) else None), None


def evaluate(svc, now: int, *, record: bool = True) -> list[dict]:
    """Check every active margin alert; returns the ones that fire now (fresh data, value >= floor)."""
    repo = svc.repo
    alerts = [dict(r) for r in repo.query("SELECT * FROM margin_alert WHERE active=1 ORDER BY alert_id")]
    fired: list[dict] = []
    memo_cross: dict = {}
    memo_craft: dict = {}
    for al in alerts:
        try:
            if al["kind"] == "cross":
                value, age, why = _cross_value(svc, al, now, memo_cross)
            else:
                value, age, why = _craft_value(svc, al, now, memo_craft)
        except Exception as e:  # noqa: BLE001 - one alert's failure never stops the others
            value, age, why = None, None, f"{type(e).__name__}: {e}"[:200]
        if value is None:
            state = "missing"
        elif age is None or age > al["max_age_s"]:
            state = "stale"
        elif value >= al["floor"]:
            state = "fired"
        else:
            state = "under"
        res = {**al, "value": value, "age_s": age, "state": state, "why": why, "name": _name(repo, al)}
        if record:
            repo.conn.execute(
                "UPDATE margin_alert SET last_check_at=?, last_state=?, last_value=?, last_age_s=?"
                + (", last_triggered_at=?" if state == "fired" else "") + " WHERE alert_id=?",
                (now, state, value, age, *((now,) if state == "fired" else ()), al["alert_id"]))
        if state == "fired":
            fired.append(res)
    if record:
        repo.commit()
    return fired


def _name(repo, al: dict) -> str | None:
    if al["kind"] == "cross":
        k = al["target"].split("|")[0]
        return (repo.items([int(k)]).get(int(k)) or {}).get("name") if k.isdigit() else None
    rec = repo.one("SELECT name FROM recipe WHERE recipe_id=?", (int(al["target"]),))
    return rec["name"] if rec else None


def listing(repo) -> list[dict]:
    """Every margin alert with its last check, and the name of its item or recipe."""
    rows = [dict(r) for r in repo.query("SELECT * FROM margin_alert ORDER BY created_at DESC")]
    ids = sorted({int(r["target"].split("|")[0]) for r in rows if r["kind"] == "cross" and r["target"].split("|")[0].isdigit()})
    names = repo.items(ids) if ids else {}
    for r in rows:
        if r["kind"] == "cross":
            r["name"] = (names.get(int(r["target"].split("|")[0])) or {}).get("name")
        else:
            rec = repo.one("SELECT name FROM recipe WHERE recipe_id=?", (int(r["target"]),))
            r["name"] = rec["name"] if rec else None
    return rows
