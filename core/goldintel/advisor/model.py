"""What a model returns, shared by the advisor and the providers (no import cycle between them)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[dict] = field(default_factory=list)   # [{"id","name","input"}]
    usage: dict | None = None                               # {"input": tokens, "output": tokens} when reported


class ToolsUnsupported(RuntimeError):
    """The selected model can't call tools; the advisor falls back to context mode."""
