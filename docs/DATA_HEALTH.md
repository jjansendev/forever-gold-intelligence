# Data health

`services/data_health.data_health(repo, now)` extends the shared-data pipeline report
(`sources/pipeline_health.health`, returned whole under `pipeline`) into a per-house summary of how current and
complete the market data is, and what each finding does to recommendations right now. Read-only; no network.

Per house (every market with a complete scan in the last 7 days, or imported from the data repo):

| Key | What | Affects recommendations |
|---|---|---|
| `newest_scan` | newest complete scan, age, source | via `freshness` |
| `freshness.state` | `live` within the source's window (Blizzard 2 h, addon 6 h); `aging` up to 12 h (the newest scan still counts as current, lower confidence); `stale` after (the rule of `market/history.live_price`) | stale: rows read Stale, no post-price card, sell prices from the median / last seen |
| `cadence_7d` | hours with a scan out of 168, missing hour ranges, largest gap, median interval, gaps over 12 h | gaps over 12 h: no sales measured across them (demand reads low); many missing hours: thinner hour-of-day and sales estimates |
| `source_disagreement` | `data_quality_issue` rows (two sources > 25% apart) in the window | no: recorded only (nothing is down-weighted yet) |
| `price_jumps` | items whose newest daily value is > 50% off the 30-day median and > 3 volatility units (analysis's spike rule on daily values) | item pages flag spike / crash; with thin supply: possible manipulation, excluded or penalised by Flips / Crafting |
| `structural_breaks` | `watch.house_breaks` on the newest day | Dips lists them as breaks, not dips |
| `effects` | one line per finding: code, severity, whether it affects recommendations, how | |

Global: `import_failures` (integrity vs transport classes from `sources/hub`, last import state, recovery),
`addon` (last SavedVariables import and its age; the file path is never returned), `stale_houses`,
`affecting_recommendations`, `status` (healthy / unknown / degraded / failing; unknown is never healthy).

Cost: about 2 s per large house (one read of 30 days of `price_daily` for the jump check).
