# Roadmap

| # | Milestone | Prompt | Status |
|---|---|---|---|
| M0 | Architecture, roadmap, risks | 1 | ✅ |
| M1 | Market data core (schema, repository, importers, dedup, outliers, freshness, rollups) | 2 | ✅ |
| M2 | Fee model, crafting profit calculator | 3 | ✅ |
| M3 | Live clients: Blizzard Forever API, auctionhouse.fyi, Everloot | 2 | ✅ built, tested on recorded responses · ⏳ live check N1–N4 |
| M4 | Verified recipe data | 3 | ✅ via addon `GetRecipeSchematic` · ⏳ in-client check A3 |
| M5 | Crafting ranking, profession leveling planner | 3 | ✅ (thresholds user-entered) |
| M6 | Addon: diagnostics, collectors, scanner, farming, UI, export | 7 | ✅ in daily use in the client · Lua tests (`tools/luarun.py`) · ⏳ remaining in-client checks (RELEASE_CHECKLIST) |
| M7 | Companion: safe SavedVariables parser, importer, watcher | 7, 2 | ✅ |
| M8 | Ledger, sessions, analytics | 6 | ✅ |
| M9 | Market intelligence, flipping, signals, capital, watchlists, alerts | 5 | ✅ |
| M10 | Farming GPH, rankings, route planner | 4 | ✅ |
| M11 | HTTP API | 8 | ✅ (stdlib) |
| M12 | Dashboard (now 32 views, including the advisor) | 8 | ✅ (plain JS) |
| M13 | AI advisor: tools, grounding, providers, history | 9 | ✅ · ⏳ live model check N5 |
| M14 | QA, docs, release checklist | 10 | ✅ · release blocked on A1–A8 / N1–N6 |

Since then the audit (2026-11) re-planned the work as phases P1–P6 (`AUDIT_MASTER_REPORT.md` §5). Done in P6 so far:
CI on every push with ruff F and a mypy ratchet, timestamped and rotated logs with secrets masked, one version source,
the API reference generated from the route table, LAN-only remote view with expiring PINs, private files, the cloud-AI
switch and privacy notice, update-signature verification on Windows (waiting for a certificate).

## Next (after the open checks)
1. Run the in-client checks A1–A8 and fix whatever they reveal.
2. Verify the Blizzard house mapping (N2) and merge provisional markets.
3. Match AH sales from mail to farming sessions and investments (realized revenue).
4. Learn skill thresholds automatically from `recipe_difficulty_obs` as more observations accumulate.
5. Optional: port the API to FastAPI and the dashboard to React when a package network is available.
