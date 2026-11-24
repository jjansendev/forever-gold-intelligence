"""Model providers.

Choose the provider in the dashboard (Settings -> AI model) or with environment variables:
  GOLDINTEL_LLM_PROVIDER = ollama | anthropic | openai | none (default none -> rule-based advisor)
  Ollama (free, local): GOLDINTEL_OLLAMA_URL (default http://localhost:11434), GOLDINTEL_OLLAMA_MODEL
  ANTHROPIC_API_KEY, GOLDINTEL_ANTHROPIC_MODEL (default claude-sonnet-5-5)
  OPENAI_API_KEY, GOLDINTEL_OPENAI_BASE_URL (default https://api.openai.com/v1), GOLDINTEL_OPENAI_MODEL
API keys are only ever read from the environment / private settings.env, never stored in the database.
"""
from __future__ import annotations

import json
import os
import re

from ..sources.http import HttpClient, HttpError
from .advisor import ModelTurn

_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


class ToolsUnsupported(RuntimeError):
    """The selected model can't call tools; the advisor falls back to context mode."""


def clean(text: str | None) -> str:
    """Remove reasoning blocks some local models emit inline."""
    return _THINK.sub("", text or "").strip()


class AnthropicProvider:
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, http: HttpClient | None = None, api_key: str | None = None, model: str | None = None) -> None:
        self.http = http or HttpClient(timeout=120)
        self.key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        self.model = model or os.environ.get("GOLDINTEL_ANTHROPIC_MODEL", "claude-sonnet-5-5")
        if not self.key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        msgs = []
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
        body = json.dumps({"model": self.model, "max_tokens": 2000, "system": system, "messages": msgs,
                           "tools": tools}).encode()
        r = self.http.request("POST", self.URL, body=body, headers={
            "x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}).json()
        text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "input": b.get("input") or {}}
                 for b in r.get("content", []) if b.get("type") == "tool_use"]
        return ModelTurn(text, calls)


class OpenAICompatibleProvider:
    def __init__(self, http: HttpClient | None = None, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None) -> None:
        self.http = http or HttpClient(timeout=120)
        self.key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model = model or os.environ.get("GOLDINTEL_OPENAI_MODEL", "gpt-4o-mini")
        self.base = (base_url or os.environ.get("GOLDINTEL_OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        if not self.key:
            raise RuntimeError("OPENAI_API_KEY is not set")

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        msgs = [{"role": "system", "content": system}]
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
        payload = {"model": self.model, "messages": msgs}
        if fns:
            payload["tools"] = fns
        try:
            r = self.http.request("POST", f"{self.base}/chat/completions", body=json.dumps(payload).encode(),
                                  headers={"Authorization": f"Bearer {self.key}", "content-type": "application/json"}).json()
        except HttpError as e:
            if fns and e.status == 400 and b"support" in (e.body or b"") and b"tool" in (e.body or b""):
                raise ToolsUnsupported(self.model) from None
            raise
        msg = r["choices"][0]["message"]
        calls = []
        for t in msg.get("tool_calls") or []:
            try:
                args = json.loads(t["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": t["id"], "name": t["function"]["name"], "input": args})
        return ModelTurn(clean(msg.get("content")), calls)


class OllamaProvider(OpenAICompatibleProvider):
    """Free local models through Ollama's OpenAI-compatible API (http://localhost:11434/v1).
    Ollama ignores the API key, but the client must send one."""
    DEFAULT_MODEL = "qwen3:8b"     # Qwen models have reliable tool-call parsing in Ollama

    def __init__(self, http: HttpClient | None = None, model: str | None = None, url: str | None = None,
                 status_http: HttpClient | None = None) -> None:
        self.status_http = status_http or HttpClient(timeout=5, retries=0)
        self.root = (url or os.environ.get("GOLDINTEL_OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        super().__init__(http or HttpClient(timeout=600, retries=0), api_key="ollama",
                         model=model or os.environ.get("GOLDINTEL_OLLAMA_MODEL", self.DEFAULT_MODEL),
                         base_url=f"{self.root}/v1")
        self.supports_tools = True

    def installed_models(self) -> list[str]:
        doc = self.status_http.get_json(f"{self.root}/api/tags")
        return sorted(m.get("name", "") for m in doc.get("models", []) if m.get("name"))


def provider_from_settings(repo=None):
    """Dashboard setting `llm` wins; environment variables are the fallback."""
    cfg = (repo.get_setting("llm") if repo is not None else None) or {}
    p = (cfg.get("provider") or os.environ.get("GOLDINTEL_LLM_PROVIDER", "none")).lower()
    model = cfg.get("model") or None
    if p == "ollama":
        return OllamaProvider(model=model, url=cfg.get("url"))
    if p == "anthropic":
        return AnthropicProvider(model=model)
    if p == "openai":
        return OpenAICompatibleProvider(model=model)
    return None


def provider_status(repo, status_http: HttpClient | None = None) -> dict:
    """What the advisor will use, and for Ollama whether it is running and the model installed."""
    cfg = repo.get_setting("llm") or {}
    p = (cfg.get("provider") or os.environ.get("GOLDINTEL_LLM_PROVIDER", "none")).lower()
    out = {"provider": p, "model": cfg.get("model"), "ready": p == "none", "note": ""}
    if p == "ollama":
        prov = OllamaProvider(model=cfg.get("model"), url=cfg.get("url"), status_http=status_http)
        out["model"] = prov.model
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


def provider_from_env():
    p = os.environ.get("GOLDINTEL_LLM_PROVIDER", "none").lower()
    if p == "anthropic":
        return AnthropicProvider()
    if p == "openai":
        return OpenAICompatibleProvider()
    return None
