"""CLI: python3 -m goldintel.advisor.eval [--provider P] [--model M] [--db PATH] [--json OUT] [--only ID,ID]

Offline by default (no model). --provider runs the scenarios through a real model: ollama (local), anthropic or
openai (their keys come from the environment only, as everywhere else). Never run by the tests."""
from __future__ import annotations

import argparse
import json
import sys

from .runner import report_markdown, run
from .scenarios import SCENARIOS


def _provider(name: str | None, model: str | None):
    if not name or name == "none":
        return None
    from ..providers import AnthropicProvider, OllamaProvider, OpenAICompatibleProvider
    if name == "ollama":
        return OllamaProvider(model=model)
    if name == "anthropic":
        return AnthropicProvider(model=model)
    if name == "openai":
        return OpenAICompatibleProvider(model=model)
    raise SystemExit(f"unknown provider {name!r} (ollama | anthropic | openai | none)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="goldintel.advisor.eval", description=__doc__)
    ap.add_argument("--provider", default=None, help="run with a real model (on demand only)")
    ap.add_argument("--model", default=None)
    ap.add_argument("--db", default=None, help="a copy of this database is used instead of the built fixture")
    ap.add_argument("--json", default=None, help="write the raw results here")
    ap.add_argument("--only", default=None, help="comma-separated scenario ids")
    ap.add_argument("--title", default="Advisor evaluation")
    a = ap.parse_args(argv)
    scs = SCENARIOS
    if a.only:
        want = set(a.only.split(","))
        scs = [s for s in SCENARIOS if s["id"] in want]
    res = run(a.db, scenarios=scs, provider=_provider(a.provider, a.model))
    print(report_markdown(res, a.title))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
