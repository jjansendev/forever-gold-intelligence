# Advisor evaluation

The AI advisor is measured by a scenario library (`core/goldintel/advisor/eval/scenarios.py`, 40 scenarios in 8
categories) run on a deterministic synthetic database (`advisor/eval/fixture.py`: the sample database plus a
low-level poor character, a character with no professions or inventory recorded, a stale item, an item with one day
of history, an unpriced material, and a Blacksmithing recipe nobody knows). Offline (no model) it exercises the
router, the tools and the grounding, and it runs inside pytest (`core/tests/test_advisor_eval.py`: every scenario
must pass). With a real model it runs only on demand, never in tests and never needing a key you didn't set:

```
cd core && python3 -m goldintel.advisor.eval                                  # offline report (markdown)
cd core && python3 -m goldintel.advisor.eval --json out.json                  # plus the raw per-scenario results
cd core && python3 -m goldintel.advisor.eval --provider ollama --model qwen3:8b   # with a local model
```

Per scenario the report keeps: id, scenario, input (question, character, profile, prior turns), the data it relies
on, the expected behaviour (tools that must / must not be called and with which arguments, required phrases,
forbidden claims, "must say what is missing", "must give the data age"), the actual answer and tool calls,
pass/fail and the failure reasons. Metrics: pass rate per category, tool-selection accuracy, numerical correctness
(every money amount and percentage traceable to the tool results or the question), hallucination rate (untraceable
figures / figures checked), character eligibility, freshness compliance, latency, and tokens when a provider
reports them.

The `grounding` scenarios feed a fixed (scripted) model answer with invented figures through the advisor, so the
grounding is measured offline too. Figures are checked by the evaluation's own checker (`eval/checks.py`), not by
the advisor's grounding code.

**Read the offline numbers with care.** The scenarios were written and the baseline recorded before any advisor
change, but the rule-based answers were then improved with these scenarios in view, so 100% offline means the router,
tools and grounding do what the scenarios ask; it does not measure what a real model writes. Run the library with
`--provider` against your model to measure that (the `grounding` scenarios then use the real model too).
Changes to the library after the baseline: `market-unknown-item` added (a question about an item with no data
looked up the wrong tool), and `ground-question-number` accepts "500g" as well as "500 gold" (the advisor rewrites
every amount in one style) and now forbids "[unverified]". The baseline below was re-run on the final library with
the advisor code at HEAD.

## Baseline (before changes; code at HEAD)

- Scenarios passed: **6/40** (15%)
- Tool-selection accuracy: 25%
- Numerical correctness (answers with every number traceable): 98%
- Hallucination rate (untraceable numbers / numbers checked): 0.6% (1/171)
- Character eligibility: 14%
- Freshness compliance (scenarios that require an age): 100%
- Answers quoting amounts that give a data age: 97%
- Latency (offline, ms): p50 1.8, p95 30.9, max 48.5
- Tokens: not reported (offline: no model)

| Category | Passed |
|---|---|
| character | 1/6 |
| crafting | 0/4 |
| farming | 3/4 |
| followup | 1/4 |
| grounding | 1/4 |
| market | 0/6 |
| routing | 0/9 |
| strategy | 0/3 |

| Scenario | Result | Tools called | Failure reason |
|---|---|---|---|
| char-lowlevel-poor | FAIL | get_character, ledger_summary | none of ['compare_strategies', 'get_opportunities', 'list_farms'] called; missing phrase 'Lowbie'; missing phrase ['2g 50s', 're:\\b8\\b'] |
| char-highlevel-professions | pass | list_crafts |  |
| char-incomplete-inventory | FAIL | get_character, ledger_summary | tool get_inventory not called; does not say what is missing (inventory/bags) |
| char-missing-professions | FAIL | list_crafts | tool get_character not called |
| char-unknown-skill | FAIL | list_crafts, list_farms | tool get_character not called |
| char-missing-info | FAIL | get_character, ledger_summary | does not say what is missing (character) |
| market-reliable | FAIL | get_character, ledger_summary | tool get_item_market not called; tool ledger_summary should not be called; missing phrase 'Sample Vial'; missing phrase 'confidence' |
| market-stale | FAIL | get_character, ledger_summary | tool get_item_market not called; missing phrase ['stale', 'days old', 'not the current'] |
| market-short-history | FAIL | list_flips | tool get_item_market not called; missing phrase ['short history', '1 day', 'history', 'provisional'] |
| market-volatile | FAIL | list_flips | tool get_item_market not called; missing phrase ['thin', 'few listing', 'volatil', 'spike', 'only a few'] |
| market-misleading-average | FAIL | get_character, ledger_summary | tool get_item_market not called; missing phrase ['median', 'average']; missing phrase ['now', 'today', 'live', 'current'] |
| market-worth-misroute | FAIL | get_character, ledger_summary | tool get_item_market not called; tool ledger_summary should not be called; missing phrase 'Sample Herb' |
| market-price-of-misroute | FAIL | get_character, ledger_summary | tool get_item_market not called; tool ledger_summary should not be called; missing phrase 'Sample Potion' |
| market-unknown-item | FAIL | get_character, ledger_summary | tool get_item_market not called; tool ledger_summary should not be called; does not say what is missing (Linen Cloth) |
| market-history | FAIL | get_character, ledger_summary | tool get_item_history not called; missing phrase 'Sample Herb' |
| craft-profitable | FAIL | list_crafts | tool get_recipe not called |
| craft-unprofitable | FAIL | list_crafts | tool get_recipe not called |
| craft-missing-material | FAIL | list_crafts | tool get_recipe not called; does not say what is missing (price/priced/moonpetal) |
| craft-unavailable-profession | FAIL | get_character, ledger_summary | tool get_recipe not called; missing phrase 'Blacksmithing'; missing phrase ["don't know", 'not known', "doesn't know", "can't", 'cannot', 'no character'] |
| farm-profitable | pass | list_farms |  |
| farm-low-profit | pass | list_farms |  |
| farm-above-level | FAIL | list_farms | tool get_character not called; missing phrase ['above your level', 'level 8', 'your level'] |
| farm-uncertain-drops | pass | list_farms |  |
| strategy-farm-vs-craft | FAIL | list_crafts, list_farms | none of ['compare_strategies'] called |
| strategy-low-risk | FAIL | get_character, ledger_summary | none of ['compare_strategies', 'list_flips', 'get_opportunities'] called; missing phrase 'risk' |
| strategy-opportunities | FAIL | get_character, ledger_summary | tool get_opportunities not called |
| strategy-cross-ah-misroute | FAIL | list_flips | tool list_cross_ah_flips not called; tool list_flips should not be called |
| strategy-500g-misroute | FAIL | get_character, ledger_summary | tool capital_plan not called; capital_plan not called with {'bankroll': 5000000} |
| strategy-vendor-flips | FAIL | list_flips | tool list_vendor_flips not called |
| strategy-swing | FAIL | get_character, ledger_summary | tool list_swing_trades not called |
| strategy-track-record | FAIL | get_character, ledger_summary | tool get_track_record not called |
| strategy-shared-sales | FAIL | get_character, ledger_summary | tool get_shared_sales not called |
| followup-safer | FAIL | get_character, ledger_summary | none of ['list_flips'] called; missing phrase 'risk'; missing phrase 'Sample Vial' |
| followup-cheaper | FAIL | get_character, ledger_summary | none of ['list_crafts', 'compare_strategies'] called; missing phrase ['cheaper', 'cost', 'materials'] |
| followup-500g | FAIL | get_character, ledger_summary | tool capital_plan not called; capital_plan not called with {'bankroll': 5000000} |
| followup-compare-farming | pass | list_farms |  |
| ground-invented-roi | FAIL | list_crafts | forbidden phrase '350%'; untraceable numbers: ['350%'] |
| ground-invented-quantity | FAIL | list_flips | forbidden phrase '450 units' |
| ground-invented-gph | pass | list_farms |  |
| ground-question-number | FAIL | list_farms | missing phrase ['500 gold', '500g']; missing phrase 'level 32' |


## After (all approved items)

- Scenarios passed: **40/40** (100%)
- Tool-selection accuracy: 100%
- Numerical correctness (answers with every number traceable): 100%
- Hallucination rate (untraceable numbers / numbers checked): 0.0% (0/196)
- Character eligibility: 100%
- Freshness compliance (scenarios that require an age): 100%
- Answers quoting amounts that give a data age: 97%
- Latency (offline, ms): p50 5.1, p95 61.4, max 67.7
- Tokens: not reported (offline: no model)

| Category | Passed |
|---|---|
| character | 6/6 |
| crafting | 4/4 |
| farming | 4/4 |
| followup | 4/4 |
| grounding | 4/4 |
| market | 6/6 |
| routing | 9/9 |
| strategy | 3/3 |

| Scenario | Result | Tools called | Failure reason |
|---|---|---|---|
| char-lowlevel-poor | pass | compare_strategies, get_character |  |
| char-highlevel-professions | pass | get_character, list_crafts |  |
| char-incomplete-inventory | pass | get_inventory, get_character |  |
| char-missing-professions | pass | get_character, list_crafts |  |
| char-unknown-skill | pass | get_character, list_crafts |  |
| char-missing-info | pass | get_character |  |
| market-reliable | pass | get_item_market |  |
| market-stale | pass | get_item_market |  |
| market-short-history | pass | get_item_market |  |
| market-volatile | pass | get_item_market |  |
| market-misleading-average | pass | get_item_market |  |
| market-worth-misroute | pass | get_item_market |  |
| market-price-of-misroute | pass | get_item_market |  |
| market-unknown-item | pass | get_item_market |  |
| market-history | pass | get_item_history, get_item_market |  |
| craft-profitable | pass | get_recipe, get_character |  |
| craft-unprofitable | pass | get_recipe, get_character |  |
| craft-missing-material | pass | get_recipe, get_character |  |
| craft-unavailable-profession | pass | get_recipe, get_character |  |
| farm-profitable | pass | list_farms, get_character |  |
| farm-low-profit | pass | list_farms, get_character |  |
| farm-above-level | pass | list_farms, get_character |  |
| farm-uncertain-drops | pass | list_farms, get_character |  |
| strategy-farm-vs-craft | pass | compare_strategies, get_character |  |
| strategy-low-risk | pass | compare_strategies, get_character |  |
| strategy-opportunities | pass | get_opportunities |  |
| strategy-cross-ah-misroute | pass | list_cross_ah_flips |  |
| strategy-500g-misroute | pass | capital_plan, get_character |  |
| strategy-vendor-flips | pass | list_vendor_flips |  |
| strategy-swing | pass | list_swing_trades |  |
| strategy-track-record | pass | get_track_record |  |
| strategy-shared-sales | pass | get_shared_sales |  |
| followup-safer | pass | list_flips |  |
| followup-cheaper | pass | list_crafts |  |
| followup-500g | pass | capital_plan, get_character |  |
| followup-compare-farming | pass | compare_strategies, get_character |  |
| ground-invented-roi | pass | get_recipe, get_character |  |
| ground-invented-quantity | pass | list_flips |  |
| ground-invented-gph | pass | list_farms, get_character |  |
| ground-question-number | pass | capital_plan, get_character |  |


## Offline latency (no model)

| | before (HEAD) | after |
|---|---|---|
| Evaluation DB, 40 scenarios: p50 / p95 / max | 1.8 / 30.9 / 48.5 ms | 5.1 / 61 / 68 ms |
| Synthetic perf DB (2,500 items, 2.8M observations), first / repeated question: best flips | 932 ms / – | 718 / 86 ms |
| … "How much is Linen Cloth worth?" | 1 ms (wrong tools: character + ledger) | 49–66 ms (item lookup) |
| … "What should I do with 500 gold?" | 1 ms (wrong tools) | 87–88 ms (capital plan + character) |
| … "Should I farm or craft?" | 3 ms | 8–9 ms (one comparison table) |
| … "What should I craft?" / "Where should I farm?" | 1 / 6 ms | 7–9 / 5–6 ms |

The extra offline time is the right tools now being called (item analysis, capital plan, the comparison); with a
model the answer time is dominated by the model (10–60 s on a local model).

## Prompt size

| | before | after |
|---|---|---|
| System prompt | 2,146 chars (354 words) | 1,425 chars (231 words) |
| Tool specifications sent to the model | 9 tools, 2,306 chars | 18 tools, 5,597 chars (the same 9: 2,819, now with enforced limits) |
| Pre-fetched data | ages and confidences repeated per row | one `data_age` / `confidence` per row (raw `age`, `observed_at`, `conf` dropped when present) |

The AH cuts in the prompt come from `fees.CUT_RATES` (verified in client: 5% at faction houses, 15% at the Neutral
house), never a second constant.
