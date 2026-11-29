# Forever Gold Intelligence

A personal gold-making intelligence platform for **World of Warcraft: Forever** (client 1.60.1, TOC 16001), set up for the **US PvP** markets. It is functionally inspired by Gold Capped, TradeSkillMaster and Auctionator, with its own architecture and code.

> **Status: beta, in daily personal use.** The version is the addon's (`addon/GoldIntel/GoldIntel.toc`, the one version source; `python3 tools/check_version.py` checks every copy). The addon runs in the WoW: Forever client; the checks that still need the client or live credentials are listed in `docs/RELEASE_CHECKLIST.md`.
> Every push runs the Python tests (`core/tests`), the addon's Lua tests (`tools/luarun.py`), ruff and a mypy ratchet (`.github/workflows/ci.yml`).
> All profit figures are *estimates* with stated assumptions. Nothing here guarantees profit.

If Gold Intel helps you, you can [sponsor its development on GitHub](https://github.com/sponsors/jjansendev).

## What's in the box
| Path | What |
|---|---|
| `addon/GoldIntel/` | In-game companion (Lua 5.1): records AH scans and searches, prices, auction mail, professions and recipes (exact reagents), inventory, vendor prices, farming loot; a 10-tab window (Home, Buy, Cart, Sell, My auctions, Snipe, Scan, Farm, Route, Settings), tooltips, AH panel and profession-window prices from the app. AH searches, scans, buys, posts, cancels and mail sends happen only on your press, one per press |
| `core/goldintel/` | Python 3.11+ (standard library only): ingestion, market statistics, demand, fees, crafting, leveling, flipping, signals, capital allocation, farming, ledger, AI advisor, HTTP API (`docs/API.md`), CLI, background workers, backups, updates |
| `web/` | Dashboard (plain JS, no build step): 32 views, from Overview and Auction House to Crafting, Farming, Ledger, AI Advisor and Settings (`docs/USER_GUIDE.md`) |
| `macos/`, `windows/` | Mac installer (LaunchAgent service + native app) and the Windows program and installer (PyInstaller + Inno Setup) |
| `data-repo/` | The shared data repo's fetcher (hourly Blizzard snapshots for everyone, through GitHub Actions) |
| `tools/` | Lua test runner and lint, sample/perf database builders, Playwright UI smoke test, `check_version.py`, `gen_api_docs.py`, `mypy_ratchet.py`, `lock_build_deps.py` |
| `docs/` | ARCHITECTURE, DATABASE, API, ADDON_SETUP, INSTALLATION, WINDOWS, DEPLOYMENT, USER_GUIDE, PRIVACY, CONTRIBUTING, ROADMAP, RISKS, RELEASE_CHECKLIST |
| `Dockerfile`, `render.yaml` | Hosted deployment (Railway auto-detects the Dockerfile; Render reads the Blueprint) |

## Quick start
**Mac:** double-click `macos/install.command` once. You get **Gold Intel.app** plus a background service that imports your game data automatically, and the dashboard updates live. Details in `docs/INSTALLATION.md`.

**Windows:** run `GoldIntel-Setup-x.y.z.exe` from the releases of the shared data repo (`docs/WINDOWS.md`).

**Any OS, from source:**
```bash
cd core
python3 -m pytest -q                                          # verify
python3 -m goldintel.cli import-sv ".../SavedVariables/GoldIntel.lua"
python3 -m goldintel.cli serve                                # http://127.0.0.1:8765/
python3 -m goldintel.cli open-dashboard                       # (other window) signs your browser in: docs/SECURITY.md
```
Then see `docs/INSTALLATION.md` for Blizzard, Everloot and AI-provider setup, `docs/ADDON_SETUP.md` for the addon, and `docs/DEPLOYMENT.md` to host it on Railway or Render (token-protected, persistent disk).

## Data sources
Your own addon scans; the shared data repo (hourly Blizzard snapshots, no keys needed); the Blizzard Game Data API (Forever namespace, undocumented; with your own keys); auctionhouse.fyi (player scans); Everloot for drops, vendors and positions (CC BY-SA 4.0, attribution shown in the app); and QuestieDB's Forever quest data for which items quests ask for (downloaded weekly by the app from github.com/Questie/QuestieDB; see its LICENSE.md; set GOLDINTEL_QUESTDB=0 to turn it off). Game data © Blizzard Entertainment. Not affiliated with Blizzard.

What leaves your computer, and how to turn each part off: `docs/PRIVACY.md`.

## Principles
No invented prices, recipes, drop rates or coordinates. Every number carries its source, timestamp, market and confidence. Stale data is never shown as current, missing data stays missing, and the AI advisor flags any amount it can't trace to your data.
