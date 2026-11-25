"""Gold guides: curated library, YouTube feeds (RSS + optional API search), checks against your data."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import SQLiteRepository, now_ms  # noqa: E402
from goldintel.guides.service import (follow_channel, is_relevant, load_library, parse_feed,  # noqa: E402
                                      refresh_feeds, video_id)
from goldintel.services import Services  # noqa: E402
from goldintel.sources.http import HttpClient, Response  # noqa: E402

CID = "UC" + "a" * 22
FEED = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
 <title>Some Goldmaker</title>
 <entry><yt:videoId>AAAAAAAAAAA</yt:videoId><title>WoW Forever: 120g/hr Silk Farm</title>
  <published>2026-11-22T10:00:00+00:00</published>
  <media:group><media:description>Farming silk cloth in Forever at level 35. {"x" * 600}</media:description></media:group></entry>
 <entry><yt:videoId>BBBBBBBBBBB</yt:videoId><title>My cat reacts to raids</title>
  <published>2026-11-21T10:00:00+00:00</published>
  <media:group><media:description>not gold</media:description></media:group></entry>
 <entry><yt:videoId>CCCCCCCCCCC</yt:videoId><title>Retail gold farm 2026</title>
  <published>2026-11-20T10:00:00+00:00</published>
  <media:group><media:description>The War Within</media:description></media:group></entry>
</feed>""".encode()


def fake_http(routes):
    calls = []

    def t(method, url, headers, body, timeout):
        calls.append(url)
        for prefix, resp in routes:
            if url.startswith(prefix):
                return resp
        return Response(404, b"")
    return HttpClient(t, sleep=lambda s: None, retries=0), calls


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("g") / "s.db"))


def test_library_loads_and_user_state_survives_refresh(db):
    repo = SQLiteRepository(db)
    assert load_library(repo) >= 10
    svc = Services(repo)
    g = svc.guides("forever.us.pvp.horde")
    ids = {x["guide_id"] for x in g["guides"]}
    assert "yt:1eEBjOPVWPY" in ids and g["about"].startswith("Curated")
    civ = next(x for x in g["guides"] if x["guide_id"] == "yt:1eEBjOPVWPY")
    assert civ["creator"] == "Civerste" and civ["claimed_gph"] == 800000 and "Essence of Air" in civ["details"]["items"]
    svc.set_guide_state("yt:1eEBjOPVWPY", state="tried", notes="ok-ish", user_gph=350000)
    load_library(repo)                                             # refresh must not reset what the user set
    row = repo.one("SELECT user_state, user_notes, user_gph FROM guide WHERE guide_id='yt:1eEBjOPVWPY'")
    assert row == {"user_state": "tried", "user_notes": "ok-ish", "user_gph": 350000}
    # filters
    assert all(x["category"] == "warning" for x in svc.guides(None, category="warning")["guides"])
    lvl20 = {x["guide_id"] for x in svc.guides(None, level=20)["guides"]}
    assert "yt:1eEBjOPVWPY" not in lvl20 and "yt:2CP44i3pe0E" in lvl20     # 43-60 farm hidden at level 20
    svc.set_guide_state("yt:AOkm9fw26ms", state="hidden")
    assert "yt:AOkm9fw26ms" not in {x["guide_id"] for x in svc.guides(None)["guides"]}


def test_check_against_your_market_and_vendor_flips(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    load_library(repo)
    repo.conn.execute("UPDATE guide SET details_json=? WHERE guide_id='yt:2CP44i3pe0E'",
                      (json.dumps({"items": ["Sample Herb", "Nonexistent Thing"], "zones": ["Sample Valley"]}),))
    repo.add_vendor_price(4444, "Cheap Vendor", 9000005, 100, 1, False, now_ms(), "addon")
    repo.commit()
    c = svc.guide_check("forever.us.pvp.horde", "yt:2CP44i3pe0E")
    herb = c["items"][0]
    assert herb["found"] and herb["market_value"] and herb["net_after_cut"] == int(herb["market_value"] * 0.95)
    assert c["items"][1] == {"name": "Nonexistent Thing", "found": False}
    assert c["zones"][0]["map_id"] == 9901
    vf = svc.vendor_flips("forever.us.pvp.horde")
    herb_flip = next(v for v in vf if v["item_id"] == 9000005)
    assert herb_flip["vendor_price"] == 100 and herb_flip["profit_per_unit"] > 0
    assert all(v["profit_per_unit"] > 0 for v in vf)
    with pytest.raises(ValueError):
        svc.guide_check(None, "nope")


def test_feed_parsing_relevance_and_refresh():
    assert is_relevant("WoW Forever: 120g/hr Silk Farm") and not is_relevant("Retail gold farm 2026")
    assert not is_relevant("WoW Forever raid tier list")
    assert video_id("https://www.youtube.com/watch?v=1eEBjOPVWPY&t=3") == "1eEBjOPVWPY"
    assert video_id("https://youtu.be/1eEBjOPVWPY") == "1eEBjOPVWPY"
    items = parse_feed(FEED)
    assert [i["video_id"] for i in items] == ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"]
    with pytest.raises(ValueError):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><feed/>')

    repo = SQLiteRepository()
    page = f'<html>"channelId":"{CID}" "ownerChannelName":"Some Goldmaker"</html>'.encode()
    http, calls = fake_http([("https://www.youtube.com/watch", Response(200, page)),
                             ("https://www.youtube.com/feeds/videos.xml", Response(200, FEED))])
    src = follow_channel(repo, http, "https://www.youtube.com/watch?v=AAAAAAAAAAA")
    assert src["channel_id"] == CID and src["name"] == "Some Goldmaker" and src["follow"] == 1
    st = refresh_feeds(repo, http, clock=lambda: 10**13)
    assert st["added"] == 1 and st["channels_checked"] == 1 and not st["search_enabled"]
    g = repo.one("SELECT * FROM guide WHERE guide_id='yt:AAAAAAAAAAA'")
    assert g["origin"] == "feed" and g["status"] == "unreviewed" and g["category"] == "farming"
    assert g["claimed_gph"] == 1_200_000 and g["claim_note"].startswith("creator's claim")
    assert len(g["summary"]) <= 281                                     # short excerpt only, never the whole text
    n = len(calls)
    assert refresh_feeds(repo, http, clock=lambda: 10**13 + 1000)["channels_checked"] == 0   # not again within 6h
    assert len(calls) == n
    with pytest.raises(ValueError):
        follow_channel(repo, http, "https://evil.example/watch?v=AAAAAAAAAAA")


def test_youtube_search_with_key_discovers_channels(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "k")
    doc = {"items": [
        {"id": {"videoId": "DDDDDDDDDDD"}, "snippet": {"title": "WoW Forever auction house flipping guide",
         "description": "flip", "channelId": "UC" + "b" * 22, "channelTitle": "Flipper", "publishedAt": "2026-11-23T00:00:00Z"}},
        {"id": {"videoId": "EEEEEEEEEEE"}, "snippet": {"title": "Diablo builds", "description": "",
         "channelId": "UC" + "c" * 22, "channelTitle": "Other", "publishedAt": "2026-11-23T00:00:00Z"}}]}
    http, calls = fake_http([("https://www.googleapis.com/youtube/v3/search", Response(200, json.dumps(doc).encode()))])
    repo = SQLiteRepository()
    st = refresh_feeds(repo, http, clock=lambda: 10**13)
    assert st["search_enabled"] and st["added"] == 1 and st["searches"] == 3
    src = repo.one("SELECT * FROM guide_source WHERE channel_id=?", ("UC" + "b" * 22,))
    assert src["origin"] == "discovered" and src["follow"] == 0              # suggested, not auto-followed
    assert "key=k" in calls[0]


def test_guide_api(db):
    app = App(db)
    call = lambda m, p, q=None, b=b"": app.dispatch(m, p, q or {}, b if isinstance(b, bytes) else json.dumps(b).encode())  # noqa: E731
    g = call("GET", "/api/guides", {"category": "strategy"})
    assert g["guides"] and all(x["category"] == "strategy" for x in g["guides"])
    r = call("POST", "/api/guides/state", b={"guide_id": "yt:BEZJxNYR-SU", "state": "saved", "user_gph": "45g"})
    assert r["user_state"] == "saved" and r["user_gph"] == 450000
    r = call("POST", "/api/guides/link", b={"url": "https://www.youtube.com/watch?v=ZZZZZZZZZZZ", "title": "WoW Forever herb route"})
    assert r["guide_id"] == "yt:ZZZZZZZZZZZ" and r["origin"] == "user" and r["category"] == "gathering"
    with pytest.raises(ApiError):
        call("POST", "/api/guides/link", b={"url": "javascript:alert(1)"})
    with pytest.raises(ApiError):
        call("GET", "/api/guides/check", {"id": "nope"})
