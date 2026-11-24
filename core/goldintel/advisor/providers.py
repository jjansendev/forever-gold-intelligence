"""Model providers. Configure with environment variables only:

  GOLDINTEL_LLM_PROVIDER = anthropic | openai | none (default none -> rule-based advisor)
  ANTHROPIC_API_KEY, GOLDINTEL_ANTHROPIC_MODEL (default claude-sonnet-5-5)
  OPENAI_API_KEY, GOLDINTEL_OPENAI_BASE_URL (default https://api.openai.com/v1), GOLDINTEL_OPENAI_MODEL
"""
from __future__ import annotations

import json
import os

from ..sources.http import HttpClient
from .advisor import ModelTurn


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
        r = self.http.request("POST", f"{self.base}/chat/completions", body=json.dumps(
            {"model": self.model, "messages": msgs, "tools": fns}).encode(),
            headers={"Authorization": f"Bearer {self.key}", "content-type": "application/json"}).json()
        msg = r["choices"][0]["message"]
        calls = []
        for t in msg.get("tool_calls") or []:
            try:
                args = json.loads(t["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": t["id"], "name": t["function"]["name"], "input": args})
        return ModelTurn(msg.get("content") or "", calls)


def provider_from_env():
    p = os.environ.get("GOLDINTEL_LLM_PROVIDER", "none").lower()
    if p == "anthropic":
        return AnthropicProvider()
    if p == "openai":
        return OpenAICompatibleProvider()
    return None
