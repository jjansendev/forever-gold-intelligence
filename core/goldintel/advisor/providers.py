"""Model providers.

Choose the provider in the dashboard (Settings -> AI model) or with environment variables:
  GOLDINTEL_LLM_PROVIDER = ollama | anthropic | openai | none (default none -> rule-based advisor)
  Ollama (free, local): GOLDINTEL_OLLAMA_URL (default http://localhost:11434), GOLDINTEL_OLLAMA_MODEL,
    GOLDINTEL_OLLAMA_CTX (context window in tokens, default 16384)
  ANTHROPIC_API_KEY, GOLDINTEL_ANTHROPIC_MODEL (default claude-sonnet-5-5)
  OPENAI_API_KEY, GOLDINTEL_OPENAI_BASE_URL (default https://api.openai.com/v1), GOLDINTEL_OPENAI_MODEL
API keys are only ever read from the environment / private settings.env, never stored in the database.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from ..sources.http import HttpClient, HttpError
from .model import ModelTurn, ToolsUnsupported
from .streaming import iter_sse, urllib_stream

import logging
_log = logging.getLogger("goldintel.advisor")
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


def clean(text: str | None) -> str:
    """Remove reasoning blocks some local models emit inline."""
    return _THINK.sub("", text or "").strip()


def _usage(inp, out) -> dict | None:
    """Token counts as the provider reported them (None when it didn't)."""
    u = {k: int(v) for k, v in (("input", inp), ("output", out)) if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return u or None


def streaming_enabled() -> bool:
    """GOLDINTEL_LLM_STREAM=0 turns streaming off (the plain request is always the fallback)."""
    return os.environ.get("GOLDINTEL_LLM_STREAM", "1") != "0"


class _ThinkFilter:
    """Passes streamed text on, holding back a <think>...</think> block some local models emit first."""

    def __init__(self, on_text) -> None:
        self.on_text, self.buf, self.inside = on_text, "", False

    def feed(self, s: str) -> None:
        self.buf += s
        while self.buf:
            if self.inside:
                i = self.buf.find("</think>")
                if i < 0:
                    self.buf = self.buf[-8:]
                    return
                self.buf, self.inside = self.buf[i + 8:].lstrip(), False
                continue
            i = self.buf.find("<think>")
            if i < 0:
                keep = next((k for k in range(min(7, len(self.buf)), 0, -1) if "<think>".startswith(self.buf[-k:])), 0)
                out, self.buf = (self.buf[:-keep], self.buf[-keep:]) if keep else (self.buf, "")
                if out:
                    self.on_text(out)
                return
            if i:
                self.on_text(self.buf[:i])
            self.buf, self.inside = self.buf[i + 7:], True


class AnthropicProvider:
    URL = "https://api.anthropic.com/v1/messages"

    STREAM_TIMEOUT = 120

    def __init__(self, http: HttpClient | None = None, api_key: str | None = None, model: str | None = None,
                 stream_transport=None) -> None:
        self.http = http or HttpClient(timeout=120)
        self.key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        self.model = model or os.environ.get("GOLDINTEL_ANTHROPIC_MODEL", "claude-sonnet-5-5")
        self.stream_transport = stream_transport or urllib_stream
        self.streaming = streaming_enabled()
        if not self.key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")

    def _payload(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        msgs: list[dict] = []
        for m in messages:
            if m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)
                else:
                    msgs.append({"role": "user", "content": [block]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                content = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                    {"type": "tool_use", "id": t["id"], "name": t["name"], "input": t.get("input") or {}}
                    for t in m["tool_calls"]]
                msgs.append({"role": "assistant", "content": content})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        return {"model": self.model, "max_tokens": 2000, "system": system, "messages": msgs, "tools": tools}

    def _headers(self) -> dict:
        return {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        body = json.dumps(self._payload(system, messages, tools)).encode()
        r = self.http.request("POST", self.URL, body=body, headers=self._headers()).json()
        text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "input": b.get("input") or {}}
                 for b in r.get("content", []) if b.get("type") == "tool_use"]
        u = r.get("usage") or {}
        return ModelTurn(text, calls, _usage(u.get("input_tokens"), u.get("output_tokens")))

    def stream(self, system: str, messages: list[dict], tools: list[dict], on_text) -> ModelTurn:
        """The Messages API with "stream": true (server-sent events): text deltas go to on_text as they come."""
        body = json.dumps({**self._payload(system, messages, tools), "stream": True}).encode()
        blocks: dict[int, dict] = {}
        usage: dict = {}
        for _ev, data in iter_sse(self.stream_transport("POST", self.URL, self._headers(), body, self.STREAM_TIMEOUT)):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            t = d.get("type")
            if t == "message_start":
                usage["input"] = ((d.get("message") or {}).get("usage") or {}).get("input_tokens")
            elif t == "content_block_start":
                b = d.get("content_block") or {}
                blocks[d.get("index", len(blocks))] = {"type": b.get("type"), "text": b.get("text") or "",
                                                       "id": b.get("id"), "name": b.get("name"), "json": ""}
            elif t == "content_block_delta":
                b = blocks.setdefault(d.get("index", 0), {"type": "text", "text": "", "json": ""})
                delta = d.get("delta") or {}
                if delta.get("type") == "text_delta":
                    b["text"] += delta.get("text", "")
                    on_text(delta.get("text", ""))
                elif delta.get("type") == "input_json_delta":
                    b["json"] += delta.get("partial_json", "")
            elif t == "message_delta":
                usage["output"] = (d.get("usage") or {}).get("output_tokens")
            elif t == "error":
                raise HttpError(529 if "overloaded" in data else 500, self.URL, data.encode()[:2000])
        text = "".join(b["text"] for _, b in sorted(blocks.items()) if b.get("type") == "text")
        calls = []
        for _, b in sorted(blocks.items()):
            if b.get("type") == "tool_use":
                try:
                    args = json.loads(b["json"] or "{}")
                except ValueError:
                    args = {}
                calls.append({"id": b["id"], "name": b["name"], "input": args})
        return ModelTurn(text, calls, _usage(usage.get("input"), usage.get("output")))


class OpenAICompatibleProvider:
    STREAM_TIMEOUT = 120

    def __init__(self, http: HttpClient | None = None, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None, stream_transport=None) -> None:
        self.http = http or HttpClient(timeout=120)
        self.stream_transport = stream_transport or urllib_stream
        self.streaming = streaming_enabled()
        self.key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model = model or os.environ.get("GOLDINTEL_OPENAI_MODEL", "gpt-4o-mini")
        self.base = (base_url or os.environ.get("GOLDINTEL_OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        if not self.key:
            raise RuntimeError("OPENAI_API_KEY is not set")

    def _payload(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        msgs: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                msgs.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                    {"id": t["id"], "type": "function",
                     "function": {"name": t["name"], "arguments": json.dumps(t.get("input") or {})}}
                    for t in m["tool_calls"]]})
            elif m["role"] == "tool":
                msgs.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                 "parameters": t["input_schema"]}} for t in tools]
        payload: dict = {"model": self.model, "messages": msgs}
        if fns:
            payload["tools"] = fns
        return payload

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}", "content-type": "application/json"}

    def _tools_error(self, e: HttpError, tools: list[dict]) -> None:
        if tools and e.status == 400 and b"support" in (e.body or b"") and b"tool" in (e.body or b""):
            raise ToolsUnsupported(self.model) from None

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        payload = self._payload(system, messages, tools)
        try:
            r = self.http.request("POST", f"{self.base}/chat/completions", body=json.dumps(payload).encode(),
                                  headers=self._headers()).json()
        except HttpError as e:
            self._tools_error(e, tools)
            raise
        msg = r["choices"][0]["message"]
        calls = []
        for t in msg.get("tool_calls") or []:
            try:
                args = json.loads(t["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": t["id"], "name": t["function"]["name"], "input": args})
        u = r.get("usage") or {}
        return ModelTurn(clean(msg.get("content")), calls, _usage(u.get("prompt_tokens"), u.get("completion_tokens")))

    def stream(self, system: str, messages: list[dict], tools: list[dict], on_text) -> ModelTurn:
        """Chat completions with "stream": true (server-sent events, 'data: {...}' ... 'data: [DONE]')."""
        payload = {**self._payload(system, messages, tools), "stream": True}
        parts: list[str] = []
        calls: dict[int, dict] = {}
        usage: dict = {}
        think = _ThinkFilter(on_text)
        try:
            for _ev, data in iter_sse(self.stream_transport("POST", f"{self.base}/chat/completions", self._headers(),
                                                            json.dumps(payload).encode(), self.STREAM_TIMEOUT)):
                if data.strip() == "[DONE]":
                    break
                try:
                    d = json.loads(data)
                except ValueError:
                    continue
                if d.get("usage"):
                    usage = d["usage"]
                for ch in d.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if delta.get("content"):
                        parts.append(delta["content"])
                        think.feed(delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", len(calls)), {"id": None, "name": "", "args": ""})
                        c["id"] = tc.get("id") or c["id"]
                        fn = tc.get("function") or {}
                        c["name"] += fn.get("name") or ""
                        c["args"] += fn.get("arguments") or ""
        except HttpError as e:
            self._tools_error(e, tools)
            raise
        out = []
        for i, c in sorted(calls.items()):
            try:
                args = json.loads(c["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            out.append({"id": c["id"] or f"call_{i}", "name": c["name"], "input": args})
        return ModelTurn(clean("".join(parts)), out, _usage(usage.get("prompt_tokens"), usage.get("completion_tokens")))


def system_memory_gb() -> float | None:
    """Physical memory of this computer (the server runs on the user's own Mac)."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (ValueError, OSError, AttributeError):
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            class MemStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MemStatus()
            m.dwLength = ctypes.sizeof(MemStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
        except (OSError, AttributeError):
            return None
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3).stdout
        return int(out.strip()) / 1024 ** 3
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def recommended_model(mem_gb: float | None) -> str:
    """Largest Qwen 3 model that leaves room for WoW and the rest of the Mac."""
    if mem_gb is None or mem_gb < 15:
        return "qwen3:8b"
    if mem_gb < 47:
        return "qwen3:14b"
    return "qwen3:32b"


class OllamaProvider(OpenAICompatibleProvider):
    """Free local models through Ollama's native chat API (http://localhost:11434/api/chat).

    The native API is used instead of the OpenAI-compatible one because it lets us set the context
    window: Ollama's default (a few thousand tokens) silently cuts off the market data the advisor
    sends, and a model that can't see the data starts inventing numbers."""
    DEFAULT_MODEL = "qwen3:8b"     # Qwen models have reliable tool-call parsing in Ollama
    STREAM_TIMEOUT = 600
    CONTEXT_TOKENS = 16384
    KEEP_ALIVE = "30m"

    def __init__(self, http: HttpClient | None = None, model: str | None = None, url: str | None = None,
                 status_http: HttpClient | None = None, stream_transport=None) -> None:
        self.status_http = status_http or HttpClient(timeout=5, retries=0)
        self.root = (url or os.environ.get("GOLDINTEL_OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        super().__init__(http or HttpClient(timeout=600, retries=0), api_key="ollama",
                         model=model or os.environ.get("GOLDINTEL_OLLAMA_MODEL", self.DEFAULT_MODEL),
                         base_url=f"{self.root}/v1", stream_transport=stream_transport)
        self.num_ctx = int(os.environ.get("GOLDINTEL_OLLAMA_CTX", self.CONTEXT_TOKENS))
        self.supports_tools = True
        self.think_off = os.environ.get("GOLDINTEL_OLLAMA_THINK", "0") != "1"

    def installed_models(self) -> list[str]:
        doc = self.status_http.get_json(f"{self.root}/api/tags")
        return sorted(m.get("name", "") for m in doc.get("models", []) if m.get("name"))

    def _ollama_payload(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        msgs: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": [
                    {"function": {"name": t["name"], "arguments": t.get("input") or {}}} for t in m["tool_calls"]]})
            elif m["role"] == "tool":
                msgs.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        # think=False: Qwen3 and other "thinking" models otherwise write a long hidden reasoning first
        # (several times the answer's length) on every turn. keep_alive: Ollama unloads a model after 5
        # idle minutes and reloading a 14B one costs seconds on the next question.
        payload = {"model": self.model, "messages": msgs, "stream": False, "keep_alive": self.KEEP_ALIVE,
                   "options": {"num_ctx": self.num_ctx, "temperature": 0.2}}
        if self.think_off:
            payload["think"] = False
        if tools:
            payload["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                                  "parameters": t["input_schema"]}} for t in tools]
        return payload

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        payload = self._ollama_payload(system, messages, tools)
        import time as _time
        t0 = _time.monotonic()
        try:
            r = self.http.request("POST", f"{self.root}/api/chat", body=json.dumps(payload).encode(),
                                  headers={"content-type": "application/json"}).json()
        except HttpError as e:
            body = (e.body or b"").lower()
            if e.status == 400 and b"think" in body and self.think_off:
                self.think_off = False                 # model or Ollama version without the switch
                return self.complete(system, messages, tools)
            if tools and e.status == 400 and b"support" in body and b"tool" in body:
                raise ToolsUnsupported(self.model) from None
            raise
        pe, ev = (r.get("prompt_eval_duration") or 0) / 1e9, (r.get("eval_duration") or 0) / 1e9
        _log.info("ollama %s: %.1fs (load %.1fs, prompt %s tok in %.1fs, answer %s tok in %.1fs = %.1f tok/s)",
                  self.model, _time.monotonic() - t0, (r.get("load_duration") or 0) / 1e9, r.get("prompt_eval_count"),
                  pe, r.get("eval_count"), ev, (r.get("eval_count") or 0) / ev if ev else 0)
        msg = r.get("message") or {}
        calls = []
        for i, t in enumerate(msg.get("tool_calls") or []):
            fn = t.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except json.JSONDecodeError:
                    args = {}
            calls.append({"id": t.get("id") or f"call_{i}", "name": fn.get("name", ""), "input": args})
        return ModelTurn(clean(msg.get("content")), calls, _usage(r.get("prompt_eval_count"), r.get("eval_count")))

    def stream(self, system: str, messages: list[dict], tools: list[dict], on_text) -> ModelTurn:
        """Ollama's native chat with "stream": true: one JSON object per line, the last with "done": true."""
        payload = self._ollama_payload(system, messages, tools)
        payload["stream"] = True
        parts: list[str] = []
        calls: list[dict] = []
        last: dict = {}
        think = _ThinkFilter(on_text)
        try:
            for line in self.stream_transport("POST", f"{self.root}/api/chat", {"content-type": "application/json"},
                                              json.dumps(payload).encode(), self.STREAM_TIMEOUT):
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("error"):
                    raise HttpError(500, f"{self.root}/api/chat", str(d["error"]).encode()[:2000])
                msg = d.get("message") or {}
                if msg.get("content"):
                    parts.append(msg["content"])
                    think.feed(msg["content"])
                for t in msg.get("tool_calls") or []:
                    fn = t.get("function") or {}
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args or "{}")
                        except json.JSONDecodeError:
                            args = {}
                    calls.append({"id": t.get("id") or f"call_{len(calls)}", "name": fn.get("name", ""), "input": args})
                if d.get("done"):
                    last = d
                    break
        except HttpError as e:
            body = (e.body or b"").lower()
            if e.status == 400 and b"think" in body and self.think_off:
                self.think_off = False
                return self.stream(system, messages, tools, on_text)
            if tools and e.status == 400 and b"support" in body and b"tool" in body:
                raise ToolsUnsupported(self.model) from None
            raise
        return ModelTurn(clean("".join(parts)), calls, _usage(last.get("prompt_eval_count"), last.get("eval_count")))


def provider_from_settings(repo=None):
    """Dashboard setting `llm` wins; environment variables are the fallback. A cloud provider is used only
    while cloud AI is allowed (privacy.cloud_llm, GOLDINTEL_NO_CLOUD_LLM; GI-086)."""
    from ..privacy import cloud_llm_allowed, is_cloud
    cfg = (repo.get_setting("llm") if repo is not None else None) or {}
    p = (cfg.get("provider") or os.environ.get("GOLDINTEL_LLM_PROVIDER", "none")).lower()
    model = cfg.get("model") or None
    if is_cloud(p) and not cloud_llm_allowed(repo):
        return None
    if p == "ollama":
        return OllamaProvider(model=model, url=cfg.get("url"))
    if p == "anthropic":
        return AnthropicProvider(model=model)
    if p == "openai":
        return OpenAICompatibleProvider(model=model)
    return None


def provider_status(repo, status_http: HttpClient | None = None) -> dict:
    """What the advisor will use, and for Ollama whether it is running and the model installed."""
    from ..privacy import CLOUD_LLM_DISCLOSURE, cloud_llm_allowed, is_cloud
    cfg = repo.get_setting("llm") or {}
    p = (cfg.get("provider") or os.environ.get("GOLDINTEL_LLM_PROVIDER", "none")).lower()
    out = {"provider": p, "model": cfg.get("model"), "ready": p == "none", "note": "",
           "cloud": is_cloud(p), "cloud_allowed": cloud_llm_allowed(repo), "disclosure": CLOUD_LLM_DISCLOSURE}
    if is_cloud(p) and not out["cloud_allowed"]:
        out["note"] = "Cloud AI providers are turned off (privacy): the advisor uses its rule-based answers."
        return out
    if p == "ollama":
        prov = OllamaProvider(model=cfg.get("model"), url=cfg.get("url"), status_http=status_http)
        out["model"] = prov.model
        mem = system_memory_gb()
        out["memory_gb"] = round(mem) if mem else None
        out["recommended_model"] = recommended_model(mem)
        try:
            models = prov.installed_models()
            out["installed_models"] = models
            out["running"] = True
            out["ready"] = prov.model in models or f"{prov.model}:latest" in models
            out["note"] = "" if out["ready"] else f"Model not installed. Run: ollama pull {prov.model}"
        except (HttpError, OSError) as e:
            out["running"] = False
            out["note"] = f"Ollama isn't running at {prov.root}. Install it from ollama.com and open it."
            out["error"] = str(e)
    elif p == "anthropic":
        out["ready"] = bool(os.environ.get("ANTHROPIC_API_KEY"))
        out["note"] = "" if out["ready"] else "Add ANTHROPIC_API_KEY to settings.env"
    elif p == "openai":
        out["ready"] = bool(os.environ.get("OPENAI_API_KEY"))
        out["note"] = "" if out["ready"] else "Add OPENAI_API_KEY to settings.env"
    return out

