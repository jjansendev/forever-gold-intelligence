"""What leaves this computer, and the switches for it (GI-086). docs/PRIVACY.md is the user-facing version.

Outbound connections, all made by the app (the addon has no network access):
  * the shared data repo on GitHub (hourly Blizzard snapshots) and the GitHub releases API (update checks):
    downloads only, no account and no data of yours sent; GitHub sees your IP address;
  * auctionhouse.fyi, Everloot, Blizzard's API (with your own key), YouTube (guide search, with your own
    key): downloads of public data; each request names an item/region/channel, nothing about you;
  * Umbral Market and TSM's public data (sources/external_sales.py; only when turned on, both off by default):
    downloads of TSM's sales figures; each request names a region (and for Umbral a ruleset letter and faction),
    nothing about you; the figures are never sent anywhere;
  * Discord (only if you set a webhook): the deal alerts you turned on;
  * the shared-sales collector (Gold Intel's own Cloudflare Worker by default; sources/shared_sales.py): downloads of pooled
    sales totals, and, only with "Share my sales" ticked, your own sale totals per house, item and UTC day
    (units, gross copper) under a random install id: no characters, buyers, gold or times; and only with
    "Share my gap scans" ticked, per complete addon scan taken 20+ minutes after Blizzard's last update of the
    house: its time and per item the lowest price, units and listings seen (public auction data);
  * a cloud AI provider (only if you choose Claude or an OpenAI-compatible service in Settings -> AI model):
    see CLOUD_LLM_DISCLOSURE. Ollama runs on this computer and sends nothing out.

Switches: Settings -> AI model -> "Allow cloud AI providers" (setting ``privacy.cloud_llm``) or the
environment variable GOLDINTEL_NO_CLOUD_LLM=1 turn cloud providers off; the advisor then answers with its
rule-based mode (or Ollama). Other players' names from auction mail are never stored: only a keyed hash
(HMAC with the install's secret, which is kept outside the database).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import urllib.parse

log = logging.getLogger("goldintel.privacy")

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


def _db_id(repo) -> str:
    """A random id of this database (not a secret): the same player gets different tokens in different
    databases. Written without a commit of its own, so an import that needs it stays one transaction."""
    s = repo.get_setting("privacy.id")
    if not s:
        repo.conn.execute("INSERT OR IGNORE INTO user_setting (key, value) VALUES ('privacy.id', ?)",
                          (json.dumps(secrets.token_hex(16)),))
        # the salt older versions hashed names with is no longer used: without it, their "h:" tokens can't
        # be matched against candidate names any more
        repo.conn.execute("DELETE FROM user_setting WHERE key='privacy_salt'")
        s = repo.get_setting("privacy.id")
    return s


def _key(repo) -> bytes:
    """The keyed-hash key (GB-109, decision 9): derived from the per-install secret, which lives OUTSIDE the
    database (local-auth.key, 0600, api/localauth.py). Without it, a copy of the database or of a backup
    can't be turned back into names by hashing every character name of the realm."""
    from .api.localauth import load_or_create
    secret = load_or_create(getattr(repo, "path", None))
    return hmac.new(secret.encode("utf-8"), b"gi-counterparty-v1", hashlib.sha256).digest()


TOKEN_PREFIXES = ("h:", "k:")      # h: salted hash of older versions, k: keyed hash (this version)


def counterparty_token(repo, name) -> str | None:
    """A buyer's or seller's name from auction mail -> a keyed hash ("k:" + 16 hex). The same player gives
    the same token on this install (so repeat buyers stay countable) but the name itself is not kept, and
    the token can't be reversed without the install's secret file."""
    if not name:
        return None
    name = str(name).strip()
    if not name or name.startswith(TOKEN_PREFIXES):
        return name or None
    msg = f"{_db_id(repo)}:{name.lower()}".encode("utf-8")
    return "k:" + hmac.new(_key(repo), msg, hashlib.sha256).hexdigest()[:16]


def stored_names_count(repo) -> int:
    return repo.one("SELECT COUNT(*) n FROM auction_mail WHERE counterparty IS NOT NULL "
                    "AND counterparty NOT LIKE 'h:%' AND counterparty NOT LIKE 'k:%'")["n"]


def backups_with_names(repo) -> int:
    """Backups made before the last purge of names: they still contain the names (decision 9)."""
    at = repo.get_setting("privacy.names_purged_at")
    if not at or str(getattr(repo, "path", ":memory:")) == ":memory:":
        return 0
    return len(backups_before(repo.path, int(at)))


def backups_before(db_path, before_ms: int) -> list[dict]:
    from . import backup
    return [b for b in backup.list_backups(db_path) if b["created_at"] < before_ms]


def purge_counterparty_names(repo, *, purge_backups: bool = False, now_ms: int | None = None) -> int:
    """Replace names stored by older versions with keyed tokens. Returns the rows changed.

    The old rows are overwritten with SQLite's secure_delete on, so the freed space holds zeros instead of
    the names. The salt older versions hashed with is deleted too: their "h:" tokens can then no longer be
    matched against candidate names. Backups made before now still contain the names; with
    `purge_backups` (the user confirmed it) they are deleted."""
    import time
    started = now_ms if now_ms is not None else int(time.time() * 1000)
    rows = repo.query("SELECT mail_id, counterparty FROM auction_mail WHERE counterparty IS NOT NULL "
                      "AND counterparty NOT LIKE 'h:%' AND counterparty NOT LIKE 'k:%'")
    try:
        repo.conn.execute("PRAGMA secure_delete = ON")
    except sqlite3.Error as e:              # an older SQLite without it: the rows are still replaced
        log.warning("forget player names: secure_delete unavailable: %s", e)
    try:
        for r in rows:
            repo.conn.execute("UPDATE auction_mail SET counterparty=? WHERE mail_id=?",
                              (counterparty_token(repo, r["counterparty"]), r["mail_id"]))
        repo.conn.execute("DELETE FROM user_setting WHERE key='privacy_salt'")
        if rows:
            repo.conn.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('privacy.names_purged_at', ?)",
                              (json.dumps(started),))
        repo.commit()
    finally:
        try:
            repo.conn.execute("PRAGMA secure_delete = OFF")
        except sqlite3.Error as e:
            log.warning("forget player names: secure_delete not reset: %s", e)
    if purge_backups and str(getattr(repo, "path", ":memory:")) != ":memory:":
        import os
        from . import backup
        d = backup.backup_dir(repo.path)
        for b in backups_before(repo.path, started):
            try:
                os.remove(d / b["name"])
            except OSError:
                pass
    return len(rows)
