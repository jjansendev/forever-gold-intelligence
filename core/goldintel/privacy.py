"""What leaves this computer, and the switches for it (GI-086). docs/PRIVACY.md is the user-facing version.

Outbound connections, all made by the app (the addon has no network access):
  * the shared data repo on GitHub (hourly Blizzard snapshots) and the GitHub releases API (update checks):
    downloads only, no account and no data of yours sent; GitHub sees your IP address;
  * auctionhouse.fyi, Everloot, Blizzard's API (with your own key), YouTube (guide search, with your own
    key): downloads of public data; each request names an item/region/channel, nothing about you;
  * Discord (only if you set a webhook): the deal alerts you turned on;
  * a cloud AI provider (only if you choose Claude or an OpenAI-compatible service in Settings -> AI model):
    see CLOUD_LLM_DISCLOSURE. Ollama runs on this computer and sends nothing out.

Switches: Settings -> AI model -> "Allow cloud AI providers" (setting ``privacy.cloud_llm``) or the
environment variable GOLDINTEL_NO_CLOUD_LLM=1 turn cloud providers off; the advisor then answers with its
rule-based mode (or Ollama). Other players' names from auction mail are never stored: only a salted hash.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import urllib.parse

CLOUD_LLM_DISCLOSURE = (
    "With a cloud AI provider, each question you ask the advisor is sent to that company together with the "
    "Gold Intel data needed to answer it: market prices and history of the items involved, your selected "
    "character's name, level, faction, gold, professions and recipes, recent income from your ledger, your "
    "recorded farming sessions and the last 10 messages of the conversation; the AI briefing sends that day's "
    "market facts. The provider's own terms decide how long they keep it. No API keys, file paths or other "
    "players' names are sent. Ollama keeps everything on this computer. You can turn cloud providers off below.")
CLOUD_PROVIDERS = ("anthropic", "openai")


def _local_url(url: str | None) -> bool:
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def is_cloud(provider: str, base_url: str | None = None) -> bool:
    """anthropic always; openai unless its base URL is a server on this computer (LM Studio, llama.cpp)."""
    if provider == "anthropic":
        return True
    if provider == "openai":
        return not _local_url(base_url or os.environ.get("GOLDINTEL_OPENAI_BASE_URL", "https://api.openai.com/v1"))
    return False


def cloud_llm_allowed(repo=None) -> bool:
    if os.environ.get("GOLDINTEL_NO_CLOUD_LLM") == "1":
        return False
    v = repo.get_setting("privacy.cloud_llm") if repo is not None else None
    return v is not False


def _salt(repo) -> str:
    """This database's random salt. Written without a commit of its own, so an import that needs it stays
    one transaction (set_setting would commit half an import)."""
    s = repo.get_setting("privacy_salt")
    if not s:
        repo.conn.execute("INSERT OR IGNORE INTO user_setting (key, value) VALUES ('privacy_salt', ?)",
                          (json.dumps(secrets.token_hex(16)),))
        s = repo.get_setting("privacy_salt")
    return s


def counterparty_token(repo, name) -> str | None:
    """A buyer's or seller's name from auction mail -> a salted hash ("h:" + 16 hex). The same player gives
    the same token in this database (so repeat buyers stay countable) but the name itself is not kept."""
    if not name:
        return None
    name = str(name).strip()
    if not name or name.startswith("h:"):
        return name or None
    return "h:" + hashlib.sha256(f"{_salt(repo)}:{name.lower()}".encode("utf-8")).hexdigest()[:16]


def purge_counterparty_names(repo) -> int:
    """Replace names stored by versions before this one with their tokens. Returns the rows changed."""
    rows = repo.query("SELECT mail_id, counterparty FROM auction_mail WHERE counterparty IS NOT NULL "
                      "AND counterparty NOT LIKE 'h:%'")
    for r in rows:
        repo.conn.execute("UPDATE auction_mail SET counterparty=? WHERE mail_id=?",
                          (counterparty_token(repo, r["counterparty"]), r["mail_id"]))
    repo.commit()
    return len(rows)
