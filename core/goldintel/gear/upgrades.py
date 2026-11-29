"""Upgrades for you: items on the AH right now that beat what a character wears, for its class and
build, ranked by upgrade per gold, with the discount against the item's typical price.

Basis of every number:
- current gear: the addon (GetInventoryItemLink per slot; GetItemStats for the exact link);
- item stats, per row with its source (stats_source): first the stats the game itself reported for that
  exact variant (addon GetItemStats cache -> item_link_stats, gear/itemstats.py: "in game"), then
  Forever's client data (recipes.json.gz from the data repo -> catalog_item: "game files"); a random-
  suffix listing ("of the Bear") the addon hasn't seen yet isn't scored ("stats vary — not seen in game
  yet"). Items the client files lack are scored from the game's stats alone;
- build: the talent tree with the most points (addon), else the class's usual leveling build;
- weights: community default weights per class and spec (rules.DEFAULT_WEIGHTS) or yours (settings);
- price: the cheapest buyout in the newest full scan of the house (12 h at most); typical price: the
  30-day median of the item's daily market value at that house (price_daily); discount = 1 - price/typical.
Anything unknown is left out and counted in `excluded`, never filled in.
"""
from __future__ import annotations

import json
from statistics import median

from ..market.history import NEWEST_SCAN_MAX_MS, epoch_day
from . import itemstats, rules

SETTING = "upgrades.weights"          # {"WARRIOR:Arms": {stat: weight}}
MAX_PER_SLOT = 15


# ── item stats ─────────────────────────────────────────────────────────────────────────────────
def catalog_rows(repo, ids) -> dict[int, dict]:
    ids = sorted({int(i) for i in ids})
    out: dict[int, dict] = {}
    for j in range(0, len(ids), 500):
        chunk = ids[j:j + 500]
        for r in repo.query(f"""SELECT k.item_id, COALESCE(i.name, k.name) name, COALESCE(k.quality, i.quality) quality,
                                       COALESCE(k.item_level, i.item_level) item_level, k.class_id, k.subclass_id,
                                       k.inv_type, k.allow_class, COALESCE(k.req_level, i.required_level) req_level,
                                       k.armor, k.stats, k.dmg_min, k.dmg_max, k.speed_ms, k.random_stats
                                FROM catalog_item k LEFT JOIN item i ON i.item_id=k.item_id
                                WHERE k.item_id IN ({','.join('?' * len(chunk))})""", chunk):
            out[r["item_id"]] = dict(r)
    return out


def profile(cat: dict | None, *, variant: bool = False, ingame: dict | None = None) -> dict:
    """An item's stats for scoring. variant: the link/listing carries a random suffix or bonus ids.
    -> {known, vary, stats, dps, basis}."""
    base = equip = None
    if cat and cat.get("stats"):
        try:
            d = json.loads(cat["stats"])
            base, equip = d.get("base"), d.get("equip") or {}
        except (TypeError, ValueError):
            base = None
    dps = rules.weapon_dps(cat or {})
    armor = (cat or {}).get("armor")
    if variant:
        if ingame:
            st = {}
            for k, v in ingame.items():
                key = rules.ingame_key(k, v)
                st[key] = st.get(key, 0) + v
            ig_dps = st.pop("weapon_dps", None)
            if "armor" not in st and armor:
                st["armor"] = armor
            return {"known": True, "vary": False, "stats": st, "dps": dps or ig_dps,
                    "basis": "in game: the stats of your exact item (GetItemStats)"}
        return {"known": False, "vary": True, "stats": {}, "dps": dps, "basis": "stats vary by suffix"}
    if base is None:
        if ingame:
            return profile(cat, variant=True, ingame=ingame)
        return {"known": False, "vary": False, "stats": {}, "dps": dps,
                "basis": "no stats for this item in your item database"}
    st = dict(base)
    for k, v in (equip or {}).items():
        st[k] = st.get(k, 0) + v
    if armor:
        st["armor"] = armor
    return {"known": True, "vary": False, "stats": st, "dps": dps,
            "basis": "Forever client data" + (" (incl. equip effects)" if equip else "")}


def slot_kind(slot: int, cat: dict | None) -> str:
    if slot == 18:
        return "ranged"
    if slot == 16:
        return "melee"
    if slot == 17:
        return "off_hand" if (cat or {}).get("class_id") == rules.WEAPON else "armor"
    return "armor"


# ── typical price ──────────────────────────────────────────────────────────────────────────────
def family(item_key: str) -> tuple[str, str | None]:
    """AH item keys that are the same item to a buyer: (exact key, key prefix or None).
    Forever's Blizzard data: 'id' and 'id|bz:;28=N' (a modifier only) are the plain item;
    'id|bz:<bonus ids>;...' is one random suffix."""
    base, _, var = item_key.partition("|")
    if not var or var.startswith("bz:;"):
        return base, f"{base}|bz:;"
    if var.startswith("bz:"):
        return f"{base}|{var.split(';', 1)[0]};", f"{base}|{var.split(';', 1)[0]};"
    return item_key, None


def has_suffix(item_key: str) -> bool:
    _, _, var = item_key.partition("|")
    return bool(var) and not var.startswith("bz:;")


def typical_price(svc, market_id: str, item_key: str, today: int) -> dict:
    exact, prefix = family(item_key)
    # two index lookups (primary key market, item_key, day): an OR made SQLite scan the house's history
    q = "SELECT day, market_value v FROM price_daily WHERE market_id=? AND item_key=? AND day>? AND market_value>0"
    args = [market_id, exact, today - 30]
    if prefix and prefix != exact:
        q += (" UNION ALL SELECT day, market_value v FROM price_daily WHERE market_id=? AND item_key>=? AND item_key<?"
              " AND day>? AND market_value>0")
        args += [market_id, prefix, prefix + "~", today - 30]
    elif prefix:
        q = ("SELECT day, market_value v FROM price_daily WHERE market_id=? AND item_key>=? AND item_key<? AND day>?"
             " AND market_value>0")
        args = [market_id, prefix, prefix + "~", today - 30]
    rows = svc.repo.query(q, args)
    if rows:
        by_day: dict[int, list[int]] = {}
        for r in rows:
            by_day.setdefault(r["day"], []).append(r["v"])
        daily = [median(v) for v in by_day.values()]
        return {"value": round(median(daily)), "days": len(daily),
                "basis": f"30-day median of daily market value at this house ({len(daily)} days)"}
    s = svc.h.summary(market_id, exact, today) if exact.isdigit() else {}
    if s.get("median_30d"):
        return {"value": int(s["median_30d"]), "days": s.get("days_of_history"),
                "basis": "30-day median (incl. auctionhouse.fyi history)"}
    return {"value": None, "days": 0, "basis": "no price history at this house"}


# ── weights ────────────────────────────────────────────────────────────────────────────────────
def weights_for(repo, cls: str, spec: str | None) -> tuple[dict, str]:
    mine = (repo.get_setting(SETTING) or {}).get(f"{cls}:{spec}")
    if isinstance(mine, dict) and mine:
        return {k: float(v) for k, v in mine.items()}, "yours"
    return dict(rules.DEFAULT_WEIGHTS.get(cls, {}).get(spec) or {}), "default"


def save_weights(repo, cls: str, spec: str, weights: dict | None) -> dict:
    if cls not in rules.TREES or spec not in rules.TREES[cls]:
        raise ValueError("unknown class or spec")
    allw = dict(repo.get_setting(SETTING) or {})
    if weights is None:
        allw.pop(f"{cls}:{spec}", None)
    else:
        clean = {}
        for k, v in weights.items():
            if not isinstance(k, str) or len(k) > 24:
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if -1000 <= f <= 1000 and f == f:
                clean[k] = f
        allw[f"{cls}:{spec}"] = clean
    repo.set_setting(SETTING, allw)
    repo.commit()
    return {"saved": weights is not None, "key": f"{cls}:{spec}"}


# ── the page ───────────────────────────────────────────────────────────────────────────────────
def _newest_scan(svc, market_id: str, now: int):
    scans = svc.repo.query("""SELECT scope, MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1
                              AND status='ok' AND source!='ahfyi' AND scope IN ('all','items')
                              AND observed_at BETWEEN ? AND ? GROUP BY scope""",
                           (market_id, now - NEWEST_SCAN_MAX_MS, now))
    if not scans:
        return None, []
    newest = max(scans, key=lambda x: x["t"])
    ids = [r["batch_id"] for r in svc.repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND scope=? AND observed_at=? AND complete=1",
        (market_id, newest["scope"], newest["t"]))]
    return newest["t"], ids


def _diff(a: dict, b: dict) -> dict:
    out = {}
    for k in set(a) | set(b):
        d = round((a.get(k) or 0) - (b.get(k) or 0), 2)
        if d:
            out[k] = d
    return out


def upgrades(svc, character_id: int | None, market_id: str | None, *, neutral: bool = False,
             slot: str | None = None, max_price: int | None = None, discount_only: bool = False,
             level_ahead: int = 0, limit: int = 300) -> dict:
    repo, now = svc.repo, svc.clock()
    chars = repo.query("SELECT * FROM character ORDER BY name")
    if not chars:
        return {"characters": [], "note": "No characters yet: install the addon and log in once (then /reload)."}
    pick = next((c for c in chars if c["character_id"] == character_id), None)
    if pick is None:
        with_gear = {r["character_id"] for r in repo.query("SELECT DISTINCT character_id FROM character_gear")}
        pick = next((c for c in chars if c["character_id"] in with_gear), chars[0])
    ch = dict(pick)
    char_list = [{"character_id": c["character_id"], "name": c["name"], "class": c["class"], "level": c["level"]}
                 for c in chars]
    if not market_id:          # the character's own faction house, else the house with the most data
        home = ch.get("home_market_id")
        market_id = home if home and repo.get_market(home) else svc.default_market()
    cls, level = (ch.get("class") or "").upper(), int(ch.get("level") or 0)
    talents = [dict(r) for r in repo.query("SELECT tab, name, points, via, observed_at FROM character_talents "
                                           "WHERE character_id=? ORDER BY tab", (ch["character_id"],))]
    spec = rules.spec_of(cls, talents) if cls in rules.TREES else {"spec": None, "basis": "class unknown"}
    weights, wsrc = weights_for(repo, cls, spec.get("spec"))
    out = {"characters": char_list,
           "character": {"character_id": ch["character_id"], "name": ch["name"], "class": cls, "level": level,
                         "race": ch.get("race"), "faction": ch.get("faction"), "spec": spec.get("spec"),
                         "spec_basis": spec.get("basis"), "talents": talents,
                         "talents_at": max((t["observed_at"] for t in talents), default=None)},
           "weights": weights, "weights_source": wsrc, "weights_label": rules.WEIGHTS_LABEL,
           "default_weights": rules.DEFAULT_WEIGHTS.get(cls, {}).get(spec.get("spec")) or {},
           "specs": list(rules.TREES.get(cls, ())), "stat_labels": rules.STAT_LABEL,
           "gear": [], "rows": [], "vary": [], "excluded": {}, "markets": [], "notes": []}
    if cls not in rules.TREES:
        # same shape as a full answer, so the page can render it (GI-054: `basis` was missing)
        out["note"] = "This character's class isn't known yet: log in with the addon once."
        out["notes"].append(out["note"])
        out.update({"basis": [], "counts": {"shown": 0, "upgrades": 0, "excluded": 0}, "stats_check": None,
                    "gear_at": None})
        return out
    excluded: dict[str, int] = {}

    def skip(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    # ── what you wear ──
    worn_rows = [dict(r) for r in repo.query("SELECT * FROM character_gear WHERE character_id=? ORDER BY slot",
                                             (ch["character_id"],))]
    out["gear_at"] = max((r["observed_at"] for r in worn_rows), default=None)
    gear_has_stats = repo.one("SELECT 1 FROM catalog_item WHERE inv_type IS NOT NULL AND stats IS NOT NULL LIMIT 1")
    if not gear_has_stats:
        out["notes"].append("Item stats aren't in your item database yet: the app downloads them with the recipe "
                            "database from the data repo once it has been rebuilt with gear stats "
                            "(Settings → Shared data). Until then nothing can be scored.")
    cat = catalog_rows(repo, [r["item_id"] for r in worn_rows])
    worn_ig = itemstats.rows_for_items(repo, [r["item_id"] for r in worn_rows]) if worn_rows else {}
    names = svc.names([str(r["item_id"]) for r in worn_rows]) if worn_rows else {}
    worn: dict[int, dict] = {}
    for r in worn_rows:
        if r["slot"] in (4, 19, 0):           # shirt, tabard, ammo: no stats worth comparing
            continue
        c = cat.get(r["item_id"])
        variant = bool(r["suffix_id"] or r["bonus_ids"])
        ig = json.loads(r["stats"]) if r["stats"] else None
        ig_row = worn_ig.get(itemstats.key_from_link(r["link"]) if r["link"] else itemstats.make_key(r["item_id"]))
        if ig_row and (variant or not (c or {}).get("random_stats")):
            p = itemstats.ingame_profile(ig_row, c)            # the game's stats for this exact item (cache)
        else:
            p = profile(c, variant=variant, ingame=ig)
            p["source"] = (itemstats.SOURCE_GAME if p["basis"].startswith("in game") else
                           itemstats.SOURCE_FILES if p["known"] else None)
        kind = slot_kind(r["slot"], c)
        sc = rules.score(p["stats"], weights, dps=p["dps"], slot_kind=kind) if p["known"] else None
        e = {"slot": r["slot"], "slot_name": rules.SLOT_NAME.get(r["slot"]), "item_id": r["item_id"],
             "name": names.get(str(r["item_id"])) or (c or {}).get("name"), "quality": (c or {}).get("quality"),
             "inv_type": (c or {}).get("inv_type"), "subclass_id": (c or {}).get("subclass_id"),
             "class_id": (c or {}).get("class_id"), "link": r["link"], "suffix": variant,
             "known": p["known"], "basis": p["basis"], "stats_source": p.get("source"), "stats": p["stats"], "dps": p["dps"],
             "score": sc["score"] if sc else None, "unscored": sc["unscored"] if sc else [], "kind": kind}
        worn[r["slot"]] = e
        out["gear"].append(e)
    if not worn_rows:
        out["notes"].append("No gear recorded for this character yet: update the addon, log in with this "
                            "character (or /reload), then import your saved data. Every slot counts as empty until then.")
    trained = {e["subclass_id"] for e in worn.values() if e.get("class_id") == rules.WEAPON}
    mh = worn.get(16)
    wields_2h = bool(mh and mh.get("inv_type") == 17)
    dual = rules.can_dual_wield(cls, level)

    def current(slot_no: int) -> dict:
        e = worn.get(slot_no)
        if e is None:
            return {"slot": slot_no, "empty": True, "score": 0.0, "stats": {}, "dps": None, "known": True}
        return e

    # ── markets ──
    markets = [market_id] if market_id else []
    if neutral and market_id:
        pairs = [b for a, b in svc.house_pairs(market_id) if a == market_id and repo.get_market(b)]
        if pairs:
            markets.append(pairs[0])
        else:
            out["notes"].append("No Neutral house is paired with this market, so only this house is shown.")
    today = epoch_day(now)
    rows, vary = [], []
    for m in markets:
        mk = repo.get_market(m)
        scan_at, ids = _newest_scan(svc, m, now)
        out["markets"].append({"market_id": m, "house": mk.faction if mk else None,
                               "name": (mk.note or m) if mk else m, "scan_at": scan_at})
        if not ids:
            out["notes"].append(f"{(mk.note or m) if mk else m}: no full scan in the last 12 hours, so no current "
                                "listings (scan it with the addon, or wait for Blizzard data).")
            continue
        q = ",".join("?" * len(ids))
        listings = repo.query(
            f"""SELECT o.item_key, o.item_id, o.unit_buyout, o.quantity, o.observed_at FROM auction_observation o
                JOIN catalog_item k ON k.item_id=o.item_id
                WHERE o.batch_id IN ({q}) AND o.unit_buyout > 0 AND k.class_id IN (2,4) AND k.inv_type IS NOT NULL""", ids)
        # items Forever's client files lack, but whose stats the game showed the addon (item_link_stats)
        listings = list(listings) + list(repo.query(
            f"""SELECT o.item_key, o.item_id, o.unit_buyout, o.quantity, o.observed_at FROM auction_observation o
                WHERE o.batch_id IN ({q}) AND o.unit_buyout > 0
                  AND o.item_id IN (SELECT item_id FROM item_link_stats WHERE inv_type IS NOT NULL AND class_id IN (2,4))
                  AND o.item_id NOT IN (SELECT item_id FROM catalog_item WHERE class_id IN (2,4) AND inv_type IS NOT NULL)""",
            ids))
        fams: dict[str, dict] = {}
        for r in listings:
            fk = family(r["item_key"])[0]
            f = fams.setdefault(fk, {"item_id": r["item_id"], "key": r["item_key"], "cheapest": r["unit_buyout"],
                                     "units": 0, "at": r["observed_at"], "suffix": has_suffix(r["item_key"])})
            f["units"] += max(1, r["quantity"] or 1)
            if r["unit_buyout"] < f["cheapest"]:
                f["cheapest"], f["key"], f["at"] = r["unit_buyout"], r["item_key"], r["observed_at"]
        info = catalog_rows(repo, [f["item_id"] for f in fams.values()])
        ig_rows = itemstats.rows_for_items(repo, [f["item_id"] for f in fams.values()]) if fams else {}
        missing = {f["item_id"] for f in fams.values()} - {i for i, c in info.items() if c.get("inv_type") is not None}
        if missing:
            items = repo.items(sorted(missing))
            for row in ig_rows.values():
                if row["item_id"] in missing and row["item_id"] not in info:
                    it = items.get(row["item_id"])
                    sc = itemstats.synth_catalog(row, dict(it) if it else None)
                    if sc:
                        info[row["item_id"]] = sc
        names = svc.names([str(f["item_id"]) for f in fams.values()]) if fams else {}
        for fk, f in fams.items():
            c = info.get(f["item_id"])
            if not c or c.get("inv_type") not in rules.INV_GROUP:
                skip("not an equipment slot compared here")
                continue
            ok, why, flags = rules.usable(cls, level, c, level_ahead=level_ahead)
            if not ok:
                skip(why)
                continue
            if max_price and f["cheapest"] > max_price:
                skip("above your max price")
                continue
            group = rules.INV_GROUP[c["inv_type"]]
            name = names.get(str(f["item_id"])) or c.get("name")
            # stats: the game's own for this exact variant, else the client files, else unknown
            ig_row = ig_rows.get(itemstats.key_from_item_key(f["key"]) or "")
            if ig_row and (f["suffix"] or not c.get("random_stats")):
                p = itemstats.ingame_profile(ig_row, c)
            else:
                p = profile(c, variant=f["suffix"] or bool(c.get("from_game")))
                p["source"] = itemstats.SOURCE_FILES
            if c.get("from_game"):
                flags = flags + ["class restriction not checked (not in the game files)"]
            if p["vary"] or (c.get("random_stats") and not f["suffix"] and p["source"] != itemstats.SOURCE_GAME):
                skip("stats vary by suffix")
                if len(vary) < 60:
                    vary.append({"item_id": f["item_id"], "item_key": f["key"], "name": name, "quality": c.get("quality"),
                                 "slot_group": group, "price": f["cheapest"], "market_id": m,
                                 "house": mk.faction if mk else None, "req_level": c.get("req_level"),
                                 "stats_source": itemstats.SOURCE_VARY})
                continue
            if not p["known"]:
                skip("no stats in your item database")
                continue
            if c.get("class_id") == rules.WEAPON and c.get("subclass_id") not in trained:
                flags = flags + ["may need training"]
            # which slot it would go in, and what it replaces
            options = []
            if group == "two_hand":
                cur16, cur17 = current(16), current(17)
                if not (cur16["known"] and cur17["known"]):
                    skip("your current item's stats are unknown")
                    continue
                s_c = rules.score(p["stats"], weights, dps=p["dps"], slot_kind="melee")
                base = (cur16["score"] or 0) + (cur17["score"] or 0)
                note = "replaces main and off hand" if not cur17.get("empty") and not wields_2h else None
                options.append((16, s_c, base, cur16, note, cur17 if note else None))
            elif group in ("main_hand", "one_hand"):
                cur = current(16)
                if cur["known"]:
                    s_c = rules.score(p["stats"], weights, dps=p["dps"], slot_kind="melee")
                    options.append((16, s_c, cur["score"] or 0, cur,
                                    "replaces your two-hander (off hand stays empty)" if wields_2h else None, None))
                if group == "one_hand" and dual and not wields_2h:
                    cur = current(17)
                    if cur["known"]:
                        s_c = rules.score(p["stats"], weights, dps=p["dps"], slot_kind="off_hand")
                        options.append((17, s_c, cur["score"] or 0, cur, "in the off hand", None))
            elif group == "off_hand":
                if wields_2h:
                    skip("off hand while you wield a two-hander")
                    continue
                if c["inv_type"] == 22 and not dual:
                    skip("off-hand weapon: you can't dual wield (yet)")
                    continue
                cur = current(17)
                if cur["known"]:
                    s_c = rules.score(p["stats"], weights, dps=p["dps"], slot_kind=slot_kind(17, c))
                    options.append((17, s_c, cur["score"] or 0, cur, None, None))
            else:
                slots = rules.GROUP_SLOTS[group]
                cands = [current(s) for s in slots]
                known = [x for x in cands if x["known"]]
                if known:
                    weakest = min(known, key=lambda x: x["score"] or 0)
                    kind = "ranged" if group == "ranged" else "armor"
                    s_c = rules.score(p["stats"], weights, dps=p["dps"], slot_kind=kind)
                    note = (f"compared with your weaker {group}" if len(slots) == 2 and len(known) == 2 else
                            (f"your other {group}'s stats are unknown" if len(slots) == 2 else None))
                    options.append((weakest["slot"], s_c, weakest["score"] or 0, weakest, note, None))
            if not options:
                skip("your current item's stats are unknown")
                continue
            # every slot it could go in is its own row (a one-hander: main hand and, if you dual wield, off hand)
            added = 0
            for target, s_c, base, cur, note, also in sorted(options, key=lambda o: o[2] - o[1]["score"]):
                if not cur.get("empty") and cur.get("item_id") == f["item_id"] and not cur.get("suffix"):
                    continue
                gain = round(s_c["score"] - base, 2)
                if gain <= 0:
                    continue
                if slot and target not in rules.FILTER_SLOTS.get(slot, set()):
                    added = -1 if added == 0 else added
                    continue
                added = max(added, 0) + 1
                cur_stats = dict(cur.get("stats") or {})
                if also:
                    for k, v in (also.get("stats") or {}).items():
                        cur_stats[k] = cur_stats.get(k, 0) + v
                cand_stats = dict(p["stats"])
                if p["dps"]:
                    cand_stats["weapon_dps"] = p["dps"]
                if cur.get("dps"):
                    cur_stats["weapon_dps"] = cur_stats.get("weapon_dps", 0) + cur["dps"]
                rows.append({"item_id": f["item_id"], "item_key": f["key"], "name": name, "quality": c.get("quality"),
                             "item_level": c.get("item_level"), "req_level": c.get("req_level"),
                             "type": (rules.WEAPON_TYPES if c.get("class_id") == rules.WEAPON else rules.ARMOR_TYPES).get(c.get("subclass_id")),
                             "slot": target, "slot_name": rules.SLOT_NAME.get(target), "note": note,
                             "replaces": None if cur.get("empty") else {"item_id": cur.get("item_id"), "name": cur.get("name"),
                                                                         "score": cur.get("score")},
                             "replaces_also": {"item_id": also.get("item_id"), "name": also.get("name")} if also else None,
                             "score": s_c["score"], "current_score": round(base, 2), "gain": gain,
                             "parts": {k: list(v) for k, v in s_c["parts"].items()}, "unscored": s_c["unscored"],
                             "diff": _diff(cand_stats, cur_stats), "stats_basis": p["basis"], "stats_source": p["source"],
                             "stats_at": p.get("observed_at"),
                             "price": f["cheapest"], "units": f["units"], "market_id": m, "house": mk.faction if mk else None,
                             "observed_at": f["at"], "flags": flags})
            if added == 0:
                skip("not an upgrade")
            elif added < 0:
                skip("other slots (filter)")
    out["excluded"] = excluded
    out["vary"] = sorted(vary, key=lambda v: v["price"])
    # price context (only for what's shown): typical price, discount, listing age
    rows.sort(key=lambda r: -r["gain"] / max(1, r["price"]))
    per_slot: dict[int, int] = {}
    kept = []
    for r in rows:
        if per_slot.get(r["slot"], 0) >= MAX_PER_SLOT:
            continue
        t = typical_price(svc, r["market_id"], r["item_key"], today)
        r["typical"], r["typical_basis"], r["typical_days"] = t["value"], t["basis"], t["days"]
        r["discount"] = round(1 - r["price"] / t["value"], 4) if t["value"] else None
        # the "below typical price" filter runs BEFORE a row takes one of its slot's MAX_PER_SLOT places: rows
        # it removes used up the quota, so a slot could show none though discounted upgrades existed (GB-181)
        if discount_only and not (r["discount"] and r["discount"] > 0):
            excluded["not below its typical price"] = excluded.get("not below its typical price", 0) + 1
            continue
        per_slot[r["slot"]] = per_slot.get(r["slot"], 0) + 1
        r["per_gold"] = round(r["gain"] / (r["price"] / 10_000), 3)
        r["listing_age_h"] = svc.cheapest_listing_age_h(r["market_id"], r["item_key"], r["observed_at"])
        kept.append(r)
        if len(kept) >= limit:
            break
    out["rows"] = kept
    try:
        out["stats_check"] = itemstats.stats_check(repo)
    except Exception as e:                       # a report, never a reason the page fails
        out["stats_check"] = {"error": str(e)[:200]}
    out["counts"] = {"shown": len(kept), "upgrades": len(rows), "excluded": sum(excluded.values())}
    out["basis"] = ["Upgrade = weighted stats of the item − what you wear in that slot (rings and trinkets: the "
                    "weaker one; two-handers: main + off hand). Weapon DPS counts for melee (off hand at half) and, "
                    "for the ranged slot, ranged DPS.",
                    "Price = cheapest buyout in the newest full scan; typical = 30-day median of the item's daily "
                    "market value at that house; discount = 1 − price ÷ typical.",
                    "Upgrade per gold = upgrade points ÷ price in gold.",
                    "Weapon skills you've trained aren't recorded: other weapon types your class can use are "
                    "flagged 'may need training'. Unique-equip isn't checked."]
    return out
