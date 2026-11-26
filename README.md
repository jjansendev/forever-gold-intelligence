# Forever Gold Intelligence

A personal gold-making intelligence platform for **World of Warcraft: Forever** (client 1.60.1, TOC 16001), set up for the **US PvP** markets. It is functionally inspired by Gold Capped, TradeSkillMaster and Auctionator, with its own architecture and code.

> **Status: v0.2.0, feature-complete for all ten workstreams but NOT production-ready.**
> 107 automated tests pass, and the dashboard smoke test passes. The addon has not yet been run in the game client, and the live API syncs haven't been run with real credentials. See `docs/RELEASE_CHECKLIST.md`.
> All profit figures are *estimates* with stated assumptions. Nothing here guarantees profit.

## What's in the box
| Path | What |
|---|---|
| `addon/GoldIntel/` | In-game recorder: API diagnostics, character/gold/professions/recipes (exact reagents)/inventory/vendor prices, manual AH scanner, farming tracker, 7-tab UI, SavedVariables export |
| `core/goldintel/` | Python (stdlib only): ingestion, market statistics, fees, crafting, leveling, flipping, signals, capital allocation, farming, ledger, AI advisor, HTTP API, CLI |
| `web/` | Dashboard: Overview, Auction House (+ item pages), Market Intelligence, Flipping, Crafting, Profession Planner, Farming Rankings, Farming Routes, Gold Ledger, Portfolio, Characters, AI Advisor, Settings |
| `tools/` | Lua lint, sample-data builder (synthetic, flagged), Playwright UI smoke test |
| `docs/` | ARCHITECTURE, DATABASE, API, ADDON_SETUP, INSTALLATION, DEPLOYMENT, USER_GUIDE, CONTRIBUTING, ROADMAP, RISKS, RELEASE_CHECKLIST |
| `Dockerfile`, `render.yaml` | Hosted deployment (Railway auto-detects the Dockerfile; Render reads the Blueprint) |

## Quick start
**Mac:** double-click `macos/install.command` once. You get **Gold Intel.app** plus a background service that imports your game data automatically, and the dashboard updates live. Details in `docs/INSTALLATION.md`.

**Any OS:**
```bash
cd core
python3 -m pytest -q                                          # verify
python3 -m goldintel.cli import-sv ".../SavedVariables/GoldIntel.lua"
python3 -m goldintel.cli serve                                # http://127.0.0.1:8765/
```
Then see `docs/INSTALLATION.md` for Blizzard, Everloot and AI-provider setup, `docs/ADDON_SETUP.md` for the addon, and `docs/DEPLOYMENT.md` to host it on Railway or Render (token-protected, persistent disk).

## Data sources
Your own addon scans; the Blizzard Game Data API (Forever namespace, undocumented); auctionhouse.fyi (player scans); Everloot for drops, vendors and positions (CC BY-SA 4.0, attribution shown in the app); and QuestieDB's Forever quest data for which items quests ask for (downloaded weekly by the app from github.com/Questie/QuestieDB; see its LICENSE.md; set GOLDINTEL_QUESTDB=0 to turn it off). Game data © Blizzard Entertainment. Not affiliated with Blizzard.

## Principles
No invented prices, recipes, drop rates or coordinates. Every number carries its source, timestamp, market and confidence. Stale data is never shown as current, missing data stays missing, and the AI advisor flags any amount it can't trace to your data.
