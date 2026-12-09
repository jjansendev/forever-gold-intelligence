"""CLI: python3 -m goldintel.advisor.eval [--live] [--provider P] [--model M] [--db PATH] [--json OUT] [--only ID,ID]

Offline by default (no model). --provider runs the scenarios through a named model: ollama (local), anthropic or
openai (their keys come from the environment only, as everywhere else).

--live runs the same scenarios against the provider you CONFIGURED (environment / settings.env:
GOLDINTEL_LLM_PROVIDER and its key; or the `llm` setting of --settings-db) and writes the same metrics to a JSON
report (--json, default advisor-eval-live.json). With no provider or no key configured it prints why and exits 0
without running anything. The key is never printed and never written to the report. Never run by the tests."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .runner import report_markdown, run
from .scenarios import SCENARIOS

KEY_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")
LIVE_REPORT = "advisor-eval-live.json"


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


def configured_provider(settings_db: str | None = None):
    """(provider, None) for the provider the user configured, or (None, why it can't be used). Never raises for a
    missing key; never returns or prints the key."""
    from ..providers import provider_from_settings
    repo = None
    try:
        if settings_db:
            import sqlite3

            class _Settings:                          # read-only: the user's database is never written
                def __init__(self, path: str) -> None:
                    self.c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)

                def get_setting(self, key: str):
                    row = self.c.execute("SELECT value FROM user_setting WHERE key=?", (key,)).fetchone()
                    try:
                        return json.loads(row[0]) if row and row[0] is not None else None
                    except ValueError:
                        return None
            repo = _Settings(settings_db)
        prov = provider_from_settings(repo)
    except RuntimeError as e:                         # "<PROVIDER>_API_KEY is not set"
        return None, f"the configured provider has no key ({e})"
    except Exception as e:  # noqa: BLE001 - an unreadable settings database is a reason to skip, not a crash
        return None, f"the provider settings can't be read ({type(e).__name__})"
    if prov is None:
        return None, ("no AI provider is configured (set GOLDINTEL_LLM_PROVIDER and its key in the environment or "
                      "settings.env, or pass --settings-db), or cloud providers are turned off")
    probe = getattr(prov, "installed_models", None)
    if callable(probe):                               # a local model: is it running?
        try:
            probe()
        except Exception as e:  # noqa: BLE001
            return None, f"the local model server isn't reachable ({type(e).__name__})"
    return prov, None


def redact(text: str) -> str:
    """Defence in depth: no configured key value may appear in anything this command writes or prints."""
    for k in KEY_ENV:
        v = os.environ.get(k)
        if v and len(v) >= 6:
            text = text.replace(v, "[redacted]")
    return text


def provider_label(prov) -> dict:
    return {"provider": type(prov).__name__, "model": str(getattr(prov, "model", "") or "") or None}


def main(argv: list[str] | None = None, *, provider_factory=None) -> int:
    """provider_factory (tests): returns (provider, reason) in place of configured_provider()."""
    ap = argparse.ArgumentParser(prog="goldintel.advisor.eval", description=__doc__)
    ap.add_argument("--provider", default=None, help="run with a named model (on demand only)")
    ap.add_argument("--live", action="store_true", help="run with the provider you configured; writes a JSON report")
    ap.add_argument("--settings-db", default=None, help="--live: read the `llm` setting from this database (read-only)")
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
    if a.live:
        prov, why = (provider_factory or configured_provider)(a.settings_db)
        if prov is None:
            print(redact(f"Live advisor evaluation skipped: {why}. Nothing was run."))
            return 0
        label = provider_label(prov)
        t0 = time.time()
        res = run(a.db, scenarios=scs, provider=prov)
        res["live"] = {**label, "started_at": int(t0), "seconds": round(time.time() - t0, 1),
                       "scenarios": len(scs), "note": "answers written by the configured model; the key is not stored"}
        out = a.json or LIVE_REPORT
        with open(out, "w", encoding="utf-8") as f:
            f.write(redact(json.dumps(res, indent=1, default=str)))
        print(redact(report_markdown(res, f"{a.title} (live: {label['provider']} {label['model'] or ''})".rstrip())))
        print(f"JSON report: {out}")
        return 0
    res = run(a.db, scenarios=scs, provider=_provider(a.provider, a.model))
    print(report_markdown(res, a.title))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
