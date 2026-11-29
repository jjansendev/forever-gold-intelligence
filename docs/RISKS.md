# Risks and open questions (updated 2026-11-28)

| ID | Risk | Status / mitigation |
|---|---|---|
| R1 | The Blizzard Forever auction API is undocumented and has already changed (trailing-slash behaviour) | Tolerant parser, per-row rejections, recorded-response tests. ⏳ live check N1 |
| R2 | The Blizzard house ID → ruleset/faction mapping is unknown (15 houses, identical across rulesets) | Houses are stored as **provisional** markets and never merged. ⏳ N2 |
| R3 | No licensed recipe dataset | **Resolved:** recipes come from the addon's `GetRecipeSchematic` capture (confirmed). ⏳ A3 |
| R4 | Deposit formula unpublished; minimum deposit 1s→1c (deferred to 2026-11-17) | Excluded by default with a stated assumption; observed (learned/mail) deposit supported; no configured formula (GB-144). ⏳ N6 |
| R5 | Secret values could block addon data | Diagnostics plus `issecretvalue` guards on every read; loot comes from bag deltas, not chat. ⏳ A7 |
| R6 | `ReplicateItems` throttle and buyout semantics on Forever | 15-minute self-throttle; whole-auction buyout divided by count. ⏳ A2 |
| R7 | 43% of auctioned items are missing from Forever static data | Fallback: addon item catalogue → Retail static API (flagged `unverified`) → data-quality issue |
| R8 | Demand not observable | Upper-bound estimate, labelled everywhere |
| R9 | Mainline `GetProfessions` lacks First Aid | `GetSkillLineInfo` fallback; diagnostics report availability. ⏳ A4 |
| R10 | auctionhouse.fyi terms not stated | Manual or limited reads only; check before scheduling. ⏳ N3 |
| R11 | api.wowgoldfarms.com has no API docs | Excluded |
| R12 | gold-forever/addon is all-rights-reserved | No code reused |
| R13 | The build environment has no WoW client or package network | Stdlib core; the addon's Lua tests run against a WoW API mock (`tools/luarun.py`, Lua 5.4 while the client is 5.1); in-client and live checks listed as release gates |
| R16 | Windows installers are not code-signed yet | Updates are checked against the published sha256; Authenticode verification is built in and turns on with the certificate thumbprint (`docs/WINDOWS.md`) |
| R14 | Non-English clients: profession and zone names | The importer warns on unknown profession names; neutral-AH detection needs localisation (A8) |
| R15 | The classic skill-up formula may not match Forever | Planner labels it; thresholds are never guessed |

## Answered by you
- Region/ruleset: **US PvP** (default ruleset `pvp`, ahfyi markets `forever.pvp.{alliance,horde}.us`).
- Third-party data: **OK** (Everloot attribution shown).
- Distribution: **personal use only** (localhost by default).
- Battle.net credentials: **not answered.** The client reads `BLIZZARD_CLIENT_ID/SECRET` when you have them.
