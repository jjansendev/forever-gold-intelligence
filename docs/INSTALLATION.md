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

**Updating:** on a Mac the app checks GitHub hourly and shows an **⬆ Update available** button in the top bar (and Settings → App updates; **Check now** checks right away). By default it offers **releases only** (git tags like `v1.2.3`); testers can choose "every change on the tracked branch" in Settings → App updates. Nothing installs until you click **Update now**, unless you tick "Install updates by themselves when Gold Intel is idle" (off by default, also for existing installs: re-tick it if you want it; it then waits until the dashboard hasn't been used for 15 minutes). An update: (1) backs up your database (Settings → Backups), (2) moves to the new release (never over files you changed by hand), (3) tests the new version in the background (imports, your database read-only, a test server), (4) copies the new addon into your WoW folder (keeping your price file) and restarts. If the test fails, or the restarted app doesn't answer within about a minute or keeps crashing at start, it goes back to the version you had by itself and Settings says why. While a check or an update runs, the top bar of every page shows a small wheel with the step ("Checking for updates…", "Downloading update 45%…", "Installing…", "Restarting…"; the page reloads by itself once the new version answers), then "Updated to …" for a minute, or a red "Update failed: …" you can click for the details and Retry; Settings → App updates lists every step. It then tells you whether WoW needs a `/reload` or a full restart (new addon files load only when WoW starts). `GOLDINTEL_GIT_UPDATES=0` in settings.env turns update checks off (Settings says so); `GOLDINTEL_UPDATE_REQUIRE_SIGNED=1` accepts only releases whose tag passes `git verify-tag`. `git pull` in the folder still works too. (Re-run `macos/install.command` only when the release notes say the app itself changed.)

**Backups:** a copy of the database is written beside it (`goldintel-backups/` in `~/Library/Application Support/GoldIntel`, or next to your `--db` file) before each app update, before a database upgrade, before Settings → Compact and once a day, while the app keeps running. The newest 5 are kept (Settings → Backups → Keep, or `GOLDINTEL_BACKUP_KEEP`); each is about the size of the database, and a backup is skipped with a warning when free disk is short. Settings → Backups → Restore replaces the database by a backup after a restart (the current file is kept, renamed). If the database is ever damaged so the app can't open it, Gold Intel opens a recovery page instead of crashing: restore a backup or start fresh (the damaged file is kept). `python -m goldintel.cli backup` writes one from the command line.

**API keys** (Blizzard API for hourly data and demand, Everloot, Claude/OpenAI, YouTube Data API for guide search): enter them in the dashboard under **Settings → API keys**. On a Mac they're stored in your login Keychain (items named "Gold Intel: …"), outside the repo and the database, so `git pull`, reinstalling or moving the folder never touches them. They take effect immediately; the Blizzard sync starts as soon as both Blizzard fields are saved. The dashboard never displays a saved secret again. `~/Library/Application Support/GoldIntel/settings.env` still works for the same keys (and for options like `GOLDINTEL_SYNC_MINUTES`); the installer never overwrites it.

**Shared data repo (no keys needed):** Gold Intel downloads hourly Blizzard snapshots of every house from the public repo `jjansendev/Gold-Intel-Database`, which a GitHub Action fills. Nothing to set up: it's on by default (Settings → Shared data repo shows the status; enter another `owner/name` or turn it off there, or set `GOLDINTEL_HUB` in settings.env). If you also saved Blizzard keys, your local hourly sync is skipped while the repo is current and takes over when it's 2+ hours stale. Running your own data repo: copy `data-repo/` into a new public repo, add `BLIZZARD_CLIENT_ID`/`BLIZZARD_CLIENT_SECRET` as Actions secrets, and run the workflow once (details in `data-repo/README.md`).

**Blizzard data and your market:** Blizzard's API lists 15 numbered houses without saying which realm type each belongs to. Gold Intel compares your in-game scans with the Blizzard snapshot taken within 2 hours and collects evidence per house. A house is merged into your market only after three independent scans on two different days clearly agree (or you confirm it yourself with `goldintel houses-confirm`); every step is recorded and `goldintel houses-undo` reverses it. Until then the house's data stays separate and labelled provisional. See `docs/HOUSE_MAPPING.md`.

**Where things live:**
| What | Where |
|---|---|
| Database | `~/Library/Application Support/GoldIntel/goldintel.db` |
| Logs | `~/Library/Logs/GoldIntel/server.log` (timestamped; rotated at 2 MB, 5 old files kept as `server.log.1`…`.5`; API keys, webhook tokens and your home folder are masked); `console.log` (output from before logging starts, e.g. a crash at start-up); app build: `app-build.log`. All are readable by your user only. Installs made before this change rotate too, without reinstalling |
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

**Cloud AI and privacy:** with Claude or an OpenAI-compatible service, each advisor question is sent to that company with the data needed to answer it (prices, your selected character, recent income). Settings → AI model shows exactly what and has **Allow cloud AI providers** to turn them off; `GOLDINTEL_NO_CLOUD_LLM=1` in settings.env turns them off for good. Ollama sends nothing out. Everything else that leaves your computer: `docs/PRIVACY.md`.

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
| `GOLDINTEL_NO_CLOUD_LLM` | `1` never uses a cloud AI provider, whatever Settings says (`docs/PRIVACY.md`) |
| `GOLDINTEL_LOG_FILE`, `GOLDINTEL_LOG_MAX_MB`, `GOLDINTEL_LOG_KEEP` | log to this file with rotation (the Mac service sets the first), size per file in MB (default 2) and old files kept (default 5) |
| `GOLDINTEL_REMOTE_PORT`, `GOLDINTEL_REMOTE_BIND`, `GOLDINTEL_REMOTE_PIN_MINUTES` | remote (LAN) view: port (8766), listen address (default: this computer's private LAN address only; `0.0.0.0` listens everywhere, at your own risk) and how long a pairing PIN stays valid (10 minutes) |

A `.env.example` lists these. Put real values in your shell profile or OS keychain, not in the repo.

## First run
```bash
cd core
python3 -m goldintel.cli import-sv "/path/to/World of Warcraft/_forever_/WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua"
python3 -m goldintel.cli sync-blizzard --ruleset pvp        # needs Blizzard credentials
python3 -m goldintel.cli sync-everloot                      # drops, vendors, positions
python3 -m goldintel.cli serve                              # http://127.0.0.1:8765/
python3 -m goldintel.cli open-dashboard                     # opens it, signed in (one-time link; docs/SECURITY.md)
```
Keep imports flowing while you play (the server watches every account's GoldIntel.lua and retries a
half-written save; set `GOLDINTEL_WOW_DIR` or `GOLDINTEL_SV` if it isn't found by itself):
```bash
python3 -m goldintel.cli serve --watch
```
Schedule `sync-blizzard` hourly with cron or Task Scheduler. Blizzard's update cadence for Forever is not yet verified, so `status` shows the actual timestamps.

## Sample data (development only)
```bash
python3 tools/make_sample_db.py sample.db
python3 -m goldintel.cli --db sample.db serve      # dashboard shows a SAMPLE DATA banner
```
Never use `sample.db` for real decisions. Every value in it is synthetic.
