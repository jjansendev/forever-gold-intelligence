# The user's bug-hunt instructions (2026-11-28), recorded for the agents

**Overall brief:** `BRIEF_FULL_SYSTEM.md`, the user's attached file, quoted in full.

Summary of what it requires:
- Read-only mode.
- A complete repository inventory and project map.
- Systematic discovery of logic, runtime, data, integration, UI and performance defects.
- End-to-end tracing of every significant feature, covering:
  - the interaction or event
  - input collection and validation
  - business logic and data transformation
  - persistence or communication
  - response handling, UI update and error handling
- Watch for disconnected functions, placeholders, hardcoded values, mocks, TODOs, swallowed errors and misleading success messages.
- Verification before reporting.
- Every finding classified CONFIRMED / HIGH CONFIDENCE / POTENTIAL / UNVERIFIED.
- A progress register: directory, file, component, inspection status, tests performed, findings, remaining investigation.
- Never fabricate reproductions.
- Ask for clarification only when it is needed to decide whether something is a defect.

## Addon (`02_ADDON_BUGS.md`)
Exhaustive defect investigation of the whole WoW Forever addon. Bugs, incorrect behaviour and compatibility failures only.

- **Lua defects:**
  - syntax errors, nil indexing, wrong table access, invalid iteration
  - global collisions, scope problems, incorrect closures
  - wrong arguments, missing return values, wrong error handling
  - unexpected type conversions, wrong string handling, wrong arithmetic
  - memory leaks, unnecessary allocations
- **WoW API compatibility:** determine the actual client version and its API. For every Blizzard API call check:
  - that the function exists, and its arguments and return values
  - that the event exists, and its payload
  - secure-execution and protected-function restrictions
  - deprecated or unsupported functionality

  Pay particular attention to assumptions inherited from Retail or other Classic clients.
- **Events:**
  - events that never fire, or wrong event names
  - wrong payload handling
  - duplicate or missing registrations
  - wrong initialisation order
  - handlers running too often
  - missing cleanup
  - handlers reading data that isn't available yet
- **Lifecycle:**
  - initialisation, PLAYER_LOGIN, PLAYER_ENTERING_WORLD, PLAYER_LOGOUT
  - /reload and UI reloads, character switching, world transitions
  - SavedVariables loading, addon version upgrades
  - race conditions and wrong assumptions about when game data is available
- **Auction House:** only mechanisms the real client supports.
  - scan failures, wrong item ids, wrong price parsing, wrong quantity handling
  - duplicate listings, wrong stack calculations
  - stale, invalid or incomplete results
  - wrong API assumptions
- **SavedVariables:**
  - wrong persistence, unexpected overwrites, missing data
  - serialisation errors, corrupted records, failed schema migrations
  - excessive growth, wrong initialisation, data not saved on logout
- **UI:** every frame and interaction.
  - buttons, tab switching, tooltips, search, filters, sorting, scrolling
  - valid and invalid input
  - updates after data changes; no stale information
- **Deliverable:** a detailed addon bug register with:
  - exact file paths and line numbers
  - severity and confidence
  - reproduction steps
  - expected and actual behaviour

  Do not modify any Lua files.

## Companion app (`03_COMPANION_APP_BUGS.md`)
First identify the actual stack and architecture, then inspect every screen, component, service, module and workflow.

- **Startup:**
  - initial start, initialisation, dependency loading
  - config, database and service initialisation
  - shutdown and restart
  - startup failures, initialisation races, missing dependencies
- **UI:** test every interactive element.
  - buttons, navigation, tabs, forms, search, sort, filter, pagination
  - dropdowns, modals, dialogs, settings
  - import/export, refresh
  - controls that do nothing, do the wrong thing, or fail silently
- **Data display:**
  - wrong values, stale data
  - currency formatting, quantities, dates
  - sorting, aggregation, calculated values
  - missing or duplicate records

  Trace each displayed value back to its source.
- **State:**
  - initialisation, synchronisation, stale state, failed updates
  - cache invalidation, races, unnecessary re-renders
  - persistence failures, behaviour after navigation
- **Background work:**
  - scheduled tasks, jobs, async operations
  - network, database and file operations
  - retry and cancellation
  - tasks that fail, get stuck, repeat, or keep running after close
- **Errors:**
  - swallowed exceptions, missing error boundaries, wrong messages
  - unhandled promises, silent DB failures, wrong fallbacks
  - UI reporting success when the operation failed
- **Deliverable:** a screen-by-screen and component-by-component report. Classify every major workflow as Working / Working with defects / Broken / Incomplete / Unable to verify.

## Integration (`04_INTEGRATION_BUGS.md`)
Every communication pathway between the addon and the companion app. Find failures that happen only when the parts interact, and investigate only mechanisms that actually exist.

- **Data transfer:** file exports and imports, JSON/CSV payloads, local APIs, IPC, WebSocket, database communication.
- **Schema consistency:** both sides of every shared contract.
  - missing or renamed fields, type mismatches, wrong defaults, null handling
  - missing ids, wrong timestamps
  - currency and quantity representation
  - schema version mismatches
- **Synchronisation:**
  - initial, repeated and incremental sync
  - interrupted sync, duplicate imports, partial writes, failed imports
  - concurrent and conflicting updates, stale data, update ordering
  - idempotency
- **Files:**
  - paths, missing directories, locking, partial writes, encoding
  - invalid JSON/CSV, permissions, access errors, unexpected sizes
- **Integrity:** sync must never silently:
  - duplicate records or delete history
  - overwrite newer data with older
  - reset character information
  - corrupt prices, lose inventory, or misrepresent gold balances
- **Deliverable:** an integration bug register. For each finding give the source component, destination component, affected data and exact failure path. Don't change protocols or schemas.

## Gold engine (`05_GOLD_ENGINE_BUGS.md`)
A mathematical and functional defect investigation.

- **Market data:**
  - collection, normalisation
  - historical averages, medians, minimums, maximums, outliers
  - freshness, duplicate and missing observations
  - stack-size normalisation
- **Profitability (verify independently):**
  - gross profit, net profit, ROI
  - AH cut, deposit, material, vendor and crafting costs
  - expected resale value, gold per hour
  - wrong formulas, rounding, missing fees, wrong units, division by zero
- **Edge cases:**
  - zero, missing, negative and extremely large prices
  - single-item and large stacks, fractional values
  - missing materials, multiple crafting outputs
  - expired auctions, failed sales, stale history
- **Recommendations:** must not rest on invalid or stale data, and must account for liquidity, confidence and real transaction costs where those are implemented.
- **Deliverable:** a mathematical defect register. For each issue give:
  - current formula and expected formula
  - example input, current output and expected output
  - financial impact
  - a reproducible test case

  Don't change any calculations.

## Database, security, performance (`06_DATABASE_BUGS.md`, `07_SECURITY_BUGS.md`, `08_PERFORMANCE_BUGS.md`)
- **Database:**
  - wrong SQL and joins, missing indexes, wrong transactions
  - failed migrations, duplicates, wrong constraints, broken foreign keys
  - wrong deletion, data loss, wrong updates
  - connection handling, locking, concurrent access
- **Security (practical defects only, no destructive exploitation):**
  - unsafe file access, path traversal, command execution, injection
  - insecure local endpoints, unsafe deserialisation, wrong permissions
  - exposed secrets, unsafe input handling, vulnerable dependencies
- **Performance:**
  - excessive queries, inefficient loops, polling
  - leaks, large allocations, unnecessary UI rendering
  - blocking work, excessive file reads/writes
  - unbounded caches or history growth, repeated calculations

  Run non-destructive benchmarks and record real measurements, not estimates.
- **Deliverable:** three reports, each prioritised by real-world impact. Don't modify dependencies, schemas or code.

## Advanced edge cases (`09_EDGE_CASES.md`)
A second-level pass that uses the previous findings as context. Don't repeat them mechanically.

- **Edge cases:**
  - empty datasets, missing characters or items, invalid item ids, duplicates
  - huge datasets, unexpected types, null, zero and negative values
  - invalid timestamps, wrong system time
  - interrupted operations, restarts, reloads
  - multiple characters, multiple app instances, concurrency
- **State transitions:**
  - the addon loads before its data exists
  - the app starts before the addon exports
  - the app closes mid-sync, or the game crashes mid-collection
  - a file is partially written
  - the DB is temporarily unavailable
  - a background job fails
  - the user changes character, or changes settings mid-operation
  - operations overlap
- **Silent failures:**
  - empty catches and suppressed errors, ignored return values
  - unhandled promises
  - functions that report success without finishing
  - defaults or fallbacks masking missing data or broken features
  - wrong logging, UI that silently fails to update
- **False success:** success reported when data wasn't saved, sync failed, an import was incomplete, a DB update or API request failed, a calculation used invalid data, or a background process never finished.
- **Regression risk:**
  - inconsistent implementations of the same feature, duplicated business logic
  - legacy paths, incomplete migrations, incompatible structures
  - changes that were only partly integrated
- **Deliverable:** an advanced edge-case and hidden-failure report. Prioritise defects that are hard to spot in normal use but serious in production.

## Output folder (user-specified)
`docs/audits/full-system-bug-hunt/`:
- 00_EXECUTIVE_SUMMARY
- 01_REPOSITORY_INVENTORY
- 02_ADDON_BUGS
- 03_COMPANION_APP_BUGS
- 04_INTEGRATION_BUGS
- 05_GOLD_ENGINE_BUGS
- 06_DATABASE_BUGS
- 07_SECURITY_BUGS
- 08_PERFORMANCE_BUGS
- 09_EDGE_CASES
- 10_MASTER_BUG_REGISTER
- 11_TEST_COVERAGE
- 12_REMEDIATION_ROADMAP
- AUDIT_PROGRESS

## Final completeness verification
Answer questions 1–14:
1. Every relevant directory inspected.
2. Every relevant file inspected.
3. Workflows traced.
4. Event handlers reviewed.
5. Shared contracts compared.
6. DB operations inspected.
7. Calculations verified.
8. UI components investigated.
9. Tests executed.
10. Edge cases covered.
11. Integration failure scenarios examined.
12. Confidence levels assigned.
13. Duplicates checked.
14. Unverified areas documented.

Then:
- A coverage matrix: directory × subsystem × file category → inspection status.
- Areas that couldn't be tested, and why.
- Final output:
  - total files inspected and excluded (with reasons)
  - bug totals by classification
  - critical and high-severity bugs
  - major functional failures
  - data-integrity, security and performance issues
  - remaining testing gaps
  - the top 20 defects to address
- Do not fix anything, and wait for explicit approval before remediation.
