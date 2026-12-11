# Data pipeline: shared data repo → Gold Intel

How the hourly auction data gets from Blizzard's API to the local market database, what can go
wrong at each step, what the code does about it, and what is still open. Audit of 2026-12-09
against Gold Intel 0.19.0 and the data repo at commit `735d8bc`.

```
Blizzard API ──fetch.py──▶ data/ ──publish.sh──▶ `data` branch ──raw.githubusercontent.com──▶ hub.py ──▶ SQLite
 (GitHub Action, hourly)   manifest.json, snapshots/, history/, items, recipes        (app, every ≤15 min)
```

Labels used below: **verified** (read in the code, or measured, and reproduced by a test),
**observed** (seen in the published data or the Actions run list on 2026-12-09),
**assumed** (not confirmable from here), **untested** (written, but it can only run on GitHub).

## 1. Formats and versions

| document | version field | reader's rule |
|---|---|---|
| `manifest.json` | `format` (breaking), `format_minor` (additive) | `format` not in `hub_validate.SUPPORTED_FORMATS` → refused, nothing imported (`hub.read_manifest`) |
| `history/<house>/<day>.json.gz` | `format`, `fields`, `demand2_fields`, `demand_version` | `fields` ≠ the app's list → file refused; `demand2_fields` ≠ the app's → demand left out |
| `recipes.json.gz` | `format` | ≠ 1 → refused (`hub.import_recipe_catalog`) |
| `snapshots/…json.gz` | none: Blizzard's payload byte for byte | `hub_validate.check_snapshot` |

**Compatibility rule.** Within a format the data repo only ever adds optional keys and readers
ignore keys they don't know. `format` changes only when an existing key changes meaning or goes away.

Format 1.0 keys (unchanged, checked strictly by `hub_validate.check_manifest`): `format`,
`generated_at`, `region`, `ruleset`, `keep_hours`, `attribution`, `houses`, `snapshots[]` (`path`,
`house_id`, `house_name`, `scope`, `last_modified`, `fetched_at`, `sha256`, `bytes`), `history_days`,
`history[]` (`path`, `house_id`, `house_name`, `day`, `snapshots`, `items`, `sha256`, `bytes`),
`items` (`path`, `count`, `sha256`, `pending`), `recipes`, `errors`.

Format 1.1 additions (read leniently: a malformed one is reported unreadable and treated as
unknown; it never blocks prices, `hub_validate.read_health / read_pipeline / read_partial`):

| key | content | impact on Gold Intel ≤ 0.19.0 |
|---|---|---|
| `format_minor` | `1` | ignored |
| `health` | per house and scope: `last_ok`, `last_new`, `consecutive_failures`, `last_error` (class only), `status`; per run: `status`, `checked_at`, `last_success_at`, `consecutive_failed_runs`, `index`, `history` | ignored |
| `pipeline` | `fetcher`, `history_format`, `demand_version`, `lifecycle_sha256` | ignored |
| `history_partial` | days in progress: `house_id`, `day`, `snapshots` | ignored |
| `items.missing` | how many items Blizzard's static data doesn't have | ignored |

Two behaviours of existing keys changed in the fetcher; both keep their 1.0 meaning:

- `generated_at` no longer moves when a run fetched nothing. Before, such a run died before writing
  the manifest, so the value did not move either. `hub.hub_is_fresh` and `hub.next_check_s` in 0.19.0
  therefore behave exactly as before. The run's own time is `health.checked_at`.
- `houses` also keeps a house that Blizzard's index dropped while files of it are still published
  (0.19.0 never reads `houses`).

**Verified:** the untouched 0.19.0 importer (`git archive HEAD`) imported a manifest written by the
new fetcher with one failing scope: 95 files, 2 history days, 0 errors (scratch run, 2026-12-09).
`test_format_1_0_manifest_still_imports` and `test_oldest_manifest_shape_without_optional_keys_still_imports`
cover the other direction (new app, old manifest).

The app additionally rejects (new in this change, all absent from the real manifest): the same
path, or the same house + scope + time, or the same house + day listed twice; `houses`, `keep_hours`,
`bytes`, `fetched_at`, `format_minor` of the wrong type.

## 2. Audit findings, by risk

| # | risk | finding | evidence | state |
|---|---|---|---|---|
| 1 | critical | A failed download of the `data` branch made the job start from an empty directory, and the next publish force-pushed over the branch: 30 days of daily history gone, and it cannot be rebuilt (snapshots are kept 24 h). | `snapshot.yml` step "Get the current data branch": `git clone … \|\| mkdir -p data-old` | fixed in the workflow (**untested** on GitHub; the shell was run locally against a bare repository) |
| 2 | high | The repository that publishes is three fixes behind the copy the app's parity tests check. `core/tests/test_data_repo_parity.py` compares the app with `data-repo/` inside the app repo, not with `Gold-Intel-Database`. `fetch.py` there lacks the median midpoint (GB-141), copper half-up rounding and the two-listing band (GB-059); `lifecycle.py` lacks the `sales_hi` bound (GB-064). | sha256 of `lifecycle.py`: app `b92a070d…`, data repo `0d63f626…`; `git ls-remote` shows `main` = `735d8bc` = the local clone; published `history/125/20795.json.gz` has 6 of 2,348 demand rows with `sales_hi < sales_est`, which the app's classifier cannot produce (**observed**) | `fetch.py` brought in line; `lifecycle.py` **not changed** (out of this task's scope: one file copy, see §8). A runtime detector was added: `pipeline.lifecycle_sha256` → health `parity` |
| 3 | high | The schedule delivers 1 to 3 runs a day instead of 8, so snapshots are hourly for about 5 h and then missing for 5 to 19 h. A gap over 12 h (`lifecycle.MAX_GAP_MS`) produces no demand pair at all. | Actions run list: 2026-12-01, -02 and -03 had one run each (6 snapshots of 24); 2026-12-08 had two; manifest of 12-09 10:55Z lists 12 snapshots per house and scope with a 369 min hole (**observed**) | each run now starts its successor (**untested**); the app reports the gaps (`coverage_24h`) |
| 4 | high | Several ordinary failures killed the whole round before the manifest was written, losing every house's snapshot for that hour: a `Retry-After` given as a date (`float()` raised), a connection cut mid-body (`IncompleteRead` is not an `OSError`), a truncated gzip body (`EOFError`), non-JSON from the item endpoint, an index without `auctions`. | `fetch.py` `Api._req`, `run`, `fetch_item` at `735d8bc` | fixed; each has a test in the data repo |
| 5 | high | The app checked history files value by value but not snapshots. The row parser drops a bad row and keeps the batch `complete`, so the dropped auctions look sold or expired to the demand model. A `{}` or an error document with a matching sha256 was imported as a complete, empty house. | `ingest/parsers.parse_blizzard_house`, `hub.sync_hub` at 0.19.0 | fixed: `hub_validate.check_snapshot` (whole file refused) and `fetch.check_payload` (never published) |
| 6 | medium | Failures were not visible after the fact. The fetcher wrote free-text `errors` for one run; the app kept 20 messages in `hub.last` and overwrote them every 15 minutes. No "last successful fetch" per house or scope anywhere. | `fetch.run`, `hub.hub_sync_once` | fixed: manifest `health`, settings `hub.failures`, `hub.manifest_check`, `hub.manifest_state`, `hub.import_state`, and `pipeline_health.health` |
| 7 | medium | A history entry for a house the manifest doesn't declare created a market for it; the day written was the file's own `day`, not the day the manifest listed. | `hub.import_history` (`house_market(...)` creates; `day = int(doc["day"])`) | fixed: refused before download; file must match its manifest entry |
| 8 | medium | A file that fails an integrity check was downloaded again every 15 minutes for as long as it stayed listed (24 h for a 20 MB snapshot, 30 days for a history day). | `hub.sync_hub` | fixed: after 3 failures one try per 6 h; a re-published copy (new sha256) is tried at once; transport failures are never throttled |
| 9 | medium | Retries had no overall limit (worst case hours per round), a `Retry-After` over 60 s was cut to 60 s and asked again, and an expired token (401) failed every remaining request. | `Api._req` | fixed: 4 tries, waits ≤ 60 s, a longer `Retry-After` stops requests for the run, one token renewal, `MAX_RUN_MINUTES` |
| 10 | low | A day the repo published again with the same snapshot count never replaced the earlier repo row. | `hub.import_history`: `own[1] >= v[i_snap]` | fixed for rows whose source is the repo |
| 11 | low | Files cut short on disk stayed listed with their old sha256; an unreadable day-in-progress file was silently replaced by an empty one; a day with no readable snapshot was published as a finished day; files were written in place. | `fetch.run`, `update_history` | fixed: size check, error reported and day rebuilt from the kept snapshots, no file for an empty day, atomic writes |
| 12 | info | Retention: the oldest history day can be up to 31 days old (30 full days plus the day in progress), and the app keeps imported history for 35 days (`maintenance.py`). Whether daily aggregates fall under "refresh or delete within 30 days" is the owner's call. | `fetch.update_history` `keep_from`, README | **not changed**; setting `HISTORY_DAYS: "29"` in the workflow is the conservative option |
| 13 | info | The manifest has no integrity anchor of its own: its sha256 values prove a file arrived intact, not that the repository is honest (already stated in `hub.py`, GI-006). TLS and GitHub's host are the trust root. | `hub.base_url` | by design |
| 14 | info | A byte-identical payload is one ingest batch (`IngestService.import_bytes` de-duplicates on content), so an empty commodities house shows one batch however many hours it was fetched. | `ingest/service.py` | reported as is: the health report counts published and imported files from the manifest, and shows `batches_24h` separately |
| 15 | info | `recipes.py` rewrites `manifest.json` in place and non-atomically; its `print`s show table and column names only. | `recipes.run` | not changed; `publish.sh` refuses a manifest that doesn't parse |

## 3. What the fetcher does now (`Gold-Intel-Database/fetch.py`)

- **Retries** (`Api._req`): at most 4 tries per request; waits 2, 4, 8 s, never more than 60 s;
  retried on 429/500/502/503/504 and network errors including a cut body and a truncated gzip
  stream. `Retry-After` is read as seconds or as a date. If it asks for more than 60 s, the request
  fails as `RateLimited` and no further request is sent before that time (`blocked_until`). A 401
  renews the token once. No request starts after `--max-minutes` (workflow: 30).
- **Partial failures** (`run`): every house and scope is fetched in its own `try`. A failure is
  recorded in `health.scopes[]` and `errors`, the scope keeps its earlier snapshots, and the next run
  fetches it again; `consecutive_failures` returns to 0 and `last_error` stays as the record of what
  happened. If Blizzard's house index fails, the houses of the last manifest are tried anyway. A
  history failure does not cost the hour's snapshots (`health.history`).
- **Never published:** a payload that is not a JSON object, whose `auctions` is not a list of
  objects, or that has neither `auctions` nor the house's own fields (`check_payload`).
- **Exit code:** 0 when anything was fetched, 1 when nothing was, 2 without credentials. On the
  first run with nothing fetched no manifest is written at all.
- **Secrets:** error text carries the URL path and an error class; `Api.scrub` additionally removes
  the client id, the secret, the token and the Basic value from any text before it is printed or
  written. `main` prints no traceback.
- **Item metadata** (`fetch_item`): Forever's static data first, then Retail's, labelled by
  `source`; the app never uses a Retail vendor price (`sources/blizzard.item_record`). In neither:
  `{"missing": true}`, asked again after 25 days. A value in an unexpected shape becomes `null`.
  Before, a non-text name made the app refuse the whole items file.
- **Deterministic output:** houses sorted by id, snapshots by time/house/scope, health by
  house/scope, history items by key, `items.json.gz` with sorted keys, gzip `mtime=0`. Two runs
  with the same inputs and clock produce byte-identical files (test).

### Daily history: partial day and finalisation

- Each run folds new snapshots into `history/partial/<house>/<day>.json.gz` (not listed as a file;
  `history_partial` says how many snapshots it holds).
- A day is finished once, on the first run more than 3 h after it ends (`FINALIZE_GRACE_MS`), from
  the snapshots fetched for it. Its `snapshots` count is published (items and commodities files
  both count: 48 for a fully hourly day). A day with few snapshots is published as it is, never padded.
- A finished day is never rewritten, so its sha256 is stable. A snapshot for it that arrives later
  is left out.
- In the app (`hub.import_history`): the day in progress is not imported from the repo. Today's
  numbers come from the hourly snapshots through the app's own rollup (`sources='blizzard_api'`).
  When the finished day arrives it replaces that row only if it was built from more snapshots;
  the row is written with an upsert on (market, item, day), so there is never a second row. Demand
  rows are replaced per (market, item, day, source `repo`) and the model reads the best source per
  day, not a sum (`market/demand._best_per_day`). Tests:
  `test_partial_day_is_replaced_by_the_finished_day_not_added`,
  `test_a_day_published_again_replaces_the_earlier_one`, `test_own_rollup_with_as_many_snapshots_is_kept`.

## 4. The workflow (`.github/workflows/snapshot.yml`, `publish.sh`)

| concern | what it does | trade-off / limit |
|---|---|---|
| Two runs interleaving | `concurrency: snapshot`, never cancelled. `publish.sh` pushes with `--force-with-lease` against the commit the job last saw; if the branch moved, the job adopts what is published and pushes nothing that round. | The loser's round is lost and fetched again next hour. |
| Branch size | Every publish is a fresh root commit, force-pushed: the branch is always one commit (**observed**: `git rev-list --count` = 1; 504 MB checkout including git's copy on 2026-12-09). `publish.sh` warns above 900 MB. | Old commits are unreachable and collected by GitHub on its own schedule. No history of the data is kept, by design (retention). |
| Starting from nothing | `git ls-remote --exit-code`: only "branch does not exist" starts empty. Any other failure, or three failed clones, stops the job before it can publish. | A GitHub outage costs that run; the cron or the next chained run continues. |
| Failure notification | The run fails only when no round fetched anything or none could be published; GitHub then e-mails the owner (no secret needed). Partial failures: `::warning::`, the run summary (`$GITHUB_STEP_SUMMARY`) and the manifest. | E-mail depends on the owner's GitHub notification settings. |
| 60-day disable | Job `continue` calls `PUT /repos/{repo}/actions/workflows/snapshot.yml/enable` with the built-in token (`actions: write`). | **Untested, and assumed to reset the timer**: this is how the `keepalive-workflow` action's API mode works; GitHub does not document it. It writes nothing to the repository. The alternative, a periodic empty commit to `main`, is documented by the same tool as the older method and needs `contents: write` on `main`; not used, to keep the code branch free of bot commits. Whether the hourly push to `data` already counts as activity is unknown. |
| Skipped cron slots | Job `continue` starts the next run (`workflow_dispatch`, one of the events the built-in token may trigger) when the run succeeded and nothing else is waiting. The cron stays as the restart. `CHAIN_RUNS=off` (repository variable) turns it off. | **Untested.** Runs are then back to back, around the clock, on a public repository's free minutes. A failed run does not chain (it would restart at once); the cron picks up within its next slot. |
| Secrets in logs | `permissions: {}` by default; the snapshot job has `contents: write`, the `continue` job `actions: write` and no Blizzard secret. `persist-credentials: false`. `recipes.py` runs with the credentials removed from its environment. The push URL with the token is never echoed (`set +x`), and git's own messages go through a redactor. | GitHub also masks registered secrets; the redactor is the second layer. |
| Job time | Loop 330 min, last round starts at 300, a round stops requesting after 30 min, job timeout 350. | Checked by `tests/test_workflow.py`. |

## 5. What the importer does now (`core/goldintel/sources/hub.py`)

1. **Manifest first** (`read_manifest`): size-capped download, `format` must be supported, every
   1.0 key checked. Refused → nothing else is downloaded. The verdict is stored in
   `hub.manifest_check` (`ok`, `kind`: `unsupported_format` / `invalid_value` / `invalid_json` / …,
   or `download` when it never arrived, which is not a verdict on the manifest).
2. **Per file, all or nothing.** Size-capped gunzip (GI-025) → sha256 of the uncompressed bytes
   against the manifest → value check of the whole document → one transaction. A snapshot is one
   ingest batch (`repository.write_batch`, `with self.conn`); a history day is one commit. Any
   failure rolls back and the file is not added to `hub.imported` / `hub.history_done`.
3. **Snapshot checks** (`check_snapshot`): object; `auctions` a list of objects, or absent together
   with the house's own fields; per auction `id` 1..2^53, `item.id`, `quantity` ≥ 1, `unit_price` /
   `buyout` / `bid` whole copper 0..10^12, all strictly `int`. The same auction id twice with
   different contents refuses the file; an identical repeat is accepted and counted. **Measured**
   on the 360 real snapshots of 2026-12-09 (16,991,336 auctions): none refused; 3 identical repeats.
   Cost on the largest real snapshot (21 MB): JSON parse 0.38 s + check 0.21 s.
4. **Undeclared house:** a snapshot or history entry whose `house_id` is not in `houses` is refused
   before download and no market is created.
5. **Failure record** (`FailureLog`, setting `hub.failures`, at most 50): path, kind, class,
   reason, count, first/last time, state `open` → `recovered` (imported later) or `expired` (left
   the repo without ever importing: that file's data was never stored).
6. **What the last manifest listed** (`hub.manifest_state`): every snapshot time and history day per
   house with an imported flag, and the sanitised 1.1 sections. About 20 KB; no table.

## 6. Pipeline health report (`core/goldintel/sources/pipeline_health.py`)

`health(repo, now)` → dict. Read-only, no network, bounded lists (30).

| section | says |
|---|---|
| `status`, `reasons`, `unknown` | `healthy` / `unknown` / `degraded` / `failing` / `off`. `healthy` needs every check to have an answer and pass; anything without data is listed in `unknown` and caps the status at `unknown`. |
| `sync` | last app-side check: state, time, error |
| `manifest` | validation (`valid` / `rejected` / `unsupported_format` / `not_downloaded` / `unknown`), reason, format, generated/read time, attribution present, retention |
| `freshness` | manifest age, newest snapshot and its age; `fresh` ≤ 3 h, `stale`, `dead` > 24 h |
| `fetch` | the data repo's own run health, or "derived from the snapshot list" for a 1.0 manifest |
| `houses[].scopes{}` | published in 24 h, hours with a snapshot, largest gap, coverage (`hourly` ≤ 2 h gap / `gaps` / `broken` > 12 h / `none`), last successful fetch and its basis, consecutive failures, last error class, imported / not imported, newest ingest batch |
| `missing` | houses and scopes with nothing published |
| `coverage_24h` | counts over the houses this app imports |
| `import` | `imported` / `partial` / `failed` / `behind` / `unknown`, counts, skipped with reasons (unused house, waiting for retry, deferred), failed with class and reason |
| `history` | days published, gaps per house, thin days (< 24 of 48 snapshots), days not imported, the day in progress (`null` when the manifest doesn't list it) |
| `integrity`, `recovery` | open integrity failures, open transport failures, recovered and lost counts; `none_needed` / `recovering` / `retrying` / `recovered` / `unrecovered` |
| `parity` | does the repo's demand classifier match this app's (`match` / `differs` / `unknown`) |
| `items` | count, pending, missing |

Basis of the thresholds (also returned in `thresholds`): hourly publishing is the workflow's schedule
(**assumed**); 12 h is `market/lifecycle.MAX_GAP_MS` (**verified**, the classifier's own limit).
Only houses the app imports (`HouseFilter`'s rule) affect the status. Thin history days are listed
but do not change the status (each row already carries its snapshot count into its confidence);
missing days do.

With today's published data (format 1.0, about half the hours missing) the report reads `degraded`:
snapshots not hourly, plus `unknown` entries for the fetch failures and the classifier parity that a
1.0 manifest cannot state.

### API route (not wired here; `api/server.py` is outside this change)

`GET /api/pipeline/health` → `pipeline_health.health(repo, now)`; see the hand-over note for the
handler and the `test_routes_all` case.

### Third-party sales (opt-in; `core/goldintel/sources/external_sales.py`, docs/EXTERNAL_SALES.md)

A second, separate inbound pipeline, off by default: TradeSkillMaster's measured sales from Umbral Market (per
Blizzard house, hourly at most once per house, only when Umbral's `/houses` index shows newer data) and from TSM's
public region file (at most daily, conditional requests). It runs on its own worker (`ExternalSalesWorker`, switch
`GOLDINTEL_EXTERNAL_SALES`), never on the import thread or in a request. Each document is validated before anything
is stored (shape and named fields/columns, integer ids, ranges); a structural problem or more than 10% bad rows
refuses the whole file, fewer are counted. Failures (refused, http_*, network, rate_limited) are kept in
`xsales.failures` and shown in `pipeline_health.health(...)["external_sales"]` (and so in Data health) with their own
status; they never change the data repo's status. A 429 stops requests to that source until `Retry-After`. The rows
(`external_sales`, migration 22) never flow back out: not to the data repo, not to the shared-sales collector, not to
the addon data file (`test_external_sales_never_reach_anything_published`).

## 7. Tests

| where | what |
|---|---|
| `Gold-Intel-Database/tests/test_fetch.py` | retries, `Retry-After`, deadline, token renewal; partial and total failure and recovery; index fallback; payloads never published; manifest 1.0 contract and 1.1 additions; determinism; retention; history finalisation; item metadata; secrets in logs, summary and manifest; pinned statistics vectors |
| `…/tests/test_publish.py` | one commit, lease, invalid manifest, token redaction (local bare repository) |
| `…/tests/test_workflow.py` | static checks of the workflow text |
| `core/tests/test_hub_faults.py` | 24 snapshot faults and 10 history faults (nothing stored, not marked imported, recorded, recovers); gzip bombs; failure mid-write; backoff; undeclared house; 16 manifest faults; old manifests; partial-day replacement; document contracts |
| `core/tests/test_pipeline_health.py` | every status, coverage and freshness thresholds, repo-side failures, unused houses, recovery, history gaps, parity, read-only, bounded, end to end through the fetcher |

## 8. Open, and what could not be verified here

- **The GitHub Action was not run.** The workflow's shell was executed locally against a bare
  repository with stand-ins for `python`; `gh api … /enable`, `gh workflow run`, the `concurrency`
  hand-over between chained runs, `inputs.*` on a scheduled event and the e-mail on failure are
  untested. Run "Run workflow" once after merging and watch one hand-over.
- **The Blizzard API was not called.** Rate-limit behaviour is tested against a stand-in; Blizzard's
  real `Retry-After` values and its 401 on an expired token are assumed to follow HTTP.
- **`lifecycle.py` in the data repo is still the older copy.** Until the app's
  `core/goldintel/market/lifecycle.py` is copied over it, the report will say
  `parity.demand_classifier = differs` once the new fetcher publishes its hash, and the repo's
  `sales_hi` stays below the app's for items with never-seen sales.
- **The app's `data-repo/` mirror** still holds the older fetcher; copy the three files from the
  data repo once they are committed so the parity tests run against what publishes.
- Retention (finding 12) is the owner's decision.
- The health report is not shown in the dashboard yet.
