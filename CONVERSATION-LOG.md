# KL Wetzlar pipeline conversation log

**Date:** 2026-11-29  
**Purpose:** Preserve the project decisions, requests, outcomes, and current operating notes for a future handoff.

This is a chronological handoff summary of the 47 stored user-facing conversation turns plus the current log request; it is not a verbatim transcript. It excludes internal system/tool instructions. A few turns in the stored history had no saved assistant text; their requests are still represented below.

## Chronological history

### KLB workbook review and statistics

- The user asked whether the KLB workbook could be inspected. It had 15 team sheets, five original columns, nine teams with player rows, and six empty sheets.
- The user requested `Starter`, `Torwart`, `Cleansheet`, and `Captain` statistics from merged match details. The workbook was also given `Unused Torwart` and `substitute` metrics while standardizing the player data.
- The user asked which teams had data and which did not. The six empty sheets were named and later populated from available matchday lineups. Missing IDs/names and absent match lineups were documented rather than guessed.
- The user requested column reordering, counts of finished/completed fixtures per team, and analysis of whether `Starter + substitute` exceeded each team’s fixture count. No player exceeded the fixture limit. `substitute` was clarified as being named in the matchday squad, not proof of entering the game; this explains why it can exceed `Appearances`.
- The `Starter` column was moved after `Appearances` as requested.
- The user asked how match details were crawled from FUSSBALL.DE and how to run a manual, local pipeline without a server.

### Shared pipeline and league data

- The user requested match-detail crawling for KLC and KLC 2, matching KLB’s folder organization. Fixture and match-ID inputs were consolidated into each league’s `lineup-results` folder; KLC’s simplified fixture data was retained separately.
- The Python and PowerShell crawlers were centralized under `scripts\`, and `run-pipeline.ps1` was created as the shared entry point. It supports selecting a league, resuming or refreshing crawls, plan-only validation, and skipping stages.
- The pipeline generated match details and merged lineup/detail files for KLC and KLC 2 (210 records each) and resumed KLB (240 records). Lineup error files showed no request failures; match-detail logs retained parse warnings.
- The user asked what the pipeline does, whether it updates Excel, and whether it includes the FUSSBALL.DE scraper. It does fetch lineups and match details, merge them, and update workbooks by default. It uses local fixture schedules and per-team squad JSON files; it does not refresh those source files.
- The KLC and KLC 2 workbooks were updated to match KLB’s 11-column schema. A first KLC attempt was blocked by an Excel lock; the later retry succeeded.

### Missing team sheets

- Fixture/workbook comparisons found 16 KLB teams vs. 15 sheets, 15 KLC teams vs. 14 sheets, and 15 KLC 2 teams vs. 15 sheets.
- The missing sheets were **VfB Aßlar II** in KLB and **SG Eintracht 05 Wetzlar II** in KLC. The KLB squad JSON was moved into KLB’s `Teams` folder.
- Lineup checks found 15 finished matches with lineup data for each team. KLB had 40 distinct player IDs; KLC had 37. KLC also had three `k.A.` lineup entries without player IDs and two scheduled fixtures without match IDs.
- The two sheets were created in their workbooks with the existing 11-column layout. KLB received 40 player rows and KLC 37. With no usable team-stat rows for these teams, `Appearances` uses the available starter count and `Minutes` is blank. The three KLC entries without IDs were omitted rather than assigned guessed identities.

### Obfuscation and operating questions

- The user asked whether obfuscated data is decoded. The lineup crawler decodes player names using the shared root-level `glyph-map.json`; unmapped glyphs can remain unresolved. The match-detail crawler uses the map for referee names only and records warnings if decoding fails.
- Current saved lineups had no unresolved name placeholders, but match-detail logs contained unresolved referee-name warnings: KLB 10, KLC 81, KLC 2 77. A fresh crawl decodes only characters covered by the map. Default mode resumes cached results; `-RefreshLineups` and `-RefreshDetails` force fetches.
- The pipeline starts at `run-pipeline.ps1` and can be run in PowerShell from the project folder. The user asked about handing the setup to another laptop, so runtime, network, file layout, workbook locking, and validation prerequisites were documented.
- `requirements.txt` contains the Python package dependency `openpyxl==3.1.5`; Python itself must be installed separately and be available as `python`.
- The user requested a shareable package. `KL webscrapper.zip` was created as a ZIP of the full project folder, and later refreshed as project files changed.
- The user requested progress percentages. The lineup fetcher now displays a PowerShell progress bar; the match-detail fetcher displays an updating terminal bar. Progress is per fetch stage and league, not one overall ETA.

### Workbook relocation and cleanup

- The three pipeline-managed workbooks were moved to the project root beside `run-pipeline.ps1`:
  - `KLB Teams 2627.xlsx`
  - `KLC 1 Teams 2627.xlsx`
  - `KLC 2 Wetzlar 2627.xlsx`
- Runner references and the pipeline/setup documentation were updated. The older, unreferenced KLB `Teams 2627.xlsx` workbook was then deleted. Team JSON files remain under the league `Teams` folders.
- All three leagues passed `run-pipeline.ps1 -PlanOnly` after relocation. The ZIP was refreshed and verified to use the root-level workbook paths and exclude the deleted workbook.
- The user asked what the two crawlers collect. The lineup crawler gets starting lineups, substitutes, coaches, player IDs, shirt numbers, and markers. The match-details crawler gets match metadata and events such as goals, cards, substitutions, and event minutes.
- The user requested that conversation history be preserved for future handoffs. This file records the project requests, decisions, outcomes, and current state; it has been added to the ZIP package.
- The shared `glyph-map.json` was moved from the KLC league folder to the project root, alongside `run-pipeline.ps1`, and the runner, lineup-fetcher default, and setup documentation were updated.

## Current project layout and behavior

- Entry point: `run-pipeline.ps1`; shared crawlers and updater: `scripts\`.
- Three Excel workbooks are at the project root beside the runner. Per-team squad JSON files remain in each league’s `Teams\` folder.
- Each league has its own `lineup-results\` data. Fixture schedules remain local inputs; the runner now refreshes squad JSON files from each league's `team_ids.json` before the existing lineup, match-detail, and workbook stages.
- The new squad-stat fetcher preserves files for unpublished team pages, commits updates only after all published pages in a league fetch and parse successfully, and reports unresolved player-name glyphs without guessing names.
- The default run processes all leagues and updates Excel. It resumes cached data unless refresh switches are used. Close Excel before a live run; use `-PlanOnly` for offline validation.
- `requirements.txt` lists Python packages only. Install dependencies with `python -m pip install -r requirements.txt`; Python, PowerShell, and network access to FUSSBALL.DE are separate requirements.
- The handoff package is the root-level `KL webscrapper.zip` in this project folder. Extract it with its folder hierarchy intact.

## Availability reporting and reconciliation

- Normal pipeline runs create `pipeline-reports\team-data-availability.csv` for the selected leagues. It records each team's availability status, saved/refreshed player counts, unresolved-name count and player IDs, last successful refresh, and reconciliation outcome.
- Fetch statuses are `Updated`, `Unpublished`, `Failed`, and `Not committed`. A failed page prevents all staged squad updates for that league from being committed. Unpublished pages retain saved data and are not treated as zero-stat teams.
- The updater validates squad JSON structure and player IDs, then reconciles published appearances against local starts and finished matches, compares player goal totals against identifiable goal events, and reports lineup IDs absent from published squad data. Reconciliation warnings are informational and do not stop the pipeline.
- `-PlanOnly` stays read-only and does not create the report or run reconciliation. No full live crawl has been run to generate or populate the new report.
- `PIPELINE.md` and `REQUIREMENTS.md` document the report and checks. Focused tests cover report initialization, fetch outcomes, unpublished teams, and reconciliation results.
- Current validation: all 11 unit tests pass, and `.\run-pipeline.ps1 -PlanOnly` passes for KLB, KLC, and KLC 2. A live crawl was intentionally not run.
- After the user asked to see the availability log in the terminal, the runner was updated to print a compact per-team table after a successful run. It includes league/team, fetch status, player counts, unresolved names, reconciliation status, and warning counts.

## Latest validation and cautions

- The all-league plan-only check and focused tests passed after the availability-report changes.
- No live crawl was performed during the workbook relocation, package, or progress-bar changes.
- Review each league’s `lineup-errors.json` and `match-details-errors.json` after live runs. The shared glyph map may need updating if FUSSBALL.DE changes its obfuscation fonts.
- The tagged `RSV Büblingshausen III 2627.json` file was not part of the missing-team sheet work; it belongs to a different KLB team.

## Optional Kinzenbach pipeline refresh

- On 2026-12-16, the user asked for the pipeline to offer Kinzenbach as a special case with an explicit yes/no terminal answer, and asked for this log and the ZIP package to be updated. The user selected a full automatic KLB Gießen refresh rather than a roster-only update or a manually maintained fixture input.
- After the selected Wetzlar pipeline work completes, `run-pipeline.ps1` now prompts for exactly `yes` or `no` (case-insensitive, with invalid input re-prompted). `-PlanOnly` remains offline and does not ask; `-SkipWorkbook` skips the Kinzenbach prompt.
- The optional branch refreshes SG Kinzenbach II squad statistics, discovers the team's season fixtures from its FUSSBALL.DE match plan, keeps verified completed KLB Gießen Gr. 1 fixtures, fetches lineups and match events, then updates both `SG Kinzenbach II 2627.xlsx` and `SG Kinzenbach II 2627 - Deutsch.xlsx`.
- The English and German team-sheet headers are preserved. The report tables, screening counts, and dashboard charts are regenerated from the refreshed team sheet; outfield candidates continue to include players at or above 0.50 goals/appearance. Refreshed same-match substitute-goal counts are labelled unverified because the crawler does not confirm that a listed substitute entered.
- Added `Kinzenbach 2627\team_ids.json` and a squad JSON name cache seeded from the existing workbook. Fifty of the 51 cached player names were available; one ID remains blank and is not guessed. The separate Kinzenbach availability report is written to `pipeline-reports\kinzenbach-team-data-availability.csv`.
- If the FUSSBALL.DE score font is unmapped, clean-sheet counts can use parsed match goal events. A read-only live fixture discovery found 11 verified completed KLB fixtures; no workbook refresh or full live pipeline run was performed.
- Focused tests cover fixture filtering/deduplication, verified-result selection, German header retention, event-based clean-sheet calculation, and report/chart refresh in both workbook languages. The refreshed ZIP and final validation results are recorded after packaging below.

## Player-name omission incident and correction

- On 2026-12-04, the user identified that several player sheets contained player IDs but blank names, despite names being available in the fetched matchday lineup data.
- Root cause: `scripts\merge-and-update.py` used lineup names to calculate match metrics but did not use them to populate the workbook. For players whose IDs were already present in a sheet, the updater preserved the existing blank `Name` value. The validation checked sheet headers and squad JSON structure/IDs, but did not require a player name, so it allowed the blank cells to be saved. Teams with unpublished squad pages were especially affected because they did not provide a named squad JSON roster.
- Initial correction: the updater filled missing workbook names from matchday lineup `FirstName`/`LastName` and preserved valid existing/squad names. Focused tests covered lineup-name backfill and missing-name validation.
- The lineup-name resolver also normalizes the observed Windows-1252/UTF-8 mojibake variants so valid accented spellings are not incorrectly treated as conflicting names.
- The user's 10 requested team sheets were repaired from cached squad/lineup data: 56 blank names in KLC, 237 in KLC 2, and none in the KLB TSV Albshausen sheet (already populated). All player rows in those requested sheets now have names.
- On 2026-12-04, the user noted that KLC 2's `TSV Albshausen II` sheet was another omitted case: all 33 player-name cells were blank. Fifteen IDs matched named rows in the Excel workbooks; with the user's approval to use local lineup data as well, all 33 names were filled from the cached squad/lineup sources and verified in the workbook.
- The KLC 2 dry-run exposed a separate FC Spartak Wetzlar II squad record with no name in the cached lineups (`032OH5F1UG000000VS5489C2VSKIU8BJ`). The user then clarified that missing names must not stop the pipeline: keep the player ID row, leave its `Name` cell blank, and list the unresolved ID in the availability report for later resolution. The updater, report schema, terminal summary, tests, and documentation were changed to follow this policy.
- With the revised behavior, `.\run-pipeline.ps1 -PlanOnly` passes for KLB, KLC, and KLC 2 even with the unresolved FC Spartak name; it is retained as a blank cell and reported. All 15 unit tests pass. No live crawl or workbook refresh was run.

## Kinzenbach pipeline integration validation and package

- The final test run passed all 21 unit tests. The Python scripts and `run-pipeline.ps1` passed syntax checks, and the fixture discovery dry-run found 11 verified completed KLB Gießen fixtures without writing project data.
- The refreshed `KL webscrapper.zip` includes the optional Kinzenbach pipeline scripts, tests, configuration/name cache, documentation, and both integrated English and German workbooks. It excludes `.git`, generated Python bytecode/cache directories, the archive itself, and the deleted standalone Kinzenbach scouting-report workbook.
- No full live pipeline run or Kinzenbach workbook refresh was performed.
