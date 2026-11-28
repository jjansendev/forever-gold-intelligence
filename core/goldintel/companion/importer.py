"""Import a GoldIntel SavedVariables export (schema v1) into the platform database.

Idempotent: re-importing the same file changes nothing (scan batches are hashed, money events
carry (character, seq, t) refs, sessions carry their addon id). Every row keeps source 'addon'.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..db.repository import SQLiteRepository, now_ms
from ..ingest.service import IngestService
from ..ledger import ledger
from ..markets import canonical_market
from .svparser import as_list, parse_saved_variables

log = logging.getLogger("goldintel.companion")
SUPPORTED_SCHEMA = 1
TIME_LEFT = {1: "SHORT", 2: "MEDIUM", 3: "LONG", 4: "VERY_LONG"}


@dataclass
class ImportReport:
    characters: int = 0
    items: int = 0
    recipes: int = 0
    vendors: int = 0
    scans_imported: int = 0
    scans_skipped: int = 0
    scan_rows: int = 0
    scan_rows_rejected: int = 0
    transactions: dict = field(default_factory=lambda: {"inserted": 0, "duplicate": 0, "linked": 0})
    sessions: int = 0
    mail: int = 0
    positions: int = 0
    drop_rates: int = 0
    deposits: int = 0                                         # learned AH deposits (addon 0.10.8+)
    item_stats: int = 0                                       # in-game item stats per variant (GoldIntelDB.itemStats)
    batch_ids: list[int] = field(default_factory=list)       # new scan batches (for scoped rollups)
    warnings: list[str] = field(default_factory=list)


def _ms(sec) -> int:
    return int(float(sec) * 1000)


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def parse_scan_row(row: str):
    """'itemID,count,buyoutTotal,minBid,quality,level,itemString[,n]' -> dict (raises ValueError).
    n (addon 0.10.8+, scans marked merged=1): how many identical listings this row stands for;
    absent = 1 (older scans wrote one row per listing). itemStrings use ':' so never hold a comma."""
    parts = row.split(",", 6)
    if len(parts) < 4:
        raise ValueError("too few fields")
    times = 1
    if len(parts) > 6 and "," in parts[6]:
        parts[6], n = parts[6].rsplit(",", 1)
        times = int(n)
        if times <= 0:
            raise ValueError("bad listing count")
    item_id, count, buyout, min_bid = (int(p) for p in parts[:4])
    quality = _int(parts[4]) if len(parts) > 4 and parts[4] else None
    level = _int(parts[5]) if len(parts) > 5 and parts[5] else None
    item_string = parts[6] if len(parts) > 6 else ""
    variant = None
    if item_string.startswith("item:"):
        f = item_string.split(":")
        # item:itemID:enchant:gem1:gem2:gem3:gem4:suffixID:...  random suffix => distinct variant
        if len(f) > 7 and f[7] not in ("", "0"):
            variant = f"sfx:{f[7]}"
    return {"item_id": item_id, "count": count, "buyout": buyout, "min_bid": min_bid,
            "quality": quality, "level": level, "variant": variant, "times": times}


def import_export(repo: SQLiteRepository, data: bytes, *, default_ruleset: str | None = None,
                  default_region: str = "us") -> ImportReport:
    rep = ImportReport()
    sv = parse_saved_variables(data)
    db = sv.get("GoldIntelDB")
    if not isinstance(db, dict):
        raise ValueError("file does not contain GoldIntelDB")
    schema = _int(db.get("schema"))
    if schema != SUPPORTED_SCHEMA:
        raise ValueError(f"unsupported export schema {schema!r} (supported: {SUPPORTED_SCHEMA})")
    ruleset = default_ruleset or repo.get_setting("ruleset", "pvp")
    t_import = now_ms()

    # ── item catalogue (live client data => confirmed) ──────────────────────
    for iid, e in (db.get("items") or {}).items():
        if not isinstance(e, dict) or _int(iid) is None:
            continue
        repo.upsert_item(int(iid), name=e.get("name"), quality=_int(e.get("q")), item_level=_int(e.get("ilvl")),
                         required_level=_int(e.get("req")), vendor_sell=_int(e.get("sell")),
                         stackable=_int(e.get("stack")), source="addon", verification="confirmed",
                         class_id=_int(e.get("cls")), subclass_id=_int(e.get("sub")),
                         updated_at=_ms(e.get("t") or time.time()))
        rep.items += 1

    # ── characters ─────────────────────────────────────────────────────────
    char_ids: dict[str, int] = {}
    for key, c in (db.get("characters") or {}).items():
        if not isinstance(c, dict) or not isinstance(c.get("info"), dict):
            continue
        info = c["info"]
        region = (info.get("region") or default_region).lower()
        faction = (info.get("faction") or "").lower() or None
        home = canonical_market(region, ruleset, faction) if faction in ("alliance", "horde") else None
        if home and repo.get_market(home.market_id) is None:
            repo.upsert_market(home)
        name = info.get("name") or str(key)
        if info.get("nameSuffix"):
            name = f"{name} {info['nameSuffix']}"
        cid = repo.upsert_character(name, region, faction=faction, cls=info.get("class"), race=info.get("race"),
                                    level=_int(info.get("level")), home_market_id=home.market_id if home else None)
        char_ids[str(key)] = cid
        rep.characters += 1
        _import_character(repo, cid, c, rep, region, ruleset, faction)
        _import_gear(repo, cid, c, rep)
        _import_mail(repo, cid, c, region, ruleset, rep)

    # ── item stats the game reported per variant (Gear.lua), for Upgrades for you; older saves have none ──
    if isinstance(db.get("itemStats"), dict) and db["itemStats"]:
        from ..gear import itemstats
        rep.item_stats = itemstats.import_saved(repo, db["itemStats"], ms=_ms)
        if rep.item_stats:
            try:
                itemstats.log_check(repo)
            except Exception:                                   # the check is a report, never an import failure
                log.exception("item stats check failed")

    # ── AH deposits the addon learned (quotes at the AH, at posting, and what you were charged) ──
    if db.get("deposits"):
        from ..market.deposits import import_saved

        def _dep_market(house):
            if house not in ("alliance", "horde", "neutral"):
                return None
            m = canonical_market(default_region, ruleset, house)
            if repo.get_market(m.market_id) is None:
                repo.upsert_market(m)
            return m.market_id
        rep.deposits = import_saved(repo, db.get("deposits"), _dep_market)

    # ── vendors ────────────────────────────────────────────────────────────
    for npc, v in (db.get("vendors") or {}).items():
        if not isinstance(v, dict) or _int(npc) is None:
            continue
        ts = _ms(v.get("t") or 0)
        for iid, row in (v.get("items") or {}).items():
            row = as_list(row)
            if len(row) >= 2 and _int(iid) and _int(row[0]) is not None:
                repo.add_vendor_price(int(npc), v.get("name") or f"npc {npc}", int(iid), int(row[0]),
                                      max(1, _int(row[1], 1)), bool(_int(row[2], 0)) if len(row) > 2 else False,
                                      ts, "addon", zone=v.get("zone"))
        rep.vendors += 1

    # ── world positions (where you looted nodes/mobs) and map names ────────
    for mid, name in (db.get("maps") or {}).items():
        if _int(mid) is not None and isinstance(name, str) and name:
            repo.conn.execute("INSERT INTO map_name VALUES (?,?,?) ON CONFLICT(map_id) DO UPDATE SET name=excluded.name",
                              (int(mid), name[:120], "addon"))
    for p in (db.get("positions") or {}).values():
        if not isinstance(p, dict) or p.get("k") not in ("npc", "object"):
            continue
        try:
            x, y = float(p["x"]), float(p["y"])
            if not (0 <= x <= 100 and 0 <= y <= 100):
                continue
            repo.conn.execute("INSERT OR IGNORE INTO world_position VALUES (?,?,?,?,?,?,?,?,?)",
                              (p["k"], int(p["id"]), p.get("name"), int(p["map"]), x, y, _int(p.get("lv")), "addon",
                               _ms(p.get("t") or 0)))
            rep.positions += 1
        except (KeyError, TypeError, ValueError):
            continue
    # items added to the cart in game (right-click > Add to cart): into the app's cart once
    adds = db.get("cartAdd")
    if isinstance(adds, (list, dict)):
        cart = repo.get_setting("cart") or []
        have = {c.get("k") for c in cart}
        for a in as_list(adds):
            if not isinstance(a, dict):
                continue
            k, iid, q, mx, at = str(a.get("k") or "")[:24], _int(a.get("id")), _int(a.get("q")), _int(a.get("max")), a.get("at")
            if not k or k in have or not iid or not q or q <= 0 or not mx or mx <= 0 or at not in ("neutral", "alliance", "horde"):
                continue
            name = (repo.items([iid]).get(iid) or {}).get("name") or ""
            cart.append({"k": k, "id": iid, "q": min(q, 10_000), "max": mx, "from": at, "to": "", "sell": 0,
                         "name": name[:80], "group": "item", "why": "added in game"})
            have.add(k)
        repo.set_setting("cart", cart[:100])
    # cart purchases the addon counted (per cart entry key; cumulative)
    cb = db.get("cartBought")
    if isinstance(cb, dict):
        keep = {str(k)[:24]: _int(v) for k, v in cb.items() if _int(v) is not None and _int(v) >= 0}
        if keep:
            cur = repo.get_setting("cart.bought") or {}
            cur.update({k: max(v, int(cur.get(k) or 0)) for k, v in keep.items()})
            live = {c["k"] for c in (repo.get_setting("cart") or [])}
            repo.set_setting("cart.bought", {k: v for k, v in cur.items() if k in live})
    # mob levels you saw (target / mouseover): cumulative min-max per mob
    for nid, e in (db.get("npcLevels") or {}).items():
        lo, hi = _int((e or {}).get("lo")) if isinstance(e, dict) else None, _int((e or {}).get("hi")) if isinstance(e, dict) else None
        if _int(nid) is None or not lo or not hi or lo <= 0 or hi < lo or hi > 200:
            continue
        repo.conn.execute(
            """INSERT INTO npc_level VALUES (?,?,?,?,?,'addon') ON CONFLICT(npc_id) DO UPDATE SET
               name=COALESCE(excluded.name, npc_level.name), level_min=MIN(npc_level.level_min, excluded.level_min),
               level_max=MAX(npc_level.level_max, excluded.level_max), observed_at=MAX(npc_level.observed_at, excluded.observed_at)""",
            (int(nid), e.get("n"), lo, hi, _ms(e.get("t") or 0)))
    # profession trainers: what each teaches, the skill/level it needs and its cost
    for prof, book in (db.get("trainers") or {}).items():
        if not isinstance(book, dict):
            continue
        for name, e in book.items():
            if not isinstance(e, dict) or not name:
                continue
            repo.conn.execute(
                "INSERT OR REPLACE INTO trainer_service VALUES (?,?,?,?,?,?)",
                (str(prof), str(name), _int(e.get("s")), _int(e.get("c")), _int(e.get("l")), _ms(e.get("t") or time.time())))
    # your own drop data (cumulative totals in the export, so each import replaces the previous one)
    for key, e in (db.get("drops") or {}).items():
        kind, _, ref = str(key).partition(":")
        w = _int((e or {}).get("w")) if isinstance(e, dict) else None
        if kind not in ("npc", "object") or not ref.isdigit() or not w or w <= 0:
            continue
        col = "npc_id" if kind == "npc" else "object_id"
        cw, c = _int(e.get("cw")), _int(e.get("c"))
        if kind == "npc" and cw and cw > 0 and c is not None and c >= 0:
            repo.conn.execute(
                "INSERT OR REPLACE INTO npc_coin VALUES (?,?,?,'addon:your-loot')", (int(ref), cw, c))
        repo.conn.execute(f"DELETE FROM loot_table_entry WHERE {col}=? AND source='addon:your-loot'", (int(ref),))
        for iid, it in (e.get("items") or {}).items():
            d, q = _int((it or {}).get("d")), _int((it or {}).get("q"))
            if _int(iid) is None or not d or d <= 0 or q is None:
                continue
            repo.conn.execute(
                f"""INSERT INTO loot_table_entry ({col}, item_id, drop_rate, sample_size, source, verification, avg_quantity)
                    VALUES (?,?,?,?,?,?,?)""",
                (int(ref), int(iid), min(1.0, d / w), w, "addon:your-loot", "observed", round(q / d, 3)))
            rep.drop_rates += 1
    repo.commit()

    # ── AH scans ───────────────────────────────────────────────────────────
    ing = IngestService(repo)
    for sc in as_list(db.get("scans")):
        if not isinstance(sc, dict):
            continue
        _import_scan(repo, ing, sc, ruleset, default_region, char_ids, rep)

    # ── farming sessions ───────────────────────────────────────────────────
    for s in as_list(db.get("sessions")):
        if not isinstance(s, dict) or not s.get("id") or not s.get("endT"):
            continue
        cid = char_ids.get(str(s.get("char")))
        cur = repo.conn.execute(
            """INSERT OR IGNORE INTO farming_session (character_id, started_at, ended_at, start_money, end_money,
                 consumables_cost, zone, external_ref, source, notes) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (cid, _ms(s["startT"]), _ms(s["endT"]), _int(s.get("startMoney")), _int(s.get("endMoney")), 0,
             s.get("zone"), str(s["id"]), "addon",
             json.dumps({"lootCopper": _int(s.get("lootCopper"), 0), "otherCopper": _int(s.get("otherCopper"), 0),
                         "resumed": bool(s.get("resumedT"))})))
        if cur.rowcount:
            sid = cur.lastrowid
            repo.conn.executemany("INSERT INTO farming_session_item VALUES (?,?,?)",
                                  [(sid, int(i), int(q)) for i, q in (s.get("items") or {}).items()
                                   if _int(i) and _int(q, 0) > 0])
            rep.sessions += 1

    # ── diagnostics ────────────────────────────────────────────────────────
    d = db.get("diagnostics") or {}
    for check, r in (d.get("results") or {}).items():
        if isinstance(r, dict):
            detail = r.get("missing") or None
            if r.get("optional"):
                detail = "optional fallback" + (f" (absent: {detail})" if detail else "")
            repo.set_diagnostic(None, str(check), bool(r.get("ok")), detail, d.get("clientBuild"), _ms(d.get("t") or 0))
    if db.get("errors"):
        rep.warnings.append(f"addon recorded {len(as_list(db['errors']))} runtime error(s); see /gi in game")
    repo.commit()
    ledger.mark_transfers(repo)
    try:                                  # your auctions -> mail outcomes -> measured demand weights / share
        from ..market.calibration import refresh as calibrate
        calibrate(repo, now_ms())
    except Exception as e:  # noqa: BLE001 - calibration must never fail an import
        rep.warnings.append(f"demand calibration skipped: {e}")
    repo.set_setting("last_addon_import", {"at": t_import, "report": rep.__dict__})
    # Everything in this file is now stored here: tell the addon (via GoldIntelData.lua) it may drop
    # records up to this save, which keeps its SavedVariables small and WoW's loading fast.
    key, saved = db.get("accountKey"), _int(db.get("savedAt"))
    if isinstance(key, str) and 0 < len(key) <= 40 and saved:
        ack = repo.get_setting("sv_ack", {}) or {}
        ack[key] = max(saved, int(ack.get(key) or 0))
        repo.set_setting("sv_ack", ack)
        repo.commit()
    try:                                  # bags, recipes, mail and trackers feed the pages too
        from ..services import bump_settings_epoch
        bump_settings_epoch()
    except Exception:  # noqa: BLE001
        pass
    return rep


def _import_character(repo: SQLiteRepository, cid: int, c: dict, rep: ImportReport, region: str = "us",
                      ruleset: str = "pvp", faction: str | None = None) -> None:
    money = c.get("money")
    if isinstance(money, dict) and _int(money.get("copper")) is not None:
        repo.conn.execute("INSERT OR IGNORE INTO gold_snapshot VALUES (?,?,?,?)",
                          (cid, _ms(money.get("t") or 0), int(money["copper"]), "addon"))
    for name, p in (c.get("professions") or {}).items():
        if not isinstance(p, dict):
            continue
        pid = repo.profession_id(str(name))
        if pid is None and p.get("parent"):
            pid = repo.profession_id(str(p["parent"]))       # e.g. an expansion sub-line of a profession
        if pid is None:
            rep.warnings.append(f"unknown profession name {name!r} (non-English client?)")
            continue
        sl = _int(p.get("skillLine"))
        if sl is not None and sl != pid:
            repo.add_quality_issue("profession_id_mismatch", f"{name}: client skillLine {sl} vs classic id {pid}")
        repo.set_profession(cid, pid, _int(p.get("skill"), 0), _int(p.get("max"), 0), _ms(p.get("t") or 0))
    prof_skill = {r["name"]: r["skill"] for r in repo.character_professions(cid)}
    known = []
    for rid, r in (c.get("recipes") or {}).items():
        rid = _int(rid)
        if rid is None or not isinstance(r, dict):
            continue
        known.append(rid)
        pid = repo.profession_id(r.get("prof") or "")
        if pid is None and r.get("profParent"):
            pid = repo.profession_id(str(r["profParent"]))     # e.g. an expansion sub-line name
        out = _int(r.get("out"))
        if pid is None:
            rep.warnings.append(f"recipe {rid}: profession unknown; stored as known but not priced")
            continue
        reagents = [(int(a[0]), int(a[1])) for a in map(as_list, as_list(r.get("reagents")))
                    if len(a) >= 2 and _int(a[0]) and _int(a[1], 0) > 0]
        outputs = [(out, max(1, _int(r.get("qmin"), 1)), max(1, _int(r.get("qmax"), 1)))] if out else []
        if outputs and outputs[0][2] < outputs[0][1]:
            outputs = [(out, outputs[0][1], outputs[0][1])]
        repo.upsert_recipe(recipe_id=rid, name=r.get("name") or f"recipe {rid}", profession_id=pid,
                           reagents=reagents, outputs=outputs, source="addon:GetRecipeSchematic",
                           verification="confirmed")
        if prof_skill and (r.get("prof") or "") not in prof_skill and _int(r.get("profFix")) != 2:
            # older addon versions took the profession from the open window, which could lag
            repo.add_quality_issue("recipe_profession_suspect",
                                   f"recipe {rid} {r.get('name')!r} labelled {r.get('prof')!r}, which this character "
                                   "doesn't have; update the addon to 0.5.3+ and log in to fix")
        rep.recipes += 1
        diff = _int(r.get("diff"))
        skill = prof_skill.get(r.get("prof") or "")
        if diff is not None and skill is not None:
            repo.conn.execute("INSERT OR REPLACE INTO recipe_difficulty_obs VALUES (?,?,?,?,?)",
                              (cid, rid, skill, diff, _ms(r.get("t") or 0)))
    repo.set_known_recipes(cid, known, now_ms())
    # crafts (Craft Tracker): a batch keeps its first time; its count grows with Create All
    for cr in as_list(c.get("crafts")):
        if not isinstance(cr, dict):
            continue
        rid, t, n = _int(cr.get("r")), _int(cr.get("t")), _int(cr.get("n"))
        if not rid or not t or not n or n <= 0:
            continue
        repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?) ON CONFLICT(fingerprint) DO UPDATE SET "
                          "crafts=MAX(crafts, excluded.crafts)", (cid, rid, n, _ms(t), f"{cid}|{rid}|{t}"))
    inv = c.get("inventory") or {}
    for loc in ("bags", "bank", "auctions"):
        snap = inv.get(loc)
        if isinstance(snap, dict) and isinstance(snap.get("items"), dict):
            items = {int(i): int(q) for i, q in snap["items"].items() if _int(i) and _int(q, 0) > 0}
            if not items:          # e.g. all your auctions sold: the location is empty now
                repo.conn.execute("DELETE FROM inventory_snapshot WHERE character_id=? AND location=?", (cid, loc))
            repo.replace_inventory(cid, loc, items, _ms(snap.get("t") or 0))
    owned = c.get("owned") or {}
    if isinstance(owned, dict) and owned:
        faction = (faction or "").lower()
        for house, snap in owned.items():
            if house not in ("n", "f") or not isinstance(snap, dict):
                continue
            mk = None
            try:
                mk = canonical_market(region, ruleset, "neutral" if house == "n" else faction).market_id \
                    if house == "n" or faction in ("alliance", "horde") else None
            except ValueError:
                mk = None
            repo.conn.execute("DELETE FROM own_auction WHERE character_id=? AND house=?", (cid, house))
            for line in as_list(snap.get("list")):
                p_ = [_int(x) for x in str(line).split(",")]
                if len(p_) < 5 or not p_[0] or not p_[1]:
                    continue
                repo.conn.execute("INSERT INTO own_auction VALUES (?,?,?,?,?,?,?,?,?,?)",
                                  (cid, house, mk, p_[5] if len(p_) > 5 else None, p_[0], p_[1], p_[2] or 0,
                                   p_[3] or 0, p_[4], _ms(snap.get("t") or 0)))
            from ..market.calibration import track_owned
            track_owned(repo, cid, house, _ms(snap.get("t") or 0), now_ms())   # kept for demand calibration
    for ev in as_list(c.get("moneyLog")):
        if not isinstance(ev, dict) or not _int(ev.get("delta")):
            continue
        cat, conf = ledger.addon_category(str(ev.get("ctx") or "unknown"), int(ev["delta"]))
        res = ledger.record(repo, ledger.TxIn(cid, _ms(ev.get("t") or 0), int(ev["delta"]), cat, "addon",
                                              f"{cid}:{ev.get('seq')}:{ev.get('t')}", conf))
        rep.transactions[res] += 1
        if _int(ev.get("bal")) is not None:
            repo.conn.execute("INSERT OR IGNORE INTO gold_snapshot VALUES (?,?,?,?)",
                              (cid, _ms(ev.get("t") or 0), int(ev["bal"]), "addon"))


def parse_item_link(link: str) -> dict:
    """An item link or item string -> id, enchant, random suffix and bonus ids (whatever it carries).
    item:itemID:enchant:gem1:gem2:gem3:gem4:suffixID:uniqueID:linkLevel:spec:modifiersMask:context:numBonus:bonus1..."""
    out = {"item_id": None, "enchant_id": None, "suffix_id": None, "bonus_ids": []}
    i = (link or "").find("item:")
    if i < 0:
        return out
    s = link[i + 5:]
    end = len(s)
    for ch in ("|", "[", " "):
        j = s.find(ch)
        if j >= 0:
            end = min(end, j)
    f = s[:end].split(":")
    out["item_id"] = _int(f[0])
    if len(f) > 1 and _int(f[1]):
        out["enchant_id"] = _int(f[1])
    if len(f) > 6 and _int(f[6]):
        out["suffix_id"] = _int(f[6])
    n = _int(f[12]) if len(f) > 12 else None
    if n and n > 0:
        out["bonus_ids"] = [b for b in (_int(x) for x in f[13:13 + n]) if b]
    return out


def _import_gear(repo: SQLiteRepository, cid: int, c: dict, rep: ImportReport) -> None:
    """Equipped items per slot and talent points per tree (addon Gear.lua), for Upgrades for you.
    Each is replaced only by a newer snapshot."""
    g = c.get("gear")
    if isinstance(g, dict) and _int(g.get("t")):
        t = _ms(g["t"])
        have = repo.one("SELECT MAX(observed_at) t FROM character_gear WHERE character_id=?", (cid,))
        if not have or have["t"] is None or t > have["t"]:
            repo.conn.execute("DELETE FROM character_gear WHERE character_id=?", (cid,))
            for it in as_list(g.get("items")):
                if not isinstance(it, dict):
                    continue
                slot, iid = _int(it.get("s")), _int(it.get("id"))
                if not slot or not iid or not 0 <= slot <= 19:
                    continue
                link = it.get("link") if isinstance(it.get("link"), str) else None
                p = parse_item_link(link or "")
                stats = it.get("stats") if isinstance(it.get("stats"), dict) else None
                stats = {str(k): float(v) for k, v in (stats or {}).items() if isinstance(v, (int, float))} or None
                repo.conn.execute("INSERT OR REPLACE INTO character_gear VALUES (?,?,?,?,?,?,?,?,?)",
                                  (cid, slot, iid, link, p["enchant_id"], p["suffix_id"],
                                   json.dumps(p["bonus_ids"]) if p["bonus_ids"] else None,
                                   json.dumps(stats, sort_keys=True) if stats else None, t))
            lvl = _int(g.get("level"))
            if lvl:
                repo.conn.execute("UPDATE character SET level=? WHERE character_id=? AND (level IS NULL OR level<?)",
                                  (lvl, cid, lvl))
    tl = c.get("talents")
    if isinstance(tl, dict) and _int(tl.get("t")):
        t = _ms(tl["t"])
        have = repo.one("SELECT MAX(observed_at) t FROM character_talents WHERE character_id=?", (cid,))
        if not have or have["t"] is None or t > have["t"]:
            repo.conn.execute("DELETE FROM character_talents WHERE character_id=?", (cid,))
            for tab in as_list(tl.get("tabs")):
                if isinstance(tab, dict) and _int(tab.get("i")):
                    repo.conn.execute("INSERT OR REPLACE INTO character_talents VALUES (?,?,?,?,?,?)",
                                      (cid, _int(tab["i"]), tab.get("name") if isinstance(tab.get("name"), str) else None,
                                       _int(tab.get("points")), str(tl.get("via") or "") or None, t))


def _mail_market(house: str | None, region: str, ruleset: str) -> str | None:
    h = (house or "").lower()
    if not h:
        return None
    faction = "horde" if "horde" in h else "alliance" if "alliance" in h else "neutral"
    return canonical_market(region, ruleset, faction).market_id


def _import_mail(repo: SQLiteRepository, cid: int, c: dict, region: str, ruleset: str, rep: ImportReport) -> None:
    """Sales, purchases and expired/cancelled auctions the addon read from the mailbox (0.7.0+)."""
    by_name = None
    for list_name, kind_of in (("sales", lambda r: "sale"), ("purchases", lambda r: "purchase"),
                               ("returns", lambda r: "cancelled" if r.get("why") == "cancelled" else "expired")):
        for r in as_list(c.get(list_name)):
            if not isinstance(r, dict) or _int(r.get("t")) is None:
                continue
            kind = kind_of(r)
            qty = max(1, _int(r.get("qty"), 1))
            item_id = _int(r.get("id"))
            if item_id is None and r.get("name"):
                if by_name is None:
                    by_name = {x["name"]: x["item_id"] for x in repo.query("SELECT item_id, name FROM item WHERE name IS NOT NULL")}
                item_id = by_name.get(str(r["name"]))
            amount = _int(r.get("gross")) if kind == "sale" else _int(r.get("paid")) if kind == "purchase" else None
            fp = f"{cid}|{kind}|{r.get('name')}|{qty}|{amount or 0}|{int(r['t']) // 600}"
            cur = repo.conn.execute(
                "INSERT OR IGNORE INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,"
                " gross, cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, kind, _ms(r["t"]), _mail_market(r.get("house"), region, ruleset), item_id, r.get("name"), qty,
                 amount, _int(r.get("cut")), _int(r.get("deposit")), _int(r.get("net")),
                 r.get("buyer") or r.get("seller"), fp))
            rep.mail += cur.rowcount


def _import_scan(repo, ing: IngestService, sc: dict, ruleset: str, default_region: str,
                 char_ids: dict, rep: ImportReport) -> None:
    status = sc.get("status")
    if status not in ("complete", "partial"):
        rep.scans_skipped += 1
        rep.warnings.append(f"scan {sc.get('id')}: status {status!r}, not imported")
        return
    faction = "neutral" if sc.get("neutral") else (sc.get("faction") or "").lower()
    if faction not in ("alliance", "horde", "neutral"):
        rep.scans_skipped += 1
        rep.warnings.append(f"scan {sc.get('id')}: unknown faction")
        return
    m = canonical_market(default_region, ruleset, faction)
    if repo.get_market(m.market_id) is None:
        repo.upsert_market(m)
    observations = []
    rejected = 0
    for idx, row in enumerate(as_list(sc.get("entries"))):
        try:
            r = parse_scan_row(str(row))
        except ValueError:
            rejected += 1
            continue
        if r["count"] <= 0:
            rejected += 1
            continue
        unit = r["buyout"] // r["count"] if r["buyout"] > 0 else None
        # a merged row stands for `times` identical listings: expand it back to one observation each,
        # so the database holds exactly what an unmerged scan gave (refs stay unique per listing)
        for k in range(r["times"]):
            observations.append({"item_id": r["item_id"], "variant": r["variant"], "quantity": r["count"],
                                 "unit_buyout": unit, "bid": r["min_bid"] or None, "item_level": r["level"],
                                 "auction_ref": f"gi:{sc.get('id')}:{idx}" + (f":{k}" if k else "")})
    payload = json.dumps({"observed_at": _ms(sc.get("t") or 0), "complete": status == "complete",
                          "observations": observations}, sort_keys=True).encode()
    res = ing.import_bytes("addon", payload, parser="json", market_id=m.market_id, scope="all",
                           note=f"addon scan {sc.get('id')} ({sc.get('subzone') or sc.get('zone')})"
                                + (f"; neutral house (detected by {sc.get('houseBy') or 'town'})" if faction == "neutral" else ""))
    if res.duplicate_batch:
        rep.scans_skipped += 1
        return
    rep.scans_imported += 1
    if res.batch_id:
        rep.batch_ids.append(res.batch_id)
    rep.scan_rows += res.accepted
    rep.scan_rows_rejected += res.rejected + rejected


def push_export(url: str, token: str, data: bytes, http=None) -> dict:
    """Send a SavedVariables export to a hosted Gold Intel server (HTTPS + bearer token)."""
    from ..sources.http import HttpClient
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1") and not url.startswith("http://localhost"):
        raise ValueError("remote URL must use https://")
    http = http or HttpClient(timeout=300, retries=2)
    return http.request("POST", url.rstrip("/") + "/api/import/savedvariables", body=data,
                        headers={"Authorization": f"Bearer {token}",
                                 "Content-Type": "application/octet-stream"}).json()


def watch(repo_path: str, sv_path: str, interval_s: float = 5.0, once: bool = False,
          remote: str | None = None, token: str | None = None) -> None:
    """Poll the SavedVariables file and import whenever WoW rewrites it (logout or /reload).
    With `remote`, the file is pushed to a hosted server instead of a local database."""
    last = None
    warned = False
    while True:
        try:
            st = os.stat(sv_path)
            sig = (st.st_mtime_ns, st.st_size)
            if sig != last:
                time.sleep(1.0)                      # let WoW finish writing
                data = Path(sv_path).read_bytes()
                if remote:
                    log.info("pushed to %s: %s", remote, push_export(remote, token or "", data))
                else:
                    repo = SQLiteRepository(repo_path)
                    try:
                        from ..services import Services
                        rep = import_export(repo, data)
                        Services(repo).refresh_rollups(batch_ids=rep.batch_ids)     # daily aggregates for new scans
                        log.info("imported %s: %s", sv_path, rep)
                    finally:
                        repo.close()
                last = sig
        except FileNotFoundError:
            if not warned:
                log.warning("waiting for %s (written when you log out or /reload)", sv_path)
                warned = True
        if once:
            return
        time.sleep(interval_s)
