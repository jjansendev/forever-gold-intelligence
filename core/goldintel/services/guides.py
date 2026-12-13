"""Services: gold-making guides and their sources (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

import json
import re

from ..fees import cut_rate
from ..market.analysis import analyse_item

from ._common import ServicesPart


class GuidesMixin(ServicesPart):
    # ── gold guides ─────────────────────────────────────────────────────────
    def guides(self, market_id: str | None, *, category: str | None = None, state: str | None = None,
               level: int | None = None, q: str = "", include_hidden: bool = False) -> dict:
        from ..guides.service import load_library
        if not self.repo.one("SELECT 1 FROM guide WHERE origin='curated' LIMIT 1"):
            import sqlite3
            try:
                load_library(self.repo)
            except sqlite3.OperationalError as e:      # a read-only connection (the MCP server): list what is there
                if "readonly" not in str(e) and "read-only" not in str(e):
                    raise
                self.repo.conn.rollback()
        cond, params = ["1=1"], []
        if category:
            cond.append("g.category=?"); params.append(category)
        if state:
            cond.append("g.user_state=?"); params.append(state)
        elif not include_hidden:
            cond.append("g.user_state!='hidden'")
        if level is not None:
            cond.append("(g.level_min IS NULL OR g.level_min<=?) AND (g.level_max IS NULL OR g.level_max>=?)")
            params += [level, level]
        if q:
            cond.append("(g.title LIKE ? OR g.summary LIKE ? OR s.name LIKE ?)"); params += [f"%{q}%"] * 3
        rows = self.repo.query(
            f"""SELECT g.*, s.name creator, s.platform FROM guide g LEFT JOIN guide_source s USING (source_key)
                WHERE {' AND '.join(cond)} ORDER BY g.published_at IS NULL, g.published_at DESC, g.added_at DESC LIMIT 300""", params)
        for r in rows:
            r["details"] = json.loads(r.pop("details_json") or "{}")
        sources = self.repo.query("SELECT * FROM guide_source ORDER BY follow DESC, name")
        cats = [r["category"] for r in self.repo.query("SELECT DISTINCT category FROM guide WHERE category IS NOT NULL")]
        return {"guides": rows, "sources": sources, "categories": sorted(cats),
                "feed": self.repo.get_setting("guides.feed"), "about": self.repo.get_setting("guides.library_about"),
                "market": market_id}

    def guide_check(self, market_id: str | None, guide_id: str) -> dict:
        """Check a guide against YOUR data: its items' prices now, its zones on the routes map, your own
        sessions there, and for vendor-flip guides the vendor items that currently beat the AH."""
        g = self.repo.one("SELECT * FROM guide WHERE guide_id=?", (guide_id,))
        if not g:
            raise ValueError("unknown guide")
        d = json.loads(g["details_json"] or "{}")
        ht = self.house_type(market_id) if market_id else "faction"
        cut = cut_rate(ht)
        items = []
        for name in d.get("items") or []:
            r = self.repo.one("SELECT item_id, name, quality, vendor_sell FROM item WHERE lower(name)=lower(?)", (name,))
            if not r:
                items.append({"name": name, "found": False}); continue
            a = analyse_item(self.repo, self.h, market_id, str(r["item_id"]), self.clock(), r["name"]) if market_id else None
            items.append({"name": r["name"], "found": True, "item_id": r["item_id"], "quality": r["quality"],
                          "vendor_sell": r["vendor_sell"],
                          "market_value": a.market_value if a else None, "live": a.live if a else False,
                          "median_30d": a.hist_median_30d if a else None, "trend_7d": a.trends.get("7d") if a else None,
                          "observed_at": a.observed_at if a else None,
                          "demand_per_day": a.demand.get("units_per_day") if a else None,
                          **(_xs(a.demand) if a else {}),
                          "net_after_cut": int((a.market_value or a.hist_median_30d) * (1 - cut))
                          if a and (a.market_value or a.hist_median_30d) else None})
        zones = []
        for z in d.get("zones") or []:
            m = self.repo.one("SELECT map_id, name FROM map_name WHERE lower(name)=lower(?)", (z,))
            sess = self.repo.query("SELECT session_id FROM farming_session WHERE lower(zone)=lower(?) AND ended_at IS NOT NULL",
                                   (z,))
            zones.append({"name": z, "map_id": m["map_id"] if m else None, "your_sessions": len(sess)})
        observed = None
        zone_names = {z.lower() for z in d.get("zones") or []}
        if zone_names and market_id:
            mine = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "").lower() in zone_names]
            if mine:
                gph = sorted(x["gph_net_estimated"] for x in mine)
                observed = {"sessions": len(mine), "median_gph": round(gph[len(gph) // 2])}
        out = {"guide_id": guide_id, "items": items, "zones": zones, "your_result": observed,
               "claimed_gph": g["claimed_gph"], "claim_note": g["claim_note"], "user_gph": g["user_gph"],
               "cut_rate": cut, "market": market_id}
        if d.get("check") == "vendor_flips" and market_id:
            out["vendor_flips"] = self.vendor_flips(market_id)
        from ..market.demand import add_credits
        vf: dict = out["vendor_flips"] if isinstance(out.get("vendor_flips"), dict) else {}
        return add_credits(out, items, vf.get("vendor_to_ah"))

    def set_guide_state(self, guide_id: str, *, state: str | None = None, notes: str | None = None,
                        user_gph: int | None = None, status: str | None = None) -> dict:
        if not self.repo.one("SELECT 1 FROM guide WHERE guide_id=?", (guide_id,)):
            raise ValueError("unknown guide")
        if state is not None:
            if state not in ("new", "saved", "tried", "hidden"):
                raise ValueError("state must be new|saved|tried|hidden")
            self.repo.conn.execute("UPDATE guide SET user_state=? WHERE guide_id=?", (state, guide_id))
        if notes is not None:
            self.repo.conn.execute("UPDATE guide SET user_notes=? WHERE guide_id=?", (notes[:4000], guide_id))
        if user_gph is not None:
            self.repo.conn.execute("UPDATE guide SET user_gph=? WHERE guide_id=?", (max(0, int(user_gph)), guide_id))
        if status is not None:
            if status not in ("active", "caution", "exploit_banned", "nerfed", "unreviewed"):
                raise ValueError("bad status")
            self.repo.conn.execute("UPDATE guide SET status=? WHERE guide_id=?", (status, guide_id))
        self.repo.commit()
        return self.repo.one("SELECT guide_id, user_state, user_notes, user_gph, status FROM guide WHERE guide_id=?",
                             (guide_id,))

    def add_guide_link(self, url: str, title: str | None, category: str | None) -> dict:
        from ..guides.service import guess_category, video_id
        url = url.strip()
        if not re.match(r"^https://", url):
            raise ValueError("link must start with https://")
        vid = video_id(url)
        # GB-180 / SVC-005: the id was a slug cut to [8:90] (2 host characters lost, the rest past 90 ignored,
        # '_' == '-'), so page 2 of a forum thread collided with page 1 and INSERT OR IGNORE dropped it while
        # the call returned page 1 as if saved. Now: a readable slug plus a hash of the whole URL.
        import hashlib
        slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^https://(www\.)?", "", url.lower())).strip("-")[:60]
        gid = f"yt:{vid}" if vid else f"web:{slug}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"
        old = self.repo.one("SELECT * FROM guide WHERE guide_id=? OR (url=? AND origin='user')", (gid, url))
        if old is not None:
            # already in the library (yours, or a curated guide with this video): say so, and save it if it isn't
            if old["user_state"] in (None, "new"):
                self.repo.conn.execute("UPDATE guide SET user_state='saved' WHERE guide_id=?", (old["guide_id"],))
                self.repo.commit()
            return {**(self.repo.one("SELECT * FROM guide WHERE guide_id=?", (old["guide_id"],)) or {}), "already": True}
        title = (title or "").strip() or url
        self.repo.conn.execute(
            """INSERT INTO guide (guide_id, kind, title, url, category, status, details_json, origin, added_at,
                                  user_state) VALUES (?,?,?,?,?,'unreviewed','{}','user',?,'saved')""",
            (gid, "video" if vid else "article", title[:300], url, category or guess_category(title), self.clock()))
        self.repo.commit()
        return {**(self.repo.one("SELECT * FROM guide WHERE guide_id=?", (gid,)) or {}), "already": False}

    def follow_guide_source(self, source_key: str, follow: bool) -> None:
        self.repo.conn.execute("UPDATE guide_source SET follow=? WHERE source_key=?", (1 if follow else 0, source_key))


def _xs(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)
