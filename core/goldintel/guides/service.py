"""Gold guides: a curated library, a feed of new videos from followed YouTube channels, and a
'check it against your market' view for each guide.

What is stored about other people's work: title, link, creator, date, and either OUR OWN summary
(curated entries) or the first ~280 characters of the video description (feed entries, like an RSS
reader). Claims such as "100 gold/hour" are stored as the creator's claim, never as verified data.

Feed sources (no scraping of video content, no transcripts):
- YouTube channel RSS feeds (https://www.youtube.com/feeds/videos.xml?channel_id=UC...): no key needed.
  A channel is followed by pasting its URL or any of its video URLs; the channel id is read from the page.
- Optional YouTube Data API search (YOUTUBE_API_KEY) for new "WoW Forever gold" videos from anyone;
  their channels are listed as suggestions to follow.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from importlib import resources

from ..db.repository import SQLiteRepository, now_ms
from ..sources.http import HttpClient, HttpError

log = logging.getLogger("goldintel.guides")
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
SEARCH_QUERIES = ("wow forever gold", "wow forever gold farm", "wow forever auction house")
EXCERPT = 280
CHECK_EVERY_MS = 6 * 3_600_000

_GAME = re.compile(r"\bforever\b", re.I)
_GOLD = re.compile(r"\b(gold|g/h|gph|farm(s|ing)?|auction|flip(s|ping)?|profit|economy|money|rich|craft(ing)?|"
                   r"vendor|goldmak\w*|market)\b", re.I)
_VIDEO_ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/)([\w-]{11})")
_CHANNEL_ID = re.compile(r'"(?:channelId|externalId)":"(UC[\w-]{22})"|channel/(UC[\w-]{22})')
_OWNER_NAME = re.compile(r'"ownerChannelName":"([^"]{1,120})"')          # video pages
_OG_TITLE = re.compile(r'<meta property="og:title" content="([^"]{1,120})"')  # channel pages


def is_relevant(title: str, description: str = "") -> bool:
    """A WoW Forever gold-making video: mentions Forever and a gold-making topic."""
    text = f"{title} {description[:600]}"
    return bool(_GAME.search(text) and _GOLD.search(text))


def video_id(url: str) -> str | None:
    m = _VIDEO_ID.search(url or "")
    return m.group(1) if m else None


def _ms(date: str | None) -> int | None:
    if not date:
        return None
    try:
        d = datetime.fromisoformat(date.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return int(d.timestamp() * 1000)
    except ValueError:
        return None


# ── library ────────────────────────────────────────────────────────────────
def load_library(repo: SQLiteRepository) -> int:
    """Insert/refresh the curated library. User state (saved/tried/hidden, notes) is never touched."""
    doc = json.loads(resources.files("goldintel.guides").joinpath("library.json").read_text(encoding="utf-8"))
    for s in doc["sources"]:
        repo.conn.execute(
            """INSERT INTO guide_source (source_key, platform, name, url, follow, origin) VALUES (?,?,?,?,?,?)
               ON CONFLICT(source_key) DO UPDATE SET name=excluded.name""",
            (s["key"], s["platform"], s["name"], s.get("seed_url"), 1 if s["platform"] == "youtube" else 0, "curated"))
    n = 0
    for g in doc["guides"]:
        details = {k: g.get(k) for k in ("items", "zones", "classes", "links", "check") if g.get(k)}
        repo.conn.execute(
            """INSERT INTO guide (guide_id, source_key, kind, title, url, published_at, category, level_min, level_max,
                                  status, claimed_gph, claim_note, summary, how_to_check, details_json, origin, added_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'curated',?)
               ON CONFLICT(guide_id) DO UPDATE SET title=excluded.title, category=excluded.category,
                 url=excluded.url, published_at=excluded.published_at, source_key=excluded.source_key,
                 kind=excluded.kind,
                 level_min=excluded.level_min, level_max=excluded.level_max, status=excluded.status,
                 claimed_gph=excluded.claimed_gph, claim_note=excluded.claim_note, summary=excluded.summary,
                 how_to_check=excluded.how_to_check, details_json=excluded.details_json, origin='curated'""",
            (g["id"], g["source"], g["kind"], g["title"], g["url"], _ms(g.get("published")), g.get("category"),
             g.get("level_min"), g.get("level_max"), g.get("status", "active"), g.get("claimed_gph_copper"),
             g.get("claim_note"), g.get("summary"), g.get("how_to_check"), json.dumps(details), now_ms()))
        n += 1
    repo.set_setting("guides.library_about", doc.get("about"))
    repo.commit()
    return n


# ── channels ───────────────────────────────────────────────────────────────
def resolve_channel(http: HttpClient, url: str) -> tuple[str, str | None]:
    """Channel id (UC...) and name from a channel URL (/@handle, /channel/UC...) or any video URL."""
    m = re.search(r"/channel/(UC[\w-]{22})", url)
    if m:
        cid = m.group(1)
        return cid, None
    page = http.request("GET", url, headers={"Accept-Language": "en"}).body[:2_000_000].decode("utf-8", "replace")
    m = _CHANNEL_ID.search(page)
    if not m:
        raise ValueError("couldn't find a YouTube channel on that page")
    cid = m.group(1) or m.group(2)
    nm = (_OWNER_NAME if video_id(url) else _OG_TITLE).search(page)
    return cid, (nm.group(1) if nm else None)


def follow_channel(repo: SQLiteRepository, http: HttpClient, url: str, lock=None) -> dict:
    """`lock` (the API's write lock), if given, is taken for the INSERT only: never during the
    YouTube lookup (up to 20 s, GI-018)."""
    url = url.strip()
    if not re.match(r"^https://(www\.|m\.)?(youtube\.com|youtu\.be)/", url):
        raise ValueError("paste a youtube.com channel or video link")
    cid, name = resolve_channel(http, url)
    import contextlib
    with lock if lock is not None else contextlib.nullcontext():
        existing = repo.one("SELECT source_key FROM guide_source WHERE channel_id=?", (cid,))
        key = existing["source_key"] if existing else f"yt:{cid}"
        repo.conn.execute(
            """INSERT INTO guide_source (source_key, platform, name, url, channel_id, follow, origin)
               VALUES (?,?,?,?,?,1,'user') ON CONFLICT(source_key) DO UPDATE SET follow=1, channel_id=excluded.channel_id""",
            (key, "youtube", name or cid, url, cid))
        repo.commit()
    return dict(repo.one("SELECT * FROM guide_source WHERE source_key=?", (key,)))


def parse_feed(xml_bytes: bytes) -> list[dict]:
    if b"<!DOCTYPE" in xml_bytes[:2000] or b"<!ENTITY" in xml_bytes:
        raise ValueError("unexpected XML")              # no entity tricks from a network response
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    root = ET.fromstring(xml_bytes[:5_000_000])
    channel = (root.findtext("a:title", default="", namespaces=ns) or "").strip()
    out = []
    for e in root.findall("a:entry", ns):
        vid = e.findtext("yt:videoId", default="", namespaces=ns)
        desc = e.findtext("media:group/media:description", default="", namespaces=ns) or ""
        out.append({"video_id": vid, "title": (e.findtext("a:title", default="", namespaces=ns) or "").strip(),
                    "published": e.findtext("a:published", default=None, namespaces=ns),
                    "description": desc.strip(), "channel": channel,
                    "url": f"https://www.youtube.com/watch?v={vid}"})
    return [x for x in out if x["video_id"]]


# "300 gold per hour", "1,200 gold/hr", "10000g/h", "1.5k gold an hour" (GB-182: the old pattern took
# 2-4 digits anywhere, so "1,200" read as 200 and "10000" as nothing)
_GPH = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k)?\s*(?:g|gold)\s*(?:/|per|an?)\s*(?:h|hr|hour)\b", re.I)
GPH_MAX_GOLD = 1_000_000          # above this a title is not a claim we repeat


def claimed_gph(title: str) -> int | None:
    """The gold-per-hour a video title claims, in copper; None when there's none or it's implausible."""
    m = _GPH.search(title or "")
    if not m:
        return None
    gold = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
    if not 1 <= gold <= GPH_MAX_GOLD:
        return None
    return int(round(gold * 10000))


def _add_feed_guide(repo, source_key: str, v: dict) -> bool:
    gid = f"yt:{v['video_id']}"
    if repo.one("SELECT 1 FROM guide WHERE guide_id=?", (gid,)):
        return False
    excerpt = re.sub(r"\s+", " ", v.get("description") or "").strip()
    excerpt = excerpt[:EXCERPT].rsplit(" ", 1)[0] + "…" if len(excerpt) > EXCERPT else excerpt
    gph = claimed_gph(v["title"])
    repo.conn.execute(
        """INSERT INTO guide (guide_id, source_key, kind, title, url, published_at, category, status, claimed_gph,
                              claim_note, summary, details_json, origin, added_at)
           VALUES (?,?,?,?,?,?,?,'unreviewed',?,?,?,'{}','feed',?)""",
        (gid, source_key, "video", v["title"][:300], v["url"], _ms(v.get("published")), guess_category(v["title"]),
         gph, "creator's claim in the title" if gph else None, excerpt or None,
         now_ms()))
    return True


def guess_category(title: str) -> str:
    t = title.lower()
    for cat, pat in (("warning", r"\b(bann?ed|bans?|exploit\w*|suspen\w*|nerf\w*)\b"), ("flipping", r"\bflip\w*"),
                     ("auction_house", r"\b(auction|ah)\b"), ("crafting", r"\b(craft\w*|professions?)\b"),
                     ("vendor_flip", r"\bvendor\w*"), ("dungeon", r"\b(dungeons?|solo|runs?|instances?)\b"),
                     ("fishing", r"\bfish\w*"), ("gathering", r"\b(herb\w*|mining|ores?|skinning|gather\w*)\b"),
                     ("farming", r"\b(farm\w*|g/h|gph|per hour)\b|\d+\s*g/hr?\b")):
        if re.search(pat, t):
            return cat
    return "strategy"


def refresh_feeds(repo: SQLiteRepository, http: HttpClient | None = None, *, force: bool = False,
                  clock=now_ms) -> dict:
    """Check followed channels (RSS) and, with YOUTUBE_API_KEY, search YouTube. Returns counts."""
    http = http or HttpClient(timeout=30, retries=1)
    added, checked, errors = 0, 0, []
    for s in repo.query("SELECT * FROM guide_source WHERE platform='youtube' AND follow=1"):
        if not force and s["last_checked_at"] and clock() - s["last_checked_at"] < CHECK_EVERY_MS:
            continue
        try:
            cid = s["channel_id"]
            if not cid:
                cid, name = resolve_channel(http, s["url"])
                repo.conn.execute("UPDATE guide_source SET channel_id=? WHERE source_key=?", (cid, s["source_key"]))
            feed = parse_feed(http.request("GET", FEED_URL.format(cid=cid)).body)
            if feed and feed[0]["channel"] and s["origin"] == "user" and s["name"] == cid:
                repo.conn.execute("UPDATE guide_source SET name=? WHERE source_key=?", (feed[0]["channel"], s["source_key"]))
            for v in feed:
                if is_relevant(v["title"], v["description"]):
                    added += _add_feed_guide(repo, s["source_key"], v)
            repo.conn.execute("UPDATE guide_source SET last_checked_at=?, last_error=NULL WHERE source_key=?",
                              (clock(), s["source_key"]))
            checked += 1
        except (HttpError, OSError, ValueError, ET.ParseError) as e:
            errors.append(f"{s['name']}: {e}")
            repo.conn.execute("UPDATE guide_source SET last_checked_at=?, last_error=? WHERE source_key=?",
                              (clock(), str(e)[:200], s["source_key"]))
        repo.commit()
    key = os.environ.get("YOUTUBE_API_KEY")
    searched = 0
    last_search = repo.get_setting("guides.search_at") or 0
    # each search costs 100 of the free 10,000 daily YouTube quota units: at most every 6 hours (or on "Check now")
    if key and (force or clock() - last_search >= CHECK_EVERY_MS):
        repo.set_setting("guides.search_at", clock())
        after = datetime.fromtimestamp((clock() - 14 * 86_400_000) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for q in SEARCH_QUERIES:
            try:
                doc = http.get_json(SEARCH_URL, {"part": "snippet", "type": "video", "order": "date", "maxResults": 25,
                                                 "q": q, "publishedAfter": after, "key": key})
            except (HttpError, OSError, ValueError) as e:
                errors.append(f"YouTube search: {e}")
                break
            searched += 1
            for it in doc.get("items") or []:
                sn, vid = it.get("snippet") or {}, (it.get("id") or {}).get("videoId")
                if not vid or not is_relevant(sn.get("title", ""), sn.get("description", "")):
                    continue
                cid = sn.get("channelId")
                src = repo.one("SELECT source_key FROM guide_source WHERE channel_id=?", (cid,))
                skey = src["source_key"] if src else f"yt:{cid}"
                if not src:
                    repo.conn.execute(
                        """INSERT OR IGNORE INTO guide_source (source_key, platform, name, url, channel_id, follow, origin)
                           VALUES (?,?,?,?,?,0,'discovered')""",
                        (skey, "youtube", sn.get("channelTitle") or cid, f"https://www.youtube.com/channel/{cid}", cid))
                added += _add_feed_guide(repo, skey, {"video_id": vid, "title": sn.get("title", ""),
                                                      "published": sn.get("publishedAt"),
                                                      "description": sn.get("description", ""),
                                                      "url": f"https://www.youtube.com/watch?v={vid}"})
            repo.commit()
    st = {"at": clock(), "added": added, "channels_checked": checked, "searches": searched, "errors": errors[:10],
          "search_enabled": bool(key)}
    repo.set_setting("guides.feed", st)
    return st


class GuideFeedWorker:
    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 60) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._force = False

    def trigger(self) -> None:
        self._force = True
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once(force: bool) -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                st = refresh_feeds(repo, force=force)
                log.info("guide feeds: %s new, %s channels", st["added"], st["channels_checked"])
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                force, self._force = self._force, False
                w.run(once, force)                        # never kills the server; failures back off
                self._wake.wait(w.wait_s(self.every_s))

        return supervisor.spawn("guides", loop)


def enabled() -> bool:
    return os.environ.get("GOLDINTEL_GUIDES_FEED", "1") != "0"
