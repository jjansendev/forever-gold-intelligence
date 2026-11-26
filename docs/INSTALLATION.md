# Installation

**On Windows?** Use the installer instead; see [WINDOWS.md](WINDOWS.md).

## Requirements
- Python **3.11+** (developed on 3.13). The core has no third-party dependencies; `pytest` is only needed for tests.
- A modern browser for the dashboard.
- Optional: Node + Playwright to run the UI smoke test.

## Install
```bash
git clone <your repo> forever-gold && cd forever-gold/core
python3 -m pip install pytest        # tests only
python3 -m pytest -q                 # all tests should pass
```

## Mac: install as an app (recommended)
1. Install Python 3.11+ from python.org or with `brew install python`. The `python3` that ships with macOS is too old.
2. Clone the repo somewhere permanent (not inside another git folder):
   ```bash
   mkdir -p ~/Projects && cd ~/Projects
   git clone https://github.com/jjansendev/forever-gold-intelligence.git
   ```
3. Double-click **`macos/install.command`**, once. It:
   - installs a background service that starts at login, restarts itself if it crashes, and imports `GoldIntel.lua` automatically (no Terminal windows);
   - installs or updates the in-game addon if you say yes;
   - builds **Gold Intel.app** in Applications: a small native Mac app (about 200 KB, Apple's built-in WebKit, no browser involved). Drag it to your Dock.
4. Open **Gold Intel** like any app. It has its own window (size and position are remembered), menus and shortcuts: ⌘R reload, ⌘1 Overview, ⌘[ / ⌘] back/forward, ⌘+ / ⌘- zoom, View → Show Service Log. Links to outside sites open in your normal browser. Closing the window quits the app; the background service keeps importing scans.

   Building the app needs Apple's Command Line Tools (you already have them if `git` works; otherwise run `xcode-select --install` and re-run the installer). If the build fails, the installer says so, writes `~/Library/Logs/GoldIntel/app-build.log`, and falls back to opening the dashboard in a Chrome/Edge/Brave app window or your default browser.

**Day to day:** scan in game → click **Save now** in the popup → the dashboard updates itself within seconds.

**Updating:** on a Mac, updates install themselves by default (Settings → App updates → "Install updates automatically"): the app checks GitHub hourly, pulls the new code, updates the addon in your WoW folder, restarts in a few seconds and the dashboard reloads; in WoW type `/reload` (it tells you when a full restart is needed instead). With automatic updates off, an **⬆ Update available** button appears in the top bar (the app checks GitHub hourly; Settings → App updates → Check now checks right away). Click it: the app pulls the new code, copies the new addon into your WoW folder (keeping your price file) and restarts itself in a few seconds. It then tells you whether WoW needs a `/reload` or a full restart (new addon files load only when WoW starts); the addon says the same in game. It never overwrites files you changed by hand. `git pull` in the folder still works too. (Re-run `macos/install.command` only when the release notes say the app itself changed.)

**API keys** (Blizzard API for hourly data and demand, Everloot, Claude/OpenAI, YouTube Data API for guide search): enter them in the dashboard under **Settings → API keys**. On a Mac they're stored in your login Keychain (items named "Gold Intel: …"), outside the repo and the database, so `git pull`, reinstalling or moving the folder never touches them. They take effect immediately; the Blizzard sync starts as soon as both Blizzard fields are saved. The dashboard never displays a saved secret again. `~/Library/Application Support/GoldIntel/settings.env` still works for the same keys (and for options like `GOLDINTEL_SYNC_MINUTES`); the installer never overwrites it.

**Shared data repo (no keys needed):** Gold Intel downloads hourly Blizzard snapshots of every house from the public repo `jjansendev/Gold-Intel-Database`, which a GitHub Action fills. Nothing to set up: it's on by default (Settings → Shared data repo shows the status; enter another `owner/name` or turn it off there, or set `GOLDINTEL_HUB` in settings.env). If you also saved Blizzard keys, your local hourly sync is skipped while the repo is current and takes over when it's 2+ hours stale. Running your own data repo: copy `data-repo/` into a new public repo, add `BLIZZARD_CLIENT_ID`/`BLIZZARD_CLIENT_SECRET` as Actions secrets, and run the workflow once (details in `data-repo/README.md`).

**Blizzard data and your market:** Blizzard's API lists 15 numbered houses without saying which realm type each belongs to. After your first in-game scan taken within 2 hours of a Blizzard sync, Gold Intel matches your house by comparing listings and merges it into your market automatically (Settings → Blizzard houses shows the result). Until then, Blizzard data sits in separate "provisional" markets.

**Where things live:**
| What | Where |
|---|---|
| Database | `~/Library/Application Support/GoldIntel/goldintel.db` |
| Logs | `~/Library/Logs/GoldIntel/server.log`; app build: `app-build.log` |
| Service | `~/Library/LaunchAgents/com.goldintel.server.plist` |

**Uninstall:** double-click `macos/uninstall.command`. Your data is kept.

**Without installing:** `start-mac.command` runs everything in a Terminal window until you close it.

## Free local AI (Ollama)
1. Install Ollama from https://ollama.com/download and open it (it runs in the menu bar).
2. In Terminal, pull the model that fits your Mac's memory (Settings → AI model suggests one):
   | Memory | Model | Download |
   |---|---|---|
   | 8–15 GB | `qwen3:8b` | ~5 GB |
   | 16–47 GB | `qwen3:14b` (recommended; far fewer mistakes than 8b) | ~9 GB |
   | 48 GB+ | `qwen3:32b` | ~20 GB |
3. Dashboard → Settings → AI model → **Ollama**, enter the model name, Save. The status shows **ready** when it can reach the model.

Local models are slower than cloud models (often 10–60 seconds per answer on a laptop). Gold Intel fetches the data a question needs before asking the model and gives Ollama a 16k-token context window (`GOLDINTEL_OLLAMA_CTX`) so the data isn't cut off. Qwen models can also call the advisor's data tools for more; models without tool support still work from the fetched data.

**How invented numbers are handled:** every gold amount in an answer is checked against your data. If the model used a price that isn't there, it's asked once to rewrite using only the data; any suggestion that still relies on an invented price is removed, and the answer says how many were removed. Amounts are always shown as g/s/c (e.g. "1s 50c each").

## Configure (environment variables; never commit them)
| Variable | Purpose |
|---|---|
| `GOLDINTEL_DB` | path to your database (default `goldintel.db`) |
| `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET` | official auction data. Create a client at develop.battle.net (client-credentials flow) |
| `EVERLOOT_API_KEY` | optional; raises Everloot's limit from 30 to 2,000 requests/hour |
| `GOLDINTEL_LLM_PROVIDER` | `ollama`, `anthropic`, `openai` or `none` (default). Easier: choose it in Settings → AI model |
| `GOLDINTEL_OLLAMA_URL`, `GOLDINTEL_OLLAMA_MODEL`, `GOLDINTEL_OLLAMA_CTX` | Ollama address (default `http://localhost:11434`), model (default `qwen3:8b`) and context window in tokens (default 16384) |
| `ANTHROPIC_API_KEY`, `GOLDINTEL_ANTHROPIC_MODEL` | for `anthropic` (model default `claude-sonnet-5-5`) |
| `OPENAI_API_KEY`, `GOLDINTEL_OPENAI_BASE_URL`, `GOLDINTEL_OPENAI_MODEL` | for `openai` or any OpenAI-compatible endpoint |
| `GOLDINTEL_API_TOKEN` | required only if you bind the server to a non-local address |
| `GOLDINTEL_AHFYI_BACKFILL` | `0` turns off the automatic auctionhouse.fyi history backfill (on by default) |

A `.env.example` lists these. Put real values in your shell profile or OS keychain, not in the repo.

## First run
```bash
cd core
python3 -m goldintel.cli import-sv "/path/to/World of Warcraft/_forever_/WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua"
python3 -m goldintel.cli sync-blizzard --ruleset pvp        # needs Blizzard credentials
python3 -m goldintel.cli sync-everloot                      # drops, vendors, positions
python3 -m goldintel.cli serve                              # http://127.0.0.1:8765/
```
Keep imports flowing while you play:
```bash
python3 -m goldintel.cli watch ".../SavedVariables/GoldIntel.lua"
```
Schedule `sync-blizzard` hourly with cron or Task Scheduler. Blizzard's update cadence for Forever is not yet verified, so `status` shows the actual timestamps.

## Sample data (development only)
```bash
python3 tools/make_sample_db.py sample.db
python3 -m goldintel.cli --db sample.db serve      # dashboard shows a SAMPLE DATA banner
```
Never use `sample.db` for real decisions. Every value in it is synthetic.
