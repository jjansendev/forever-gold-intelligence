"""A12: streaming from Anthropic (SSE), OpenAI-compatible (SSE) and Ollama (NDJSON) with the standard library, and
the safe design: the streamed text is only a draft; the grounded answer replaces it."""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel.advisor.advisor import Advisor, ModelTurn  # noqa: E402
from goldintel.advisor.grounding import tool_numbers  # noqa: E402
from goldintel.advisor.providers import (AnthropicProvider, OllamaProvider, OpenAICompatibleProvider,  # noqa: E402
                                         _ThinkFilter)
from goldintel.advisor.streaming import Job, Jobs, iter_sse, urllib_stream  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.sources.http import HttpError  # noqa: E402


def lines(*xs: str):
    return lambda method, url, headers, body, timeout: iter([x.encode() + b"\n" for x in xs])


def sse(*events: dict) -> list[str]:
    out = []
    for e in events:
        out += [f"event: {e.get('type', 'message')}", "data: " + json.dumps(e), ""]
    return out


def test_iter_sse_parses_events_comments_and_multiline_data():
    got = list(iter_sse([b": ping\n", b"event: a\n", b"data: one\n", b"data: two\n", b"\n", b"data: x\n"]))
    assert got == [("a", "one\ntwo"), ("message", "x")]


def test_anthropic_stream_text_tools_and_usage():
    seen = []
    t = lines(*sse({"type": "message_start", "message": {"usage": {"input_tokens": 120}}},
                   {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
                   {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu1",
                                                                                  "name": "list_flips"}},
                   {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"lim"}},
                   {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "it\": 3}"}},
                   {"type": "message_delta", "usage": {"output_tokens": 9}}, {"type": "message_stop"}))
    turn = AnthropicProvider(api_key="k", model="m", stream_transport=t).stream("sys", [{"role": "user", "content": "q"}],
                                                                                 [], seen.append)
    assert seen == ["Hel", "lo"] and turn.text == "Hello"
    assert turn.tool_calls == [{"id": "tu1", "name": "list_flips", "input": {"limit": 3}}]
    assert turn.usage == {"input": 120, "output": 9}


def test_anthropic_stream_error_event_raises():
    t = lines(*sse({"type": "error", "error": {"type": "overloaded_error"}}))
    with pytest.raises(HttpError):
        AnthropicProvider(api_key="k", stream_transport=t).stream("s", [{"role": "user", "content": "q"}], [], print)


def test_openai_stream_deltas_tool_calls_and_usage():
    seen = []
    chunks = [{"choices": [{"delta": {"content": "Buy "}}]}, {"choices": [{"delta": {"content": "Vial"}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "list_",
                                                                                         "arguments": "{\"li"}}]}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "farms", "arguments": "mit\":2}"}}]}}]},
              {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 4}}]
    t = lines(*[x for c in chunks for x in ("data: " + json.dumps(c), "")], "data: [DONE]", "")
    turn = OpenAICompatibleProvider(api_key="k", model="m", base_url="https://example.test/v1",
                                    stream_transport=t).stream("sys", [{"role": "user", "content": "q"}], [], seen.append)
    assert "".join(seen) == "Buy Vial" == turn.text
    assert turn.tool_calls == [{"id": "c1", "name": "list_farms", "input": {"limit": 2}}]
    assert turn.usage == {"input": 50, "output": 4}


def test_ollama_stream_ndjson_hides_think_block():
    seen = []
    rows = [{"message": {"content": "<thi"}}, {"message": {"content": "nk>secret</think>Hi "}},
            {"message": {"content": "there"}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "list_crafts", "arguments": {"limit": 1}}}]}},
            {"done": True, "prompt_eval_count": 300, "eval_count": 12}]
    t = lines(*[json.dumps(r) for r in rows])
    turn = OllamaProvider(model="m", url="http://localhost:9", stream_transport=t).stream(
        "sys", [{"role": "user", "content": "q"}], [], seen.append)
    assert "".join(seen) == "Hi there" and "secret" not in "".join(seen)
    assert turn.text == "Hi there" and turn.tool_calls[0]["name"] == "list_crafts"
    assert turn.usage == {"input": 300, "output": 12}


def test_think_filter_passes_plain_text_through():
    seen = []
    f = _ThinkFilter(seen.append)
    for part in ("a <", "b", " <thinkx"):
        f.feed(part)
    assert "".join(seen).startswith("a <b")


class _SSEHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if self.path == "/bad":
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error": "does not support tools"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(3):
            self.wfile.write(f"data: {i}\n\n".encode())
            self.wfile.flush()

    def log_message(self, *a):
        pass


def test_urllib_stream_reads_lines_and_raises_on_http_errors():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _SSEHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        got = list(iter_sse(urllib_stream("POST", base + "/ok", {}, b"{}", 5)))
        assert [d for _, d in got] == ["0", "1", "2"]
        with pytest.raises(HttpError) as e:
            list(urllib_stream("POST", base + "/bad", {}, b"{}", 5))
        assert e.value.status == 400 and b"support" in e.value.body
    finally:
        srv.shutdown()


# ── the advisor: draft while streaming, grounded answer at the end ─────────────────────────────────────
class StreamingFake:
    """Streams an answer with one grounded and one invented figure."""
    supports_tools = True

    def __init__(self):
        self.streamed = 0

    def complete(self, system, messages, tools):           # pragma: no cover - the streaming path is used
        raise AssertionError("complete() called while streaming")

    def stream(self, system, messages, tools, on_text):
        self.streamed += 1
        data = messages[-1]["content"]
        for part in ("1. **Sample Vial**: a steady flip.\n\n", "2. **Moon**: buy 450 units for 99g, ROI 900%."):
            on_text(part)
        assert "DATA ALREADY FETCHED" in data
        return ModelTurn("1. **Sample Vial**: a steady flip, recheck the listings before buying anything at all.\n\n"
                         "2. **Moon**: buy 450 units for 99g, ROI 900%.", [], {"input": 1000, "output": 40})


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    s = Services(SQLiteRepository(build(str(tmp_path_factory.mktemp("st") / "s.db"))))
    yield s
    s.repo.close()


def test_advisor_streams_a_draft_then_returns_the_grounded_answer(svc):
    events = []
    fake = StreamingFake()
    r = Advisor(svc, fake).ask("What are the best flips?", character_id=1,
                               on_progress=lambda stage, info: events.append((stage, info)))
    stages = [e[0] for e in events]
    assert stages[0] == "tools" and "draft" in stages and stages[-1] == "done"
    assert stages.index("checking") > max(i for i, s in enumerate(stages) if s == "draft")
    drafts = [i["text"] for s, i in events if s == "draft"]
    assert "450 units" in drafts[-1]                                    # the draft is what the model wrote ...
    assert "450 units" not in r["answer"] and "Moon" not in r["answer"]  # ... the final answer is grounded
    assert r["grounding"]["removed_suggestions"] == 1 and r["metrics"]["streamed"] is True
    assert r["metrics"]["tokens"] == {"input": 1000, "output": 40} and fake.streamed == 1


def test_job_view_marks_unchecked_draft_figures_and_drops_the_draft_when_done():
    j = Job("c")
    j.draft = "Sell for 99g at ROI 24%."
    j.facts = tool_numbers([{"roi": 0.24}])
    v = j.view()
    assert v["draft"] == "Sell for 99g [unverified] at ROI 24%." and v["draft_note"]
    j.done, j.result = True, {"answer": "final"}
    assert j.view()["draft"] is None and j.view()["result"] == {"answer": "final"}


def test_jobs_run_in_the_background_and_report_errors():
    jobs = Jobs()

    def run(progress):
        progress("tools", {"tools": ["list_flips"]})
        progress("draft", {"text": "hi"})
        return {"answer": "ok"}
    j = jobs.start("c1", run)
    bad = jobs.start("c2", lambda progress: 1 / 0)
    for _ in range(100):
        if j.done and bad.done:
            break
        time.sleep(0.01)
    assert jobs.get(j.id).view()["result"] == {"answer": "ok"} and j.tools == ["list_flips"]
    assert bad.view()["error"] == "division by zero" and bad.view()["done"] is True
    assert jobs.get("nope") is None
