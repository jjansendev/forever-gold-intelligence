"""Services: gold ledger, characters and the portfolio (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations


from ..ledger import ledger
from ..market.history import DAY_MS
from ..market.quote import TrustModel

from ._common import ServicesPart


class LedgerMixin(ServicesPart):
    # ── ledger / characters / portfolio ─────────────────────────────────────
    def ledger(self, days: int = 30, character_id: int | None = None) -> dict:
        now = self.clock()
        out = {}
        for label, d in (("day", 1), ("week", 7), ("month", 30), ("range", days)):
            out[label] = ledger.summary(self.repo, since=now - d * DAY_MS, until=now + 1, character_id=character_id)
        out["lifetime"] = ledger.summary(self.repo, since=0, until=now + 1, character_id=character_id)
        out["balances"] = ledger.balances(self.repo)
        out["balance_history"] = ledger.balance_history(self.repo, character_id, since=now - days * DAY_MS)
        out["recent"] = self.repo.query(
            "SELECT t.*, c.name AS character FROM gold_transaction t LEFT JOIN character c USING (character_id) "
            "WHERE (? IS NULL OR t.character_id=?) ORDER BY occurred_at DESC LIMIT 200", (character_id, character_id))
        hours = self.repo.one("SELECT SUM(ended_at-started_at) ms FROM farming_session WHERE ended_at IS NOT NULL")["ms"]
        farm_income = out["lifetime"]["by_group"].get("Farming (in)", 0)
        out["farming_gph_observed_raw"] = round(farm_income / (hours / 3_600_000)) if hours else None
        return out

    def characters(self) -> list[dict]:
        out = []
        bal = {b["character_id"]: b for b in ledger.balances(self.repo)}
        for c in self.repo.characters():
            cid = c["character_id"]
            out.append({**c, "gold": bal.get(cid, {}).get("copper"), "gold_observed_at": bal.get(cid, {}).get("observed_at"),
                        "professions": self.repo.character_professions(cid),
                        "known_recipes": len(self.repo.known_recipe_ids(cid)),
                        "inventory": self.repo.latest_inventory(cid),
                        "sessions": self.repo.one("SELECT COUNT(*) n FROM farming_session WHERE character_id=?", (cid,))["n"],
                        "income_30d": ledger.summary(self.repo, since=self.clock() - 30 * DAY_MS, until=self.clock() + 1,
                                                     character_id=cid)["net"]})
        return out

    def portfolio(self) -> dict:
        rows = self.repo.query("SELECT * FROM portfolio_position ORDER BY acquired_at DESC")
        now = self.clock()
        out, invested, value, realized_total = [], 0, 0, 0
        cost_live, unpriced = 0, 0             # GB-038: Unrealized compares like with like (live positions only)
        tms: dict = {}
        for r in rows:
            pv = self.h.live_price(r["market_id"], r["item_key"], now)
            cost = r["quantity"] * r["unit_cost"]
            cur = pv.value * r["quantity"] if (r["status"] == "open" and pv.is_live) else None
            # closed rows (POST /api/portfolio/{id}/close): unit_sale = what came in per unit, after the AH cut
            realized = (((r["unit_sale"] or 0) if r["status"] == "sold" else 0) * r["quantity"] - cost) \
                if r["status"] in ("sold", "written_off") and (r["status"] == "written_off" or r["unit_sale"] is not None) else None
            if realized is not None:
                realized_total += realized
            if r["status"] == "open":
                invested += cost
                value += cur or 0
                if cur is not None:
                    cost_live += cost
                else:
                    unpriced += 1
            row = {**r, "cost": cost, "current_value": cur, "unrealized": (cur - cost) if cur is not None else None,
                   "realized": realized, "price_live": pv.is_live, "price_observed_at": pv.observed_at}
            if r["status"] == "open" and r["market_id"]:
                # trust of the "value now" (P3-03): what selling it would fetch, by the shared trust model
                tm = tms.setdefault(r["market_id"], TrustModel(self.repo, self.h, r["market_id"], now))
                row.update(tm.sell_price(r["item_key"]).fields())
            out.append(row)
        names = self.names({r["item_key"] for r in rows})
        for r in out:
            r["name"] = names.get(r["item_key"])
        return {"positions": out, "open_cost": invested, "open_value_live": value, "realized_total": realized_total,
                "open_cost_live": cost_live, "unrealized_live": value - cost_live, "open_unpriced": unpriced,
                "note": "Open value uses live prices only; stale positions show no value (not zero)."}

    def character_exists(self, character_id: int) -> bool:
        return self.repo.one("SELECT 1 FROM character WHERE character_id=?", (character_id,)) is not None

    def add_position(self, vals: tuple) -> None:
        """vals: (character_id, market_id, item_key, quantity, unit_cost, acquired_at, source)."""
        self.repo.conn.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, "
                               "acquired_at, source) VALUES (?,?,?,?,?,?,?)", vals)

    def position(self, position_id: int) -> dict | None:
        return self.repo.one("SELECT * FROM portfolio_position WHERE position_id=?", (position_id,))

    def close_position(self, pos: dict, qty: int, status: str, closed_at: int, unit_sale: int) -> int:
        """Close `qty` units of an open position: all of them on its row, or split off onto a new closed
        row. -> the id of the closed row."""
        c = self.repo.conn
        if qty == pos["quantity"]:
            c.execute("UPDATE portfolio_position SET status=?, closed_at=?, unit_sale=? WHERE position_id=? AND status='open'",
                      (status, closed_at, unit_sale, pos["position_id"]))
            return pos["position_id"]
        c.execute("UPDATE portfolio_position SET quantity=quantity-? WHERE position_id=? AND status='open' AND quantity>?",
                  (qty, pos["position_id"], qty))
        cur = c.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, acquired_at, "
                        "status, closed_at, unit_sale, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (pos["character_id"], pos["market_id"], pos["item_key"], qty, pos["unit_cost"], pos["acquired_at"],
                         status, closed_at, unit_sale, pos["source"]))
        return cur.lastrowid

    def delete_position(self, position_id: int):
        return self.repo.conn.execute("DELETE FROM portfolio_position WHERE position_id=?", (position_id,))
