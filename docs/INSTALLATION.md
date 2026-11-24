# Installation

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

## Mac: one double-click
1. Install Python 3.11+ from python.org or with `brew install python`. The `python3` that ships with macOS is too old.
2. Clone the repo: `git clone https://github.com/jjansendev/forever-gold-intelligence.git`
3. Double-click **`start-mac.command`** in the repo folder. It:
   - finds Python 3.11+ (Homebrew, python.org or system);
   - finds `/Applications/World of Warcraft/_forever_`, or asks you to drag the folder in;
   - offers to install or update the Gold Intel addon in `_forever_/Interface/AddOns`;
   - stores your database in `~/Library/Application Support/GoldIntel/goldintel.db`, so it's safe from repo updates;
   - starts the dashboard and watches the newest `WTF/Account/*/SavedVariables/GoldIntel.lua`;
   - opens http://127.0.0.1:8765. Close the Terminal window or press Ctrl-C to stop everything.
4. If macOS says the file "can't be opened" (it happens when you downloaded the repo as a ZIP): right-click → **Open** once. If it isn't executable: `chmod +x start-mac.command`.

Overrides: `GOLDINTEL_WOW_DIR`, `GOLDINTEL_SV`, `GOLDINTEL_DB`, `GOLDINTEL_PORT`.

## Configure (environment variables; never commit them)
| Variable | Purpose |
|---|---|
| `GOLDINTEL_DB` | path to your database (default `goldintel.db`) |
| `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET` | official auction data. Create a client at develop.battle.net (client-credentials flow) |
| `EVERLOOT_API_KEY` | optional; raises Everloot's limit from 30 to 2,000 requests/hour |
| `GOLDINTEL_LLM_PROVIDER` | `anthropic`, `openai` or `none` (default; the advisor runs rule-based) |
| `ANTHROPIC_API_KEY`, `GOLDINTEL_ANTHROPIC_MODEL` | for `anthropic` (model default `claude-sonnet-5-5`) |
| `OPENAI_API_KEY`, `GOLDINTEL_OPENAI_BASE_URL`, `GOLDINTEL_OPENAI_MODEL` | for `openai` or any OpenAI-compatible endpoint |
| `GOLDINTEL_API_TOKEN` | required only if you bind the server to a non-local address |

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
