"""Free local AI via Ollama: tool calling, fallback for models without tools, status, settings."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.advisor.advisor import Advisor  # noqa: E402
from goldintel.advisor.providers import OllamaProvider, clean, provider_from_settings, provider_status  # noqa: E402
from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.sources.http import HttpClient, Response  # noqa: E402


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("o") / "s.db"))


def client(handler):
    calls = []

    def t(method, url, headers, body, timeout):
        req = json.loads(body) if body else None
        calls.append((url, headers, req))
        return handler(url, req)
    return HttpClient(t, sleep=lambda s: None, retries=0), calls


def chat(content=None, tool_calls=None):
    """Ollama native /api/chat response."""
    return Response(200, json.dumps({"message": {"role": "assistant", "content": content or "",
                                                 "tool_calls": tool_calls}, "done": True}).encode())


def test_ollama_tool_calling_round_trip(db):
    step = {"n": 0}

    def handler(url, req):
        assert url == "http://localhost:11434/api/chat" and req["model"] == "qwen3:8b"
        assert req["options"]["num_ctx"] >= 16384 and req["stream"] is False    # big enough to see the data
        step["n"] += 1
        if step["n"] == 1:
            assert req["tools"] and "DATA ALREADY FETCHED" in req["messages"][-1]["content"]
            return chat(None, [{"function": {"name": "list_crafts", "arguments": {"limit": 1}}}])
        assert req["messages"][-1]["role"] == "tool" and req["messages"][-1]["tool_name"] == "list_crafts"
        data = json.loads(req["messages"][-1]["content"])
        return chat(f"<think>internal reasoning</think>Craft {data['best'][0]['name']}.")

    http, calls = client(handler)
    prov = OllamaProvider(http=http, model="qwen3:8b")
    r = Advisor(Services(SQLiteRepository(db)), prov).ask("best craft?", character_id=1)
    assert r["mode"] == "llm" and "<think>" not in r["answer"] and r["answer"].startswith("Craft ")
    assert step["n"] == 2                                             # grounded answer: no repair round


def test_model_without_tools_falls_back_to_context_mode(db):
    def handler(url, req):
        if "tools" in req:
            return Response(400, b'{"error":{"message":"registry.ollama.ai/library/gemma3 does not support tools"}}')
        assert "DATA FROM THE USER'S GOLD INTEL DATABASE" in req["messages"][-1]["content"]
        return chat("Your crafting data is below.\n\nYou could also earn 777g easily by farming.")

    http, calls = client(handler)
    prov = OllamaProvider(http=http, model="gemma3")
    r = Advisor(Services(SQLiteRepository(db)), prov).ask("What should I craft?", character_id=1)
    assert r["mode"] == "llm_context" and prov.supports_tools is False
    assert "NOT in the data: 777g" in calls[-1][2]["messages"][-1]["content"]   # model asked to fix it once
    assert "777g" not in r["answer"] and r["grounding"]["removed_suggestions"] == 1  # still invented -> removed
    assert r["grounding"]["unverified"] == []
    assert r["tool_calls"]                                            # data was fetched by Gold Intel


def test_status_reports_running_installed_and_missing():
    repo = SQLiteRepository()
    repo.set_setting("llm", {"provider": "ollama", "model": "qwen3:8b"})
    http, _ = client(lambda url, req: Response(200, json.dumps({"models": [{"name": "qwen3:8b"}, {"name": "llama3.1:8b"}]}).encode()))
    st = provider_status(repo, status_http=http)
    assert st["running"] and st["ready"] and st["installed_models"] == ["llama3.1:8b", "qwen3:8b"]
    repo.set_setting("llm", {"provider": "ollama", "model": "mistral"})
    assert "ollama pull mistral" in provider_status(repo, status_http=http)["note"]

    def down(method, url, headers, body, timeout):
        raise OSError("connection refused")
    st = provider_status(repo, status_http=HttpClient(down, sleep=lambda s: None, retries=0))
    assert st["running"] is False and "ollama.com" in st["note"]


def test_settings_validation(db):
    app = App(db)
    app.dispatch("POST", "/api/settings", {}, json.dumps({"llm": {"provider": "ollama", "model": "qwen3:8b"}}).encode())
    assert isinstance(provider_from_settings(SQLiteRepository(db)), OllamaProvider)
    for bad in ({"provider": "ollama", "api_key": "x"}, {"provider": "gpt9"},
                {"provider": "ollama", "url": "http://evil.example.com:11434"}):
        with pytest.raises(ApiError):
            app.dispatch("POST", "/api/settings", {}, json.dumps({"llm": bad}).encode())
    app.dispatch("POST", "/api/settings", {}, json.dumps({"llm": {"provider": "none"}}).encode())
    assert provider_from_settings(SQLiteRepository(db)) is None


def test_clean_strips_reasoning():
    assert clean("<think>a\nb</think>\nAnswer") == "Answer" and clean(None) == ""


def test_unreachable_model_falls_back_to_data_answer(db):
    def down(method, url, headers, body, timeout):
        raise OSError("connection refused")
    prov = OllamaProvider(http=HttpClient(down, sleep=lambda s: None, retries=0))
    r = Advisor(Services(SQLiteRepository(db)), prov).ask("what should I craft?", character_id=1)
    assert r["mode"] == "rule_based_fallback" and r["answer"].startswith("(The AI model isn't running")
    assert r["grounding"]["unverified"] == []


def test_ollama_asks_for_no_thinking_and_keeps_the_model_loaded():
    http, calls = client(lambda url, req: chat("hi"))
    p = OllamaProvider(http=http, model="qwen3:14b")
    assert p.complete("sys", [{"role": "user", "content": "q"}], []).text == "hi"
    req = calls[0][2]
    assert req["think"] is False and req["keep_alive"] == "30m"


def test_ollama_without_the_think_switch_retries_without_it():
    def handler(url, req):
        if "think" in req:
            return Response(400, b'{"error":"registry.ollama.ai/library/llama3 does not support thinking"}')
        return chat("ok")
    http, calls = client(handler)
    p = OllamaProvider(http=http, model="llama3")
    assert p.complete("sys", [{"role": "user", "content": "q"}], []).text == "ok"
    assert "think" not in calls[-1][2] and p.think_off is False
