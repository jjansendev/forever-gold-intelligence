"""Configuration in one place (GI-057, P4-07): the fee model every engine uses, and the GOLDINTEL_*
environment variables the app reads.

* FEES: the one FeeModel instance (was services.FEES; services re-exports it). The cut table itself is
  fees.CUT_RATES (GI-061: the one table; re-exported here with DEFAULT_CUT).
* ENV: every GOLDINTEL_* variable read anywhere in goldintel/, with its default and what it does.
  tests/test_config_env.py fails when code reads a GOLDINTEL_* name that is not listed here. The
  modules still read os.environ at call time (tests and settings.env change them while running).
* WORKER_SWITCHES / worker_enabled: the on/off switch of every background worker (GI-052).
"""
from __future__ import annotations

import os

from .fees import CUT_RATES, DEFAULT_CUT, FeeModel

__all__ = ["CUT_RATES", "DEFAULT_CUT", "ENV", "FEES", "WORKER_SWITCHES", "worker_enabled"]

# The fee model of WoW: Forever 1.60.1 (fees.py: verified cut, deposit unknown unless observed).
FEES = FeeModel()

# Every background worker has a switch (GI-052): set it to 0 in settings.env to turn the worker off.
WORKER_SWITCHES = {
    "GOLDINTEL_WARM": "cache warmer (pre-builds the pages you opened recently)",
    "GOLDINTEL_ALERTS": "deal and undercut alerts",
    "GOLDINTEL_GUIDES_FEED": "guide feed",
    "GOLDINTEL_EVERLOOT": "Everloot drop/vendor sync",
    "GOLDINTEL_QUESTDB": "QuestieDB quest data",
    "GOLDINTEL_HUB_WORKER": "shared data repo",
    "GOLDINTEL_SHARED_SALES": "shared sales (hourly upload if you share, download of pooled sales)",
    "GOLDINTEL_EXTERNAL_SALES": "third-party sales downloads (Umbral Market / TSM; each also needs its Settings switch, off by default)",
    "GOLDINTEL_ADDON_DATA": "in-game data file",
    "GOLDINTEL_AHFYI_BACKFILL": "auctionhouse.fyi history backfill",
    "GOLDINTEL_GIT_UPDATES": "app updates (Mac git checkout)",
    "GOLDINTEL_MAINTENANCE": "hourly maintenance (pruning, statistics, daily backup, Compact)",
    "GOLDINTEL_BACKFILLS": "one-off demand / supply-flow / hour-of-day backfills at start",
    "GOLDINTEL_POSTCOMMIT": "post-commit jobs (rollups and calibration after imports; off = inline)",
    "GOLDINTEL_INDEX_BUILD": "one-off (batch_id, auction_ref) index on old databases at start",
    "GOLDINTEL_REKEY_VARIANTS": "one-off move of listings to the canonical variant keys after an update (backup first)",
    "GOLDINTEL_LOCK_WATCHDOG": "log of write transactions held open for long",
    "GOLDINTEL_SYNC": "scheduled Blizzard sync (needs Blizzard keys)",
    "GOLDINTEL_UPDATE_CHECK": "update checks",
}


def worker_enabled(name: str) -> bool:
    return os.environ.get(name, "1") != "0"


# name -> (default as the code applies it, what it does). Worker switches default to "1" (on).
ENV: dict[str, tuple[str | None, str]] = {
    **{k: ("1", f"0 turns off: {v}") for k, v in WORKER_SWITCHES.items()},
    # where things are
    "GOLDINTEL_DB": ("goldintel.db", "database file (the Mac app and Windows build set their own)"),
    "GOLDINTEL_ENV_FILE": (None, "private settings file (keys, switches) loaded at start; secrets are saved there"),
    "GOLDINTEL_WEB_DIR": (None, "dashboard files (default: web/ next to core/)"),
    "GOLDINTEL_SV": (None, "the SavedVariables file GoldIntel.lua (default: found in the WoW folder)"),
    "GOLDINTEL_WOW_DIR": (None, "the WoW folder (default: searched)"),
    "GOLDINTEL_LOG_FILE": (None, "log file with rotation (the Mac LaunchAgent sets it)"),
    "GOLDINTEL_LOG_MAX_MB": ("2", "size of one log file"),
    "GOLDINTEL_LOG_KEEP": ("5", "old log files kept"),
    # server
    "GOLDINTEL_HOST": ("127.0.0.1", "address `serve` binds to (a public bind needs GOLDINTEL_API_TOKEN)"),
    "GOLDINTEL_PORT": ("8765", "port; serve() also sets it for the in-game data file's link"),
    "GOLDINTEL_API_TOKEN": (None, "bearer token, required for a non-local bind (24+ characters)"),
    "GOLDINTEL_AUTOWATCH": (None, "1: `serve` watches SavedVariables as with --watch"),
    "GOLDINTEL_UID": ("10001", "container: the unprivileged user the server drops to"),
    "GOLDINTEL_REMOTE_PORT": ("8766", "read-only LAN view port"),
    "GOLDINTEL_REMOTE_BIND": (None, "read-only LAN view address (default: the private LAN address)"),
    "GOLDINTEL_REMOTE_PIN_MINUTES": ("10", "how long a LAN view PIN is valid"),
    "GOLDINTEL_WARM_PROCESS": ("1", "0: the cache warmer builds in-process instead of in a child process"),
    "GOLDINTEL_ADDON_DATA_PROCESS": ("1", "0: the in-game data file is built in-process"),
    # data
    "GOLDINTEL_REGION": ("us", "Blizzard API region"),
    "GOLDINTEL_SYNC_MINUTES": ("60", "scheduled Blizzard sync interval (minimum 15)"),
    "GOLDINTEL_SHARED_SALES_URL": (None, "shared-sales collector address (https://...); overrides Settings"),
    "GOLDINTEL_HUB": (None, "shared data repo (owner/repo); set here, Settings cannot change it"),
    "GOLDINTEL_BUNDLED_RECIPES": ("1", "0: don't use the bundled recipe database snapshot"),
    "GOLDINTEL_RAW_RETENTION_DAYS": ("10", "days raw listings are kept (minimum 8)"),
    "GOLDINTEL_SWITCH_INTERVAL_MS": ("0.1", "thread switch interval in ms (0: Python's 5 ms); short keeps SQLite fast beside busy threads"),
    "GOLDINTEL_BLIZZARD_RETENTION_DAYS": ("4", "days raw Blizzard snapshots are kept (minimum 2)"),
    "GOLDINTEL_INGEST_LOG_DAYS": ("90", "days an import batch's record is kept after its rows (minimum 35)"),
    "GOLDINTEL_ALERT_HISTORY_DAYS": ("365", "days deal alerts and their signal tags are kept (minimum 30)"),
    "GOLDINTEL_ADVISOR_KEEP_CONVERSATIONS": ("50", "Advisor conversations always kept (the newest)"),
    "GOLDINTEL_ADVISOR_KEEP_DAYS": ("90", "Advisor conversations with a message this recent are kept too (minimum 7)"),
    "GOLDINTEL_BACKUP_KEEP": (None, "backups kept (default: setting backup.keep, else by database size)"),
    "GOLDINTEL_MIGRATE_WITHOUT_BACKUP": (None, "1: a schema change may go ahead when no backup can be made"),
    "GOLDINTEL_SLOW_QUERY_MS": ("200", "statements at least this long (ms) are counted in the slow-query log (db/health.py)"),
    # updates
    "GOLDINTEL_APP_VERSION": (None, "set by the Windows build: its version (turns on release checks)"),
    "GOLDINTEL_UPDATE_CHANNEL": (None, "release | branch (default: the Settings choice, else release)"),
    "GOLDINTEL_UPDATE_REQUIRE_SIGNED": (None, "1: install only signed release tags"),
    "GOLDINTEL_UPDATE_STATE_FILE": (None, "set by the app for the Windows launcher's --update: where it reports its progress"),
    # advisor and privacy
    "GOLDINTEL_LLM_PROVIDER": ("none", "ollama | anthropic | openai | none (rule-based)"),
    "GOLDINTEL_ANTHROPIC_MODEL": ("claude-sonnet-5-5", "Anthropic model"),
    "GOLDINTEL_OPENAI_MODEL": ("gpt-4o-mini", "OpenAI-compatible model"),
    "GOLDINTEL_OPENAI_BASE_URL": ("https://api.openai.com/v1", "OpenAI-compatible endpoint"),
    "GOLDINTEL_OLLAMA_URL": ("http://localhost:11434", "Ollama endpoint"),
    "GOLDINTEL_OLLAMA_MODEL": (None, "Ollama model (default: the provider's)"),
    "GOLDINTEL_OLLAMA_CTX": (None, "Ollama context window in tokens (default 16384)"),
    "GOLDINTEL_OLLAMA_THINK": ("0", "1: let the Ollama model think"),
    "GOLDINTEL_LLM_STREAM": ("1", "0: don't stream the advisor model's answer (the page then shows only its stages)"),
    "GOLDINTEL_NO_CLOUD_LLM": (None, "1: never send data to a cloud model"),
    "GOLDINTEL_NO_KEYCHAIN": (None, "1: don't use the macOS Keychain for secrets"),
}
