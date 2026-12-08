"""Repository methods for reference and user data (mixed into SQLiteRepository)."""
from __future__ import annotations

import json
from time import perf_counter as _perf
from typing import Any, Iterable

from ..models import clean_name
from . import health as _health
from . import refcache

# Classic skill-line ids (stable since 1.x). Forever values are confirmed at runtime by the
# addon, which records the skillLine it actually sees; mismatches raise a data-quality issue.
PROFESSIONS: tuple[tuple[int, str, str], ...] = (
    (171, "Alchemy", "primary_crafting"), (164, "Blacksmithing", "primary_crafting"),
    (333, "Enchanting", "primary_crafting"), (202, "Engineering", "primary_crafting"),
    (182, "Herbalism", "primary_gathering"), (165, "Leatherworking", "primary_crafting"),
    (186, "Mining", "primary_gathering"), (393, "Skinning", "primary_gathering"),
    (197, "Tailoring", "primary_crafting"), (185, "Cooking", "secondary"),
    (129, "First Aid", "secondary"), (356, "Fishing", "secondary"),
)
PROFESSION_MAX_SKILL = 300   # verified cap (several guides); some recipes list skill > 300


def retry_while_paused(conn, fn, *, max_s: float = 1800.0, sleep=None):
    """Run `fn()` (one statement, no transaction of the caller's open); on "database is locked"
    while this process's Compact pauses background work, roll back and try again until the pause
    ends (up to `max_s`). Other lock errors are raised as before."""
    import sqlite3
    import time
    from ..writer import WRITER
    sleep = sleep or time.sleep
    t0 = time.monotonic()
    while True:
        try:
            return fn()
        except sqlite3.OperationalError as e:
            m = str(e).lower()
            if (not ("locked" in m or "busy" in m) or WRITER.paused() is None or WRITER.is_pauser()
                    or time.monotonic() - t0 > max_s):
                raise
            if conn.in_transaction:
                conn.rollback()
            WRITER.wait_unpaused(timeout=60.0)
            sleep(0.2)


def fetch_dicts(conn, sql: str, params: tuple = ()) -> list[dict]:
    """Rows as dicts, ~30% faster than [dict(sqlite3.Row)] on big results (perf, 2026-12): plain tuples zipped
    with the column names. A result with a repeated column name keeps sqlite3.Row's answer (the first column of
    that name) by falling back to it. Timed as a whole, rows read included, for the slow-query log (db/health.py)."""
    t = _perf()
    cur = conn.cursor()
    cur.row_factory = None
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description or ()]
    if len(set(cols)) != len(cols):
        cur.close()
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    rows = cur.fetchall()
    ms = (_perf() - t) * 1000
    if ms >= _health.slow_ms():
        _health.note(sql, ms)
    return [dict(zip(cols, r)) for r in rows]


class AppRepoMixin:
    conn: Any

    # ── generic ─────────────────────────────────────────────────────────────
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return fetch_dicts(self.conn, sql, tuple(params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(r) if r else None

    def seed_professions(self) -> None:
        self.conn.executemany(
            "INSERT OR IGNORE INTO profession (profession_id, name, kind, max_skill) VALUES (?,?,?,?)",
            [(i, n, k, PROFESSION_MAX_SKILL) for i, n, k in PROFESSIONS])
        self.conn.commit()

    def profession_id(self, name: str) -> int | None:
        gen = refcache.generation(self)                 # reference data, cached until the database changes (C1)
        hit = refcache.get(gen, "profession_id", name)
        if hit is not refcache.MISSING:
            return hit
        r = self.one("SELECT profession_id FROM profession WHERE lower(name)=lower(?)", (name,))
        pid = r["profession_id"] if r else None
        refcache.put(gen, "profession_id", name, pid)
        return pid

    # ── settings ────────────────────────────────────────────────────────────
    def get_setting(self, key: str, default: Any = None) -> Any:
        r = self.one("SELECT value FROM user_setting WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value: Any) -> None:
        """One setting, committed. Outside a transaction of the caller's, a "database is locked" while
        Compact runs (writer.pause_background) is retried until it ends (GB-023: worker status writes
        used to fail behind a 2-minute VACUUM)."""
        sql = ("INSERT INTO user_setting (key, value) VALUES (?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        args = (key, json.dumps(value))
        if self.conn.in_transaction:
            self.conn.execute(sql, args)
            self.conn.commit()
            return
        retry_while_paused(self.conn, lambda: self.conn.execute(sql, args))
        self.conn.commit()

    # ── items ───────────────────────────────────────────────────────────────
    def upsert_item(self, item_id: int, *, source: str, updated_at: int, name: str | None = None,
                    quality: int | None = None, item_level: int | None = None,
                    required_level: int | None = None, vendor_sell: int | None = None,
                    stackable: int | None = None, verification: str = "unverified",
                    class_id: int | None = None, subclass_id: int | None = None) -> None:
        """Merge: a non-null incoming field overwrites; nulls never erase known values. From the same
        source, an older observation (updated_at) only fills gaps: an older SavedVariables file imported
        after a newer one can't roll the row back (GI-032). The name is stored as plain text, WoW markup
        removed (GI-112: every source's names arrive here)."""
        name = clean_name(name)
        newer = "(excluded.updated_at >= item.updated_at OR excluded.source <> item.source)"
        sets = ",\n                 ".join(
            f"{c}=CASE WHEN {newer} THEN COALESCE(excluded.{c}, item.{c}) ELSE COALESCE(item.{c}, excluded.{c}) END"
            for c in ("name", "quality", "item_level", "required_level", "vendor_sell", "stackable", "class_id",
                      "subclass_id"))
        self.conn.execute(
            f"""INSERT INTO item (item_id, name, quality, item_level, required_level, vendor_sell, stackable,
                 source, verification, updated_at, class_id, subclass_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(item_id) DO UPDATE SET
                 {sets},
                 source=CASE WHEN {newer} THEN excluded.source ELSE item.source END,
                 verification=CASE WHEN {newer} THEN excluded.verification ELSE item.verification END,
                 updated_at=CASE WHEN {newer} THEN excluded.updated_at ELSE item.updated_at END""",
            (item_id, name, quality, item_level, required_level, vendor_sell, stackable, source, verification, updated_at,
             class_id, subclass_id))

    def items(self, ids: Iterable[int]) -> dict[int, dict]:
        ids = list({int(i) for i in ids})
        memo = self.__dict__.get("_items_memo")         # a loop over many items (market/prefetch.py)
        out: dict[int, dict] = {}
        ask = ids if memo is None else [i for i in ids if i not in memo]
        if memo is not None and ask:                    # the scope's other items too, in the same queries
            ask = list(dict.fromkeys(ask + [i for i in self.__dict__.get("_items_want", ()) if i not in memo]))
        gen = refcache.generation(self) if ask else None   # item rows, cached until the database changes (C1)
        for i in range(0, len(ask), 500):
            chunk = ask[i:i + 500]
            got: dict[int, dict | None] = {}
            need = []
            for x in chunk:
                hit = refcache.get(gen, "item", x)
                if hit is refcache.MISSING:
                    need.append(x)
                else:
                    got[x] = hit
            if need:
                fresh = {r["item_id"]: r for r in self.query(
                    f"SELECT * FROM item WHERE item_id IN ({','.join('?' * len(need))})", need)}
                refcache.put_many(gen, "item", {x: (dict(fresh[x]) if x in fresh else None) for x in need})
                got.update({x: fresh.get(x) for x in need})
            # as one query per chunk gave them: by id within the chunk, each caller its own dicts
            for x in sorted(k for k, v in got.items() if v is not None):
                out[x] = dict(got[x])  # type: ignore[arg-type]
        if memo is None:
            return out
        for i in ask:
            memo[i] = out.get(i)
        # each caller gets its own rows, in the order the query gives them (by id)
        return {i: dict(memo[i]) for i in sorted(ids) if memo[i] is not None}

    # ── characters ──────────────────────────────────────────────────────────
    def upsert_character(self, name: str, region: str, *, faction: str | None = None, cls: str | None = None,
                         race: str | None = None, level: int | None = None, home_market_id: str | None = None,
                         guid: str | None = None, realm: str | None = None) -> int:
        """One row per game character (GI-030). Matched by GUID first, then by name + region + realm;
        a row recorded before realms were kept (realm '') is claimed by the first character of that
        name that arrives with its GUID/realm, so existing ids (and their history) stay."""
        realm = (realm or "").strip()[:64]
        guid = (guid or "").strip()[:64] or None
        row = self.one("SELECT character_id, guid, realm FROM character WHERE guid=?", (guid,)) if guid else None
        if row is None:
            row = self.one("SELECT character_id, guid, realm FROM character WHERE name=? AND region=? AND realm=?",
                           (name, region, realm))
            if row is not None and guid and row["guid"] and row["guid"] != guid:
                row = None                                   # same name and realm, another character (re-created)
        if row is None and (guid or realm):
            row = self.one("SELECT character_id, guid, realm FROM character WHERE name=? AND region=? AND realm='' "
                           "AND guid IS NULL", (name, region))
        if row is None:
            if guid:
                # a deleted and re-created character keeps its name: a new row (the old one keeps its history)
                taken = self.one("SELECT 1 FROM character WHERE name=? AND region=? AND realm=?", (name, region, realm))
                if taken:
                    realm_key = f"{realm}#{guid[-8:]}" if realm else f"#{guid[-8:]}"
                    realm = realm_key[:64]
            cur = self.conn.execute(
                "INSERT INTO character (name, region, faction, class, race, level, home_market_id, guid, realm) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (name, region, faction, cls, race, level, home_market_id, guid, realm))
            self.conn.commit()
            return cur.lastrowid
        cid = row["character_id"]
        self.conn.execute(
            """UPDATE character SET faction=COALESCE(?, faction), class=COALESCE(?, class), race=COALESCE(?, race),
                 level=COALESCE(?, level), home_market_id=COALESCE(?, home_market_id), guid=COALESCE(guid, ?)
               WHERE character_id=?""", (faction, cls, race, level, home_market_id, guid, cid))
        # a renamed character (same GUID) / the realm of a row from before realms: only where no other row has it
        self.conn.execute("UPDATE OR IGNORE character SET name=? WHERE character_id=?", (name, cid))
        if realm and not row["realm"]:
            self.conn.execute("UPDATE OR IGNORE character SET realm=? WHERE character_id=?", (realm, cid))
        self.conn.commit()
        return cid

    def characters(self) -> list[dict]:
        return self.query("SELECT * FROM character ORDER BY name")

    def set_profession(self, character_id: int, profession_id: int, skill: int, max_skill: int, observed_at: int) -> None:
        self.conn.execute(
            """INSERT INTO character_profession VALUES (?,?,?,?,?) ON CONFLICT(character_id, profession_id)
               DO UPDATE SET skill=excluded.skill, max_skill=excluded.max_skill, observed_at=excluded.observed_at
               WHERE excluded.observed_at >= character_profession.observed_at""",
            (character_id, profession_id, skill, max_skill, observed_at))

    def character_professions(self, character_id: int) -> list[dict]:
        return self.query("""SELECT p.name, p.profession_id, p.kind, cp.skill, cp.max_skill, cp.observed_at
                             FROM character_profession cp JOIN profession p USING (profession_id)
                             WHERE cp.character_id=? ORDER BY p.kind, p.name""", (character_id,))

    def set_known_recipes(self, character_id: int, recipe_ids: Iterable[int], observed_at: int) -> None:
        self.conn.executemany(
            """INSERT INTO character_recipe VALUES (?,?,?) ON CONFLICT(character_id, recipe_id)
               DO UPDATE SET observed_at=MAX(observed_at, excluded.observed_at)""",
            [(character_id, int(r), observed_at) for r in recipe_ids])

    def known_recipe_ids(self, character_id: int | None = None) -> set[int]:
        q = "SELECT DISTINCT recipe_id FROM character_recipe" + (" WHERE character_id=?" if character_id else "")
        return {r["recipe_id"] for r in self.query(q, (character_id,) if character_id else ())}

    def replace_inventory(self, character_id: int, location: str, items: dict[int, int], observed_at: int) -> None:
        self.conn.executemany("INSERT OR REPLACE INTO inventory_snapshot VALUES (?,?,?,?,?)",
                              [(character_id, location, i, q, observed_at) for i, q in items.items() if q > 0])

    def latest_inventory(self, character_id: int) -> list[dict]:
        return self.query(
            """SELECT s.location, s.item_id, s.quantity, s.observed_at FROM inventory_snapshot s
               JOIN (SELECT location, MAX(observed_at) t FROM inventory_snapshot WHERE character_id=? GROUP BY location) m
                 ON s.location=m.location AND s.observed_at=m.t
               WHERE s.character_id=? ORDER BY s.location, s.item_id""", (character_id, character_id))

    # ── recipes ─────────────────────────────────────────────────────────────
    def upsert_recipe(self, *, recipe_id: int, name: str, profession_id: int, reagents: list[tuple[int, int]],
                      outputs: list[tuple[int, int, int]], source: str, verification: str,
                      required_skill: int | None = None, game_build: str | None = None,
                      skill_colors: tuple[int | None, int | None, int | None, int | None] | None = None,
                      learned_from: str | None = None) -> None:
        o, y, g, gr = skill_colors or (None, None, None, None)
        self.conn.execute(
            """INSERT INTO recipe (recipe_id, name, profession_id, required_skill, skill_orange, skill_yellow,
                 skill_green, skill_grey, learned_from, source, verification, game_build)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(recipe_id) DO UPDATE SET name=excluded.name, profession_id=excluded.profession_id,
                 required_skill=COALESCE(excluded.required_skill, recipe.required_skill),
                 skill_orange=COALESCE(excluded.skill_orange, recipe.skill_orange),
                 skill_yellow=COALESCE(excluded.skill_yellow, recipe.skill_yellow),
                 skill_green=COALESCE(excluded.skill_green, recipe.skill_green),
                 skill_grey=COALESCE(excluded.skill_grey, recipe.skill_grey),
                 learned_from=COALESCE(excluded.learned_from, recipe.learned_from),
                 source=excluded.source, verification=excluded.verification, game_build=excluded.game_build""",
            (recipe_id, name, profession_id, required_skill, o, y, g, gr, learned_from, source, verification, game_build))
        self.conn.execute("DELETE FROM recipe_reagent WHERE recipe_id=?", (recipe_id,))
        self.conn.execute("DELETE FROM recipe_output WHERE recipe_id=?", (recipe_id,))
        self.conn.executemany("INSERT INTO recipe_reagent VALUES (?,?,?)", [(recipe_id, i, q) for i, q in reagents])
        self.conn.executemany("INSERT INTO recipe_output (recipe_id, item_id, qty_min, qty_max) VALUES (?,?,?,?)",
                              [(recipe_id, i, a, b) for i, a, b in outputs])

    def recipes(self, profession_id: int | None = None) -> list:
        gen = refcache.generation(self)                 # cached until the database changes (C1)
        hit = refcache.get(gen, "recipes", profession_id)
        if hit is not refcache.MISSING:
            return list(hit)
        result = self._recipes(profession_id)
        refcache.put(gen, "recipes", profession_id, tuple(result))
        return result

    def _recipes(self, profession_id: int | None = None) -> list:
        from ..models import Output, Reagent, Recipe
        rows = self.query("SELECT r.*, p.name AS profession FROM recipe r JOIN profession p USING (profession_id)"
                          + (" WHERE r.profession_id=?" if profession_id else "") + " ORDER BY r.recipe_id",
                          (profession_id,) if profession_id else ())
        reag: dict[int, list] = {}
        outs: dict[int, list] = {}
        for r in self.query("SELECT * FROM recipe_reagent"):
            reag.setdefault(r["recipe_id"], []).append(Reagent(r["item_id"], r["quantity"]))
        for r in self.query("SELECT * FROM recipe_output"):
            outs.setdefault(r["recipe_id"], []).append(Output(r["item_id"], r["qty_min"], r["qty_max"], r["qty_expected"]))
        result = []
        for r in rows:
            if r["recipe_id"] not in outs:
                continue  # enchants without an item output can't be priced on the AH
            result.append(Recipe(r["recipe_id"], r["name"], r["profession"], tuple(reag.get(r["recipe_id"], [])),
                                 tuple(outs[r["recipe_id"]]), r["required_skill"], r["source"], r["verification"]))
        return result

    # ── vendors ─────────────────────────────────────────────────────────────
    def add_vendor_price(self, npc_id: int, vendor_name: str, item_id: int, price: int, unit_qty: int,
                         limited: bool, observed_at: int, source: str, zone: str | None = None) -> None:
        self.conn.execute("INSERT OR IGNORE INTO vendor (npc_id, name, zone, source) VALUES (?,?,?,?)",
                          (npc_id, vendor_name, zone, source))
        self.conn.execute("INSERT OR IGNORE INTO vendor_price VALUES (?,?,?,?,?,?,?)",
                          (npc_id, item_id, price, unit_qty, int(limited), observed_at, source))

    def vendor_buy_prices(self) -> dict[int, tuple[int, str, int]]:
        """Cheapest *unlimited* vendor price per unit, latest observation per vendor/item (cached until the
        database changes, C1)."""
        gen = refcache.generation(self)
        hit = refcache.get(gen, "vendor_buy_prices", None)
        if hit is not refcache.MISSING:
            return dict(hit)
        best = self._vendor_buy_prices()
        refcache.put(gen, "vendor_buy_prices", None, dict(best))
        return best

    def _vendor_buy_prices(self) -> dict[int, tuple[int, str, int]]:
        rows = self.query(
            """SELECT vp.item_id, vp.price, vp.unit_qty, vp.source, vp.observed_at FROM vendor_price vp
               JOIN (SELECT npc_id, item_id, MAX(observed_at) t FROM vendor_price GROUP BY npc_id, item_id) m
                 ON vp.npc_id=m.npc_id AND vp.item_id=m.item_id AND vp.observed_at=m.t
               WHERE vp.limited=0 AND vp.price>0""")       # 0c = tokens/currency, not free (GI-044)
        best: dict[int, tuple[int, str, int]] = {}
        for r in rows:
            per = -(-r["price"] // max(1, r["unit_qty"]))
            if r["item_id"] not in best or per < best[r["item_id"]][0]:
                best[r["item_id"]] = (per, r["source"], r["observed_at"])
        return best

    # ── diagnostics ─────────────────────────────────────────────────────────
    def set_diagnostic(self, character_id: int | None, check: str, ok: bool, detail: str | None,
                       build: str | None, observed_at: int) -> None:
        self.conn.execute("INSERT OR REPLACE INTO addon_diagnostic VALUES (?,?,?,?,?,?)",
                          (character_id, check, int(ok), detail, build, observed_at))
