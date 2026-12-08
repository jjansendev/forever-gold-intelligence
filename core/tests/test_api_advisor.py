"""M11/M13 tests: HTTP API (routing, validation, auth, static safety) and the AI advisor
(tools, grounding check, provider adapters, history). Uses the SAMPLE database builder."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).parent))

from make_sample_db import build  # noqa: E402

from goldintel.advisor.advisor import Advisor, ModelTurn, extract_amounts, ground  # noqa: E402
from goldintel.advisor.providers import AnthropicProvider, OpenAICompatibleProvider  # noqa: E402
from goldintel.api.server import ApiError, App, make_handler  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.sources.http import HttpClient, Response  # noqa: E402


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("s") / "sample.db"))


@pytest.fixture
def app(db):
    return App(db)


def call(app, method, path, query=None, body=b""):
    return app.dispatch(method, path, query or {}, body if isinstance(body, bytes) else json.dumps(body).encode())


# ── API ────────────────────────────────────────────────────────────────────
def test_core_routes(app):
    st = call(app, "GET", "/api/status")
    assert st["sample_data"] is True and st["default_market"] == "forever.us.pvp.horde"
    ov = call(app, "GET", "/api/overview")
    assert ov["best_craft"] and ov["profession_performance"]
    items = call(app, "GET", "/api/items", {"q": "Sample"})
    assert items and all("observed_at" in i and "confidence" in i for i in items)
    d = call(app, "GET", f"/api/items/{items[0]['item_key']}")
    assert d["history"] and d["signal"]["signal"] in {"BUY_NOW", "SELL_NOW", "HOLD", "STOCKPILE", "AVOID", "WATCH"}
    assert call(app, "GET", "/api/crafting", {"method": "historical"})["method"] == "historical"
    assert "opportunities" in call(app, "GET", "/api/flips", {"strategy": "aggressive"})
    assert call(app, "GET", "/api/farming")["rankings"]["highest_gph"]
    assert call(app, "GET", "/api/ledger", {"days": "30"})["lifetime"]["transactions"] > 0
    assert any(c["professions"] for c in call(app, "GET", "/api/characters"))
    assert call(app, "GET", "/api/portfolio")["positions"]


@pytest.mark.parametrize("method,path,query,body,status", [
    ("GET", "/api/flips", {"strategy": "yolo"}, b"", 400),
    ("GET", "/api/items", {"market": "forever.eu.rp.horde"}, b"", 404),
    ("GET", "/api/crafting", {"method": "magic"}, b"", 400),
    ("GET", "/api/items", {"limit": "abc"}, b"", 400),
    ("POST", "/api/settings", None, {"ruleset": "hardcore"}, 400),
    ("POST", "/api/settings", None, {"api_key": "x"}, 400),
    ("POST", "/api/alerts", None, {"market_id": "forever.us.pvp.horde", "item_key": "1", "direction": "sideways", "threshold": "1g"}, 400),
    ("POST", "/api/capital-plan", None, {"bankroll": "lots"}, 400),
    ("POST", "/api/recipes/9100002/bands", None, {"orange": 50, "yellow": 10, "green": 60, "grey": 70}, 400),
    ("POST", "/api/import/savedvariables", None, b'GoldIntelDB = os.exit()', 400),
    ("POST", "/api/advisor/chat", None, b"not json", 400),
    ("GET", "/api/nope", None, b"", 404),
])
def test_validation_errors(app, method, path, query, body, status):
    with pytest.raises(ApiError) as e:
        call(app, method, path, query, body)
    assert e.value.status == status


def test_capital_plan_respects_reserve(app):
    r = call(app, "POST", "/api/capital-plan", body={"bankroll": "10g", "reserve": "4g", "strategy": "aggressive"})
    assert r["summary"]["investable"] == 60000 and r["summary"]["allocated"] <= 60000


def test_import_observations_csv(app):
    r = call(app, "POST", "/api/import/observations", {"format": "csv", "observed_at": "1795000000000"},
             b"item_id,quantity,unit_buyout\n9000001,5,900\n")
    assert r["accepted"] == 1


@pytest.fixture
def server(db, monkeypatch):
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(db), "s3cret"))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _get(url, token=None):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_http_auth_static_and_traversal(server):
    assert _get(server + "/api/status")[0] == 401
    assert _get(server + "/api/status", "wrong")[0] == 401
    code, body, hdr = _get(server + "/api/status", "s3cret")
    assert code == 200 and json.loads(body)["sample_data"] is True
    assert "Content-Security-Policy" in hdr and hdr["X-Content-Type-Options"] == "nosniff"
    code, body, _ = _get(server + "/")
    assert code == 200 and b"Gold Intel" in body
    for evil in ("/../core/goldintel/db/schema.sql", "/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fREADME.md"):
        assert _get(server + evil)[0] == 404


def test_cross_site_and_rebinding_requests_refused(server):
    def req(headers):
        r = urllib.request.Request(server + "/api/settings", data=b'{"ruleset":"pvp"}', method="POST",
                                   headers={"Authorization": "Bearer s3cret", **headers})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code
    port = server.rsplit(":", 1)[1]
    assert req({"Origin": "https://evil.example"}) == 403
    assert req({"Host": f"evil.example:{port}"}) == 403
    assert req({"Origin": server}) == 200                          # the dashboard itself


def test_secrets_saved_outside_repo_and_never_returned(app, tmp_path, monkeypatch):
    envf = tmp_path / "settings.env"
    envf.write_text("# private\n#BLIZZARD_CLIENT_ID=\nGOLDINTEL_SYNC_MINUTES=60\n")
    monkeypatch.setenv("GOLDINTEL_ENV_FILE", str(envf))
    monkeypatch.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    for k in ("BLIZZARD_CLIENT_ID", "BLIZZARD_CLIENT_SECRET"):
        # setenv first: delenv of an absent name records nothing to undo, so the keys this test
        # saves leaked into every later test (and a later serve() started a real Blizzard sync)
        monkeypatch.setenv(k, "")
        monkeypatch.delenv(k)
    monkeypatch.setattr("goldintel.workers.sync.start_background_sync", lambda db: None)
    r = call(app, "POST", "/api/secrets", body={"name": "BLIZZARD_CLIENT_ID", "value": "0123456789abcdef0123456789abb421"})
    assert r["saved"]["set"] and r["saved"]["hint"] == "b421"
    call(app, "POST", "/api/secrets", body={"name": "BLIZZARD_CLIENT_SECRET", "value": "topsecretvalue123"})
    st = call(app, "GET", "/api/secrets")
    assert "topsecretvalue123" not in json.dumps(st) and st["keys"]["BLIZZARD_CLIENT_SECRET"]["hint"] is None
    text = envf.read_text()
    assert "BLIZZARD_CLIENT_ID=0123456789abcdef0123456789abb421" in text and "#BLIZZARD_CLIENT_ID" not in text
    assert "GOLDINTEL_SYNC_MINUTES=60" in text
    if sys.platform != "win32":       # Windows has no Unix modes; %LOCALAPPDATA% is private to the user by ACL
        assert oct(envf.stat().st_mode)[-3:] == "600"
    call(app, "POST", "/api/secrets", body={"name": "BLIZZARD_CLIENT_SECRET", "value": ""})   # remove
    assert "BLIZZARD_CLIENT_SECRET" not in envf.read_text()
    with pytest.raises(ApiError):
        call(app, "POST", "/api/secrets", body={"name": "PATH", "value": "/tmp"})


def test_refuses_public_bind_without_token(monkeypatch, db):
    from goldintel.api.server import serve
    monkeypatch.delenv("GOLDINTEL_API_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        serve(db, host="0.0.0.0", port=0)


# ── advisor ────────────────────────────────────────────────────────────────
def test_grounding_flags_invented_amounts():
    text, bad = ground("Buy at 12g 5s and sell for 99g.", [{"price": 120500}])
    assert bad == ["99g"] and "99g [unverified]" in text and "12g 5s [unverified]" not in text
    _, ok = ground("Roughly 12g profit.", [{"profit": 123456}])   # rounded display of a real value
    assert ok == []
    assert extract_amounts("3,400c and 1.5k gold") == [("3,400c", 3400), ("1.5k gold", 15_000_000)]
    assert extract_amounts("Tasty Fish (150/c)") == [("150/c", 150)]   # odd per-item notation is still checked


def test_amounts_rendered_consistently():
    from goldintel.advisor.advisor import render_amounts
    text, bad = render_amounts("Fish (150/c), invest 16,000c, profit 12g 5s.", {150, 120500})
    assert text == "Fish (1s 50c each), invest 1g 60s [unverified], profit 12g 5s."
    assert bad == ["1g 60s"]


def test_pruning_removes_only_unsupported_suggestions():
    from goldintel.advisor.advisor import prune_unverified, split_blocks
    answer = ("Here are three ideas:\n"
              "1. **Flip Linen Cloth**\n**Action**: buy at 21c\n**Why**: below median\n"
              "2. Fishing\n**Action**: catch fish at 150/c and sell at 250/c\n\n- **Investment**: 16,000c\n"
              "3. Craft Bandages for 5s\n\nData is from today.")
    assert len(split_blocks(answer)) == 5
    kept, removed = prune_unverified(answer, {21, 500})
    assert removed == 1 and "Fishing" not in kept and "16,000c" not in kept
    assert "Linen" in kept and "Bandages" in kept and "Data is from today." in kept


def test_rule_based_advisor_answers_from_data(db):
    svc = Services(SQLiteRepository(db))
    r = Advisor(svc).ask("What should I craft and what should I farm?", character_id=1, profile="low_risk")
    assert r["mode"] == "rule_based" and r["grounding"]["unverified"] == []
    assert {"list_crafts", "list_farms"} <= {t["name"] for t in r["tool_calls"]}
    assert "estimates" in r["answer"]
    hist = Advisor(svc).history(r["conversation_id"])
    assert [h["role"] for h in hist] == ["user", "assistant"]


class FakeProvider:
    """Calls one tool, answers with one grounded and one invented number, then (asked to fix it)
    drops the invented one."""
    def __init__(self):
        self.calls = 0
        self.repair_prompt = None

    def complete(self, system, messages, tools):
        self.calls += 1
        assert "Use ONLY numbers" in system
        if not tools:
            self.repair_prompt = messages[-1]["content"]
            return ModelTurn(self.repair_prompt.split("YOUR DRAFT ANSWER:\n")[1].split(" You could")[0])
        assert any(t["name"] == "list_crafts" for t in tools)
        if self.calls == 1:
            return ModelTurn("", [{"id": "t1", "name": "list_crafts", "input": {"limit": 1}}])
        data = json.loads(messages[-1]["content"])
        p = data["best"][0]["profit"]
        return ModelTurn(f"Craft {data['best'][0]['name']} for about {p}c profit. You could make 500g a day.")


def test_llm_loop_with_tools_and_grounding(db):
    svc = Services(SQLiteRepository(db))
    fake = FakeProvider()
    r = Advisor(svc, fake).ask("best craft?", character_id=1)
    assert r["mode"] == "llm" and any(t["name"] == "list_crafts" for t in r["tool_calls"])
    assert fake.repair_prompt is None and fake.calls == 2           # no second answer round for a fix
    assert r["grounding"]["repaired"] and r["grounding"]["unverified"] == [] and "500g" not in r["answer"]


def test_provider_adapters_request_shapes():
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["url"], seen["headers"], seen["body"] = url, headers, json.loads(body)
        if "anthropic" in url:
            return Response(200, json.dumps({"content": [{"type": "text", "text": "hi"},
                                                          {"type": "tool_use", "id": "x", "name": "list_flips", "input": {}}]}).encode())
        return Response(200, json.dumps({"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "list_farms", "arguments": "{\"limit\": 2}"}}]}}]}).encode())

    http = HttpClient(transport, sleep=lambda s: None)
    t = AnthropicProvider(http, api_key="k", model="m").complete("sys", [{"role": "user", "content": "q"}],
                                                                [{"name": "list_flips", "description": "", "input_schema": {}}])
    assert t.tool_calls[0]["name"] == "list_flips" and seen["headers"]["x-api-key"] == "k"
    assert seen["body"]["system"] == "sys" and "k" not in seen["url"]
    t = OpenAICompatibleProvider(http, api_key="k2", model="m", base_url="https://example.test/v1").complete(
        "sys", [{"role": "user", "content": "q"}], [{"name": "list_farms", "description": "", "input_schema": {}}])
    assert t.tool_calls == [{"id": "c1", "name": "list_farms", "input": {"limit": 2}}]
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}


@pytest.mark.parametrize("question,tools,args", [
    ("How much is Sample Herb worth?", {"get_item_market"}, {"item": "Sample Herb"}),
    ("price of Sample Potion", {"get_item_market"}, {"item": "Sample Potion"}),
    ("Neutral to faction flips?", {"list_cross_ah_flips"}, {}),
    ("What should I do with 500 gold?", {"capital_plan", "get_character"}, {"bankroll": 5_000_000}),
])
def test_router_misroutes_fixed(db, question, tools, args):
    """A1: these went to get_character + ledger_summary (or list_flips) before."""
    r = Advisor(Services(SQLiteRepository(db))).ask(question, character_id=1)
    names = [t["name"] for t in r["tool_calls"]]
    assert tools <= set(names) and "ledger_summary" not in names and "list_flips" not in names, names
    if args:
        assert any(all(t["input"].get(k) == v for k, v in args.items()) for t in r["tool_calls"])


def test_followups_use_the_previous_answers_recommendations(db):
    """A9: the recommendations are stored with the answer and drive "which one is safer?" and friends."""
    svc = Services(SQLiteRepository(db))
    adv = Advisor(svc)
    first = adv.ask("What are the best flips?", character_id=1)
    conv = first["conversation_id"]
    stored = json.loads(adv.history(conv)[-1]["tool_json"])
    assert stored["recs"] and stored["recs"][0]["kind"] == "flip" and "profit" in stored["recs"][0]["numbers"]
    assert adv.last_recommendations(conv) == stored["recs"]
    safer = adv.ask("Which one is safer?", conversation_id=conv, character_id=1)
    assert [t["name"] for t in safer["tool_calls"]] == ["list_flips"] and "safest first" in safer["answer"]
    assert stored["recs"][0]["name"] in safer["answer"]
    budget = adv.ask("What if I have 500 gold?", conversation_id=conv, character_id=1)
    assert budget["tool_calls"][0] == {"name": "capital_plan", "input": {"bankroll": 5_000_000}}
    crafts = adv.ask("What should I craft?", character_id=1)
    cmp_ = adv.ask("Compare that with farming", conversation_id=crafts["conversation_id"], character_id=1)
    assert cmp_["tool_calls"][0] == {"name": "compare_strategies", "input": {"kinds": ["craft", "farm"]}}
    cheaper = adv.ask("Is there a cheaper alternative?", conversation_id=crafts["conversation_id"], character_id=1)
    assert cheaper["tool_calls"][0]["name"] == "list_crafts" and "lowest material cost" in cheaper["answer"]


class RecsProvider:
    """Checks the model is given the previous recommendations and the user's saved preferences."""
    def __init__(self):
        self.prompts = []

    def complete(self, system, messages, tools):
        self.prompts.append(messages[-1]["content"])
        return ModelTurn("Pick the safest one from the list above; recheck the prices in game before buying.", [],
                         {"input": 10, "output": 5})


def test_model_gets_previous_recommendations_and_preferences(db):
    svc = Services(SQLiteRepository(db))
    from goldintel.advisor.prefs import SETTING
    svc.repo.set_setting(SETTING, {"risk": "low", "focus": "flips"})
    try:
        fake = RecsProvider()
        a = Advisor(svc, fake)
        r1 = a.ask("What are the best flips?", character_id=1)
        r2 = a.ask("Which one is safer?", conversation_id=r1["conversation_id"], character_id=1)
        assert "YOUR PREVIOUS ANSWER RECOMMENDED" not in fake.prompts[0]
        assert "YOUR PREVIOUS ANSWER RECOMMENDED" in fake.prompts[1] and '"kind":"flip"' in fake.prompts[1]
        assert "SAVED PREFERENCES" in fake.prompts[1] and '"focus": "flips"' in fake.prompts[1]
        assert r2["metrics"]["tokens"] == {"input": 10, "output": 5} and r2["mode"] == "llm"
    finally:
        svc.repo.set_setting(SETTING, None)


class BadArgsProvider:
    """A model that calls a tool with arguments its schema doesn't allow, then answers."""
    def __init__(self):
        self.tool_reply = None
        self.calls = 0

    def complete(self, system, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return ModelTurn("", [{"id": "t1", "name": "list_flips", "input": {"limit": "many", "where": "1=1"}}])
        self.tool_reply = messages[-1]["content"]
        return ModelTurn("I could not read the flips with those arguments; ask again.")


def test_invalid_tool_arguments_reach_the_model_as_a_clear_error(db):
    fake = BadArgsProvider()
    r = Advisor(Services(SQLiteRepository(db)), fake).ask("zzz", character_id=1)
    assert "unknown argument(s) where" in fake.tool_reply and "Traceback" not in fake.tool_reply
    assert r["metrics"]["tool_failures"] == 1


def test_preferences_are_explicit_and_set_the_default_profile(app):
    assert call(app, "GET", "/api/advisor/preferences")["preferences"]["risk"] is None
    r = call(app, "POST", "/api/advisor/preferences", body={"risk": "low", "capital_limit": 2_000_000, "focus": "any"})
    assert r["preferences"]["risk"] == "low"
    out = call(app, "POST", "/api/advisor/chat", body={"message": "What's the safest way to make gold?", "character_id": 1})
    assert "lowest risk first" in out["answer"]
    # chatting never changes them
    call(app, "POST", "/api/advisor/chat", body={"message": "I like high risk, remember that", "character_id": 1})
    assert call(app, "GET", "/api/advisor/preferences")["preferences"]["risk"] == "low"
    with pytest.raises(ApiError):
        call(app, "POST", "/api/advisor/preferences", body={"capital_limit": -1})
    call(app, "POST", "/api/advisor/preferences", body={})
    assert call(app, "GET", "/api/advisor/preferences")["preferences"] == {"risk": None, "capital_limit": None,
                                                                          "solo": False, "focus": "any"}


def test_metrics_aggregate_without_question_text(app):
    secret = "my secret question about Sample Herb worth"
    call(app, "POST", "/api/advisor/chat", body={"message": secret, "character_id": 1})
    m = call(app, "GET", "/api/advisor/metrics")
    assert m["answers"] >= 1 and m["latency_ms"]["p50"] >= 0 and m["modes"].get("rule_based", 0) >= 1
    assert "tool_calls_per_answer" in m and "secret" not in json.dumps(m)


def test_streamed_chat_via_api_job(app, monkeypatch):
    import time as _t

    class Fake:
        supports_tools = True

        def complete(self, system, messages, tools):
            return ModelTurn("Sample Herb is the one to watch; recheck the listings before buying anything at all.", [])

        def stream(self, system, messages, tools, on_text):
            on_text("Sample Herb ")
            return self.complete(system, messages, tools)
    monkeypatch.setattr("goldintel.api.server.provider_from_settings", lambda repo: Fake())
    start = call(app, "POST", "/api/advisor/chat", body={"message": "How much is Sample Herb worth?", "character_id": 1,
                                                          "stream": True})
    assert start["streaming"] is True and start["job_id"] and start["conversation_id"]
    for _ in range(300):
        v = call(app, "GET", "/api/advisor/stream", {"job": start["job_id"]})
        if v["done"]:
            break
        _t.sleep(0.02)
    assert v["done"] and v["error"] is None and v["draft"] is None
    assert v["result"]["mode"] == "llm" and v["result"]["metrics"]["streamed"] is True
    assert v["result"]["conversation_id"] == start["conversation_id"]
    hist = call(app, "GET", "/api/advisor/history", {"conversation_id": start["conversation_id"]})
    assert [h["role"] for h in hist] == ["user", "assistant"]


# ── hosted deployment ──────────────────────────────────────────────────────
def test_healthz_is_open_but_reveals_nothing(server):
    code, body, _ = _get(server + "/healthz")
    assert code == 200 and json.loads(body) == {"ok": True}


def test_public_bind_requires_long_token(monkeypatch, db):
    from goldintel.api.server import serve
    monkeypatch.setenv("GOLDINTEL_API_TOKEN", "short")
    with pytest.raises(SystemExit, match="24"):
        serve(db, host="0.0.0.0", port=0)


def test_scheduled_sync_cycle(tmp_path):
    from goldintel.workers.sync import sync_once
    from goldintel.sources.blizzard import BlizzardClient
    from test_sources import FakeTransport, J  # noqa: E402
    routes = [("https://oauth.battle.net/token", J({"access_token": "t", "expires_in": 3600})),
              ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/?", J({"auctions": [{"id": 110, "name": "Horde Auction House"}]})),
              ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/110/commodities",
               J({"auctions": [{"id": 1, "item": {"id": 2589}, "quantity": 20, "unit_price": 150, "time_left": "LONG"}]})),
              ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/110", J({}))]
    client = BlizzardClient(http=HttpClient(FakeTransport(routes), sleep=lambda s: None), client_id="a", client_secret="b")
    dbp = str(tmp_path / "sync.db")
    out = sync_once(dbp, client, now=lambda: 1_795_000_000_000)
    assert out["batches"] == 2 and out["accepted"] == 1
    assert SQLiteRepository(dbp).get_setting("last_scheduled_sync")["accepted"] == 1
    # failure is recorded, not raised
    bad = BlizzardClient(http=HttpClient(FakeTransport([]), sleep=lambda s: None), client_id="a", client_secret="b")
    assert "error" in sync_once(dbp, bad)


def test_push_export_to_hosted_server(server):
    from goldintel.companion.importer import push_export
    data = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_bytes()
    with pytest.raises(ValueError):
        push_export("http://example.com", "s3cret", data)          # plain http to a remote host refused
    rep = push_export(server, "s3cret", data)
    assert "characters" in rep


def test_world_positions_from_addon_and_route_planning(app):
    w = call(app, "GET", "/api/world")
    m = next(x for x in w["maps"] if x["map_id"] == 9901)
    assert m["name"] == "Sample Valley" and m["things"] == 2            # out-of-range position was rejected
    things = call(app, "GET", "/api/world", {"map_id": "9901"})["things"]
    assert {(t["kind"], t["ref_id"]) for t in things} == {("object", 9800001), ("npc", 9700001)}
    r = call(app, "GET", "/api/farming/route", {"map_id": "9901", "refs": "object:9800001,npc:9700001"})
    assert r["raw_sightings"] == 4 and len(r["points"]) == 4 and r["route"]["distance_yards"] is None
    assert r["evaluation"]["gold_per_hour"] is None and any("speed" in n for n in r["evaluation"]["notes"])
    r = call(app, "GET", "/api/farming/route", {"map_id": "9901", "refs": "object:9800001", "w": "3000", "h": "2000",
                                                "speed": "7", "gather_s": "5"})
    assert r["route"]["distance_yards"] > 0 and r["route"]["minutes_per_loop"] > 0
    ev = r["evaluation"]
    herb = next(m for m in ev["materials"] if m["item_id"] == 9000005)
    assert herb["per_loop_qty"] == 3 * 2.5                              # 3 spots x 100% x 2.5 per gather (your loot)
    assert ev["loop_value"] > 0 and abs(ev["gold_per_hour"] - ev["loop_value"] * 60 / ev["loop_minutes"]) < 0.01 * ev["gold_per_hour"]
    assert ev["loop_minutes"] == round(r["route"]["distance_yards"] / 7 / 60 + 3 * 5 / 60, 1)
    # the mob's 4 loot windows are below the sample threshold: shown, not counted
    things = {t["ref_id"]: t for t in call(app, "GET", "/api/world", {"map_id": "9901"})["things"]}
    assert things[9700001]["value_per_visit"] is None and things[9700001]["materials"][0]["used"] is False
    assert things[9800001]["value_per_visit"] > 0
    with pytest.raises(ApiError):
        call(app, "GET", "/api/farming/route", {"map_id": "9901", "refs": "bogus"})


def test_world_filters_by_mob_level_and_drop_data(app):
    q = lambda **kw: call(app, "GET", "/api/world", {"map_id": "9901", **kw})["things"]  # noqa: E731
    ids = lambda rows: {t["ref_id"] for t in rows}  # noqa: E731
    assert ids(q(level_min="10", level_max="14")) == {9800001, 9700001}          # boar is level 12; nodes always pass
    assert ids(q(level_min="20", level_max="25")) == {9800001}
    assert ids(q(drops_only="1")) == {9800001}                                   # boar has only 4 loot windows
    maps = call(app, "GET", "/api/world", {"level_min": "20", "level_max": "25", "drops_only": "1"})["maps"]
    m = next(x for x in maps if x["map_id"] == 9901)
    assert m["things"] == 1 and m["with_drops"] == 1


def test_levels_you_saw_beat_reported_ones(app):
    repo = app.services().repo
    repo.conn.execute("INSERT INTO world_position VALUES ('npc', 9700002, 'Dragonmaw Grunt', 9901, 40, 40, 20, 'everloot', 1)")
    repo.commit()
    t = {x["ref_id"]: x for x in call(app, "GET", "/api/world", {"map_id": "9901"})["things"]}
    assert t[9700002]["min_level"] == 20 and t[9700002]["level_source"] == "reported"
    assert t[9700001]["level_source"] == "you"                                    # your own loot record
    from goldintel.companion.importer import import_export
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["npcLevels"] = { [9700002] = { ["n"] = "Dragonmaw Grunt", '
                        b'["lo"] = 26, ["hi"] = 28, ["t"] = 1795000000 } } }')
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["npcLevels"] = { [9700002] = { ["lo"] = 27, ["hi"] = 29, ["t"] = 1795000100 } } }')
    app._cache.clear()
    t = {x["ref_id"]: x for x in call(app, "GET", "/api/world", {"map_id": "9901"})["things"]}
    assert (t[9700002]["min_level"], t[9700002]["max_level"], t[9700002]["level_source"]) == (26, 29, "you")
    assert {x["ref_id"] for x in call(app, "GET", "/api/world", {"map_id": "9901", "level_min": "20", "level_max": "22"})["things"]} >= {9800001}
    assert 9700002 not in {x["ref_id"] for x in call(app, "GET", "/api/world", {"map_id": "9901", "level_min": "20", "level_max": "22"})["things"]}


def test_coin_drops_value_mobs_without_item_data(app):
    repo = app.services().repo
    repo.conn.execute("INSERT INTO world_position VALUES ('npc', 9700003, 'Gnoll Mystic', 9901, 60, 60, 22, 'addon', 1)")
    repo.commit()
    from goldintel.companion.importer import import_export
    # 3 kills, 90c: shown, not counted yet
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["drops"] = { ["npc:9700003"] = { ["w"] = 3, ["cw"] = 3, ["c"] = 90 } } }')
    app._cache.clear()
    t = {x["ref_id"]: x for x in call(app, "GET", "/api/world", {"map_id": "9901"})["things"]}
    assert t[9700003]["coin"]["kills"] == 3 and t[9700003]["coin"]["used"] is False
    assert t[9700003]["value_per_visit"] is None
    # cumulative totals: the next import replaces the last one
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["drops"] = { ["npc:9700003"] = { ["w"] = 8, ["cw"] = 8, ["c"] = 320 } } }')
    app._cache.clear()
    t = {x["ref_id"]: x for x in call(app, "GET", "/api/world", {"map_id": "9901", "drops_only": "1"})["things"]}
    assert t[9700003]["coin"] == {"avg": 40.0, "kills": 8, "used": True, "source": "your loot"}
    assert t[9700003]["value_per_visit"] == 40 and t[9700003]["materials"] == []
    ev = call(app, "GET", "/api/farming/route", {"map_id": "9901", "refs": "npc:9700003"})["evaluation"]
    assert ev["loop_value"] == 40 and ev["coin_per_loop"] == 40
    from goldintel.companion.datafile import drop_data
    assert drop_data(repo)["c"] == {9700003: 40}


def test_cart_saved_sent_and_counted(app):
    import json as _j
    items = [{"k": "c1", "id": 2589, "q": 15, "max": 100, "from": "horde", "to": "neutral", "sell": 200, "name": "Linen"},
             {"k": "bad", "id": 1, "q": 1, "max": 1, "from": "horde", "to": "horde"},          # same house: dropped
             {"k": "", "id": 2, "q": 1, "max": 1, "from": "neutral", "to": "horde"}]          # no key: dropped
    r = call(app, "POST", "/api/cart", None, _j.dumps({"items": items}).encode())
    assert r["saved"] == 1 and r["items"][0]["bought"] == 0
    repo = app.services().repo
    from goldintel.companion.datafile import build
    from goldintel.services import Services
    d = build(Services(repo))
    trust = {k: d["cart"][0].pop(k) for k in ("cf", "ag", "fl", "vd") if k in d["cart"][0]}
    assert d["cart"] == [{"k": "c1", "id": 2589, "q": 15, "max": 100, "at": "horde", "to": "neutral", "s": 200, "g": "cross"}]
    assert trust["cf"] == 0 and "x" in trust["fl"] and trust["vd"] == "!"     # no price there: flagged (TRU-016)
    from goldintel.companion.importer import import_export
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["cartBought"] = { ["c1"] = 10, ["gone"] = 3 } }')
    v = call(app, "GET", "/api/cart")
    assert v["items"][0]["bought"] == 10
    assert repo.get_setting("cart.bought") == {"c1": 10}
    # send: returns at once; the file is written in the background
    from goldintel.api.server import App as _App
    calls = []

    class Fake:
        def write_soon(self):
            calls.append(1)
            return True

        def trigger(self):
            pass
    old, _App.datafile_worker = _App.datafile_worker, Fake()
    try:
        r = call(app, "POST", "/api/cart", None, _j.dumps({"items": items[:1], "send": True}).encode())
        assert r["sending"] is True and calls == [1]
    finally:
        _App.datafile_worker = old
    more = [{"k": "c2", "group": "craft", "id": 2592, "q": 20, "max": 300, "from": "vendor", "to": "", "why": "5x Bolt"},
            {"k": "c3", "group": "flip", "id": 2589, "q": 5, "max": 90, "from": "horde", "to": "horde", "sell": 130},
            {"k": "c4", "group": "bogus", "id": 1, "q": 1, "max": 1, "from": "horde"}]
    r = call(app, "POST", "/api/cart", None, _j.dumps({"items": items[:1] + more}).encode())
    assert r["saved"] == 3 and {i["group"] for i in r["items"]} == {"cross", "craft", "flip"}
    d = build(Services(repo))
    assert {c["g"] for c in d["cart"]} == {"cross", "craft", "flip"} and next(c for c in d["cart"] if c["g"] == "craft")["w"] == "5x Bolt"


def test_cart_items_added_in_game_reach_the_app(app):
    repo = app.services().repo
    repo.set_setting("cart", [])
    from goldintel.companion.importer import import_export
    sv = (b'GoldIntelDB = { ["schema"] = 1, ["cartAdd"] = { { ["k"] = "g1795", ["id"] = 2589, ["q"] = 20, ["max"] = 100, '
          b'["at"] = "horde", ["to"] = "", ["g"] = "item" }, { ["k"] = "bad", ["id"] = 1, ["q"] = 1, ["max"] = 1, ["at"] = "moon" } } }')
    import_export(repo, sv)
    import_export(repo, sv)                                   # imported once, not twice
    cart = repo.get_setting("cart")
    assert [(c["k"], c["group"], c["from"], c["q"]) for c in cart] == [("g1795", "item", "horde", 20)]
    from goldintel.companion.datafile import build
    from goldintel.services import Services
    d = build(Services(repo))
    assert d["cart"][0]["k"] == "g1795" and d["app"].startswith("http://127.0.0.1:")


def test_cart_lines_from_a_tab_keep_their_group_sell_house_and_price(app):
    """Deals & flips adds flip/cross/vendor lines in game with g/to/s/w: they reached the app as a bare
    "item" line with no sell house (and so no profit). Kept now, validated like the app's own cart save."""
    repo = app.services().repo
    repo.set_setting("cart", [])
    repo.commit()
    from goldintel.companion.importer import import_export
    from goldintel.cartcheck import profit_of
    e = ('{ ["k"] = "%s", ["id"] = 2589, ["q"] = 5, ["max"] = 100, ["at"] = "%s", ["to"] = "%s", ["g"] = "%s", '
         '["s"] = %s, ["w"] = "Deals & flips tab" }')
    rows = [e % ("f1", "horde", "horde", "flip", "150"),            # flip: sell here
            e % ("x1", "neutral", "horde", "cross", "200"),         # cross: buy Neutral, sell Horde
            e % ("v1", "horde", "vendor", "vendor", "120"),         # to a vendor
            e % ("x2", "horde", "horde", "cross", "200"),           # invalid cross (same house): plain item
            e % ("b1", "horde", "moon", "bogus", "1e400"),          # bogus group/house/price: plain item
            e % ("n1", "horde", "alliance", "item", "-5")]          # an item line has no sell house
    sv = ('GoldIntelDB = { ["schema"] = 1, ["cartAdd"] = { %s } }' % ", ".join(rows)).encode()
    import_export(repo, sv)
    cart = {c["k"]: c for c in repo.get_setting("cart")}
    got = {k: (c["group"], c["from"], c["to"], c["sell"]) for k, c in cart.items()}
    assert got == {"f1": ("flip", "horde", "horde", 150), "x1": ("cross", "neutral", "horde", 200),
                   "v1": ("vendor", "horde", "vendor", 120), "x2": ("item", "horde", "", 200),
                   "b1": ("item", "horde", "", 0), "n1": ("item", "horde", "", 0)}
    assert cart["f1"]["why"] == "Deals & flips tab"
    # the sell house now gives a profit: sell * (1 - that house's AH cut) - price; a vendor pays sell - price
    from goldintel.cartcheck import _cut
    line = dict(cart["f1"], price=100)
    assert profit_of(line)[0] == round(150 * (1 - _cut("horde")) - 100)
    assert profit_of(dict(cart["v1"], price=100))[0] == 20


def test_cart_line_deleted_in_the_app_is_not_brought_back_by_the_game(app):
    """GI-068: the in-game copy of an addition (not yet pruned) re-added a line you deleted in the app,
    and additions over the 100-line cap were re-sent forever."""
    import json as _j
    from goldintel.companion import importer as I
    from goldintel.companion.datafile import build
    from goldintel.services import Services
    repo = app.services().repo
    repo.set_setting("cart", [])
    repo.set_setting(I.CART_DONE_SETTING, None)
    repo.commit()
    sv = (b'GoldIntelDB = { ["schema"] = 1, ["cartAdd"] = { { ["k"] = "g1795", ["id"] = 2589, ["q"] = 20, ["max"] = 100, '
          b'["at"] = "horde", ["to"] = "", ["g"] = "item" } } }')
    I.import_export(repo, sv)
    assert [c["k"] for c in repo.get_setting("cart")] == ["g1795"]
    # deleted in the app: the page saw the line and left it out (decision 2: only seen lines can be deleted)
    r = call(app, "POST", "/api/cart", None, _j.dumps({"items": [], "seen": ["g1795"]}).encode())
    assert r["saved"] == 0 and "g1795" in repo.get_setting(I.CART_DONE_SETTING)
    I.import_export(repo, sv)                                                         # the game still has it
    assert repo.get_setting("cart") == []
    assert build(Services(repo))["cartDone"] == ["g1795"]                            # the game drops it
    # a full cart: the extra addition is refused once, recorded, and reported
    repo.set_setting("cart", [{"k": f"c{i}", "id": 2589, "q": 1, "max": 1, "from": "horde", "to": "", "group": "item"}
                              for i in range(I.MAX_CART)])
    repo.commit()
    sv2 = sv.replace(b"g1795", b"g2000")
    rep = I.import_export(repo, sv2)
    assert len(repo.get_setting("cart")) == I.MAX_CART and "g2000" not in {c["k"] for c in repo.get_setting("cart")}
    assert "g2000" in repo.get_setting(I.CART_DONE_SETTING) and any("cart full" in w for w in rep.warnings)


def test_import_observations_csv_is_a_partial_batch_unless_marked_complete(app):
    """TAB-APPA-005: a few hand-made rows are a targeted batch, never the house's complete full scan."""
    r = call(app, "POST", "/api/import/observations", {"format": "csv", "observed_at": "1795000000001"},
             b"item_id,quantity,unit_buyout\n9000001,5,901\n")
    repo = app.services().repo
    b = repo.one("SELECT complete, scope FROM ingest_batch WHERE batch_id=?", (r["batch_id"],))
    assert (b["complete"], b["scope"]) == (0, "item-list")
    r = call(app, "POST", "/api/import/observations", {"format": "json", "observed_at": "1795000000002"},
             b'{"complete": true, "observations": [{"item_id": 9000001, "quantity": 5, "unit_buyout": 902}]}')
    b = repo.one("SELECT complete, scope FROM ingest_batch WHERE batch_id=?", (r["batch_id"],))
    assert (b["complete"], b["scope"]) == (0, "item-list")
    # the Import card's "complete scan of the house" box
    r = call(app, "POST", "/api/import/observations", {"format": "csv", "observed_at": "1795000000003", "complete": "1"},
             b"item_id,quantity,unit_buyout\n9000001,5,903\n")
    b = repo.one("SELECT complete, scope FROM ingest_batch WHERE batch_id=?", (r["batch_id"],))
    assert (b["complete"], b["scope"]) == (1, "all")
