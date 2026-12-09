"""Synthetic farming sessions, auction mail, ledger, craft and inventory records for the realised-GPH
attribution tests (farming/attribution.py). Invented numbers, no personal data: two characters of one
account ('Farmer' and 'Banker'), a market with a few priced items."""
from __future__ import annotations

import json

from goldintel.db.repository import SQLiteRepository
from goldintel.markets import canonical_market

H = 3_600_000
DAY = 24 * H
T0 = 480_000 * H                    # a fixed hour in 2024, the first session's start
M = "forever.us.pvp.horde"
ORE, BAR, CLOTH, JUNK = 2770, 2840, 2589, 4865      # Copper Ore, Copper Bar, Linen Cloth, Ruined Pelt


class World:
    def __init__(self) -> None:
        self.repo = repo = SQLiteRepository()
        repo.upsert_market(canonical_market("us", "pvp", "horde"))
        for name in ("Farmer", "Banker"):
            repo.conn.execute("INSERT INTO character (name, realm, region) VALUES (?, 'Forever', 'us')", (name,))
        self.farmer, self.banker = (r["character_id"] for r in repo.query("SELECT character_id FROM character ORDER BY 1"))
        for iid, name, vend in ((ORE, "Copper Ore", 5), (BAR, "Copper Bar", 10), (CLOTH, "Linen Cloth", 13),
                                (JUNK, "Ruined Pelt", 5)):
            repo.conn.execute("INSERT INTO item (item_id, name, vendor_sell, source, updated_at) VALUES (?,?,?,?,?)",
                              (iid, name, vend, "test", T0))
        self._n = 0

    def session(self, start: int, hours: float | None, items: dict[int, int], *, coin: int = 0, char="farmer",
                consumables: int = 0, zone: str = "Durotar") -> int:
        end = start if hours is None else start + int(hours * H)
        cur = self.repo.conn.execute(
            "INSERT INTO farming_session (character_id, started_at, ended_at, consumables_cost, zone, notes, source) "
            "VALUES (?,?,?,?,?,?,?)", (getattr(self, char) if char else None, start, end, consumables, zone,
                                       json.dumps({"lootCopper": coin}), "test"))
        for iid, q in items.items():
            self.repo.conn.execute("INSERT INTO farming_session_item VALUES (?,?,?)", (cur.lastrowid, iid, q))
        return cur.lastrowid

    def mail(self, kind: str, t: int, item: int, qty: int, *, gross: int | None = None, char="farmer",
             deposit: int | None = None, cut_rate: float = 0.05) -> int:
        """A sale mail as the game sends it: gross, the 5% faction cut, the deposit refunded with the money."""
        self._n += 1
        cut = net = None
        if kind == "sale" and gross is not None:
            cut = round(gross * cut_rate)
            net = gross - cut + (deposit or 0)
        cur = self.repo.conn.execute(
            "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, cut, deposit,"
            " net, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (getattr(self, char), kind, t, M, item, qty, gross, cut, deposit, net, f"fp{self._n}"))
        return cur.lastrowid

    def inventory(self, t: int, holdings: dict[int, int], *, char="farmer", location="bags") -> None:
        for iid, q in holdings.items():
            self.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)",
                                   (getattr(self, char), location, iid, q, t))

    def vendor_sale(self, t: int, amount: int, *, char="farmer") -> int:
        self._n += 1
        cur = self.repo.conn.execute(
            "INSERT INTO gold_transaction (character_id, occurred_at, amount, category, source, source_ref, confidence,"
            " fingerprint) VALUES (?,?,?,?,?,?,?,?)",
            (getattr(self, char), t, amount, "vendor_sale", "addon", f"ref{self._n}", 0.8, f"f{self._n}"))
        return cur.lastrowid

    def recipe(self, recipe_id: int, reagents: dict[int, int], output: int, qty: int = 1) -> None:
        r = self.repo.conn
        r.execute("INSERT OR IGNORE INTO profession (name, kind, max_skill) VALUES ('Mining','primary_gathering',300)")
        pid = self.repo.one("SELECT profession_id FROM profession WHERE name='Mining'")["profession_id"]
        r.execute("INSERT INTO recipe (recipe_id, name, profession_id, source) VALUES (?,?,?,'test')", (recipe_id, "Smelt", pid))
        for iid, q in reagents.items():
            r.execute("INSERT INTO recipe_reagent VALUES (?,?,?)", (recipe_id, iid, q))
        r.execute("INSERT INTO recipe_output (recipe_id, item_id, qty_min, qty_max) VALUES (?,?,?,?)", (recipe_id, output, qty, qty))

    def craft(self, t: int, recipe_id: int, n: int, *, char="farmer") -> None:
        self._n += 1
        self.repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (getattr(self, char), recipe_id, n, t, f"c{self._n}"))

    def prices(self, t: int, prices: dict[int, int]) -> None:
        """A full AH snapshot so the items have a market value (the theoretical figure)."""
        from goldintel.ingest.service import IngestService
        auctions, n = [], 0
        for iid, unit in prices.items():
            for k in range(6):
                n += 1
                auctions.append({"id": n, "item": {"id": iid}, "quantity": 20, "unit_price": unit + k, "time_left": "LONG"})
        IngestService(self.repo, clock=lambda: t).import_bytes(
            "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=t, scope="all")
