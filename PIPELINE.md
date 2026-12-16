# KL Wetzlar data pipeline

Run the shared pipeline manually from this folder in PowerShell:

```powershell
.\run-pipeline.ps1
```

By default it processes KLB, KLC, and KLC 2 in sequence. It first refreshes the per-team squad statistics for all selected leagues, then fetches matchday lineups and match details, merges those JSON files, and updates the league workbooks. After the Wetzlar workbooks finish, the terminal asks whether to also refresh Kinzenbach. Enter exactly `yes` or `no` (case-insensitive); invalid answers are re-prompted. Close the workbooks in Excel before running it so Windows can replace them.

Useful options:

```powershell
.\run-pipeline.ps1 -PlanOnly
.\run-pipeline.ps1 -League KLC
.\run-pipeline.ps1 -League KLC2 -RefreshLineups -RefreshDetails
.\run-pipeline.ps1 -SkipLineups
.\run-pipeline.ps1 -League KLC -SkipWorkbook
```

`-PlanOnly` validates local Wetzlar inputs without making web requests or changing files; it does not show the Kinzenbach prompt. `-SkipWorkbook` also suppresses the prompt and leaves all workbooks unchanged. Squad statistics are refreshed on every normal run from the team IDs in each league's `team_ids.json`; the lineup and match-detail stages retain their existing resume behavior. `-RefreshLineups` and `-RefreshDetails` force those stages to fetch again. Use `-SkipLineups` or `-SkipDetails` only when the corresponding cached outputs are already present. If Kinzenbach is accepted, the same skip and refresh switches apply to its data stages.

### Optional Kinzenbach refresh

Answering `yes` runs the separate `Kinzenbach 2627` branch. It refreshes the published SG Kinzenbach II squad statistics, discovers the season's KLB Gießen Gr. 1 fixtures from the team's official FUSSBALL.DE match plan, keeps only verified completed league matches, fetches lineups and match events, and updates both root-level Kinzenbach workbooks. The English and German team-sheet headers are preserved. The scouting tables, screening counts, and dashboard charts are then regenerated in both languages from the refreshed team sheet; outfield candidates continue to use the 0.50 goals/appearance threshold.

The fixture list is refreshed automatically; no manual Gießen fixture file is required. The pipeline only counts official match-plan entries marked as verified results as completed. If the score font is not available in `glyph-map.json`, and the match detail contains recognized goal events, clean-sheet metrics are derived from those events instead of treating an unreadable score as zero. `Kinzenbach 2627\Teams\SG Kinzenbach II.json` is seeded from the existing workbook to retain known player names when the squad page uses an unmapped font. If a new player's name is not available from either the squad page, cached names, or lineups, the player ID is kept and reported unresolved rather than guessed.

The Kinzenbach availability/reconciliation output is kept separately at `pipeline-reports\kinzenbach-team-data-availability.csv`. Newly refreshed scouting rows mark same-match goals after substitute entry as unverified because the current crawler does not confirm that a listed substitute entered the match.

During live runs, PowerShell shows a percentage progress bar for lineup fetching, and match-detail fetching displays its own updating percentage bar in the terminal. Progress is per fetch stage and resets for each league; it is not an overall ETA.

The pipeline uses:

- KLB: `KLB Wetzlar 2627\lineup-results\matches.json`
- KLC: `KLC Wetzlar 2627\lineup-results\matches.json` (the former simplified file is retained as `matches-simplified.json`)
- KLC 2: `KLC 2 Wetzlar 2627\lineup-results\matches.json`

It updates `KLB Teams 2627.xlsx`, `KLC 1 Teams 2627.xlsx`, and `KLC 2 Wetzlar 2627.xlsx` from the pipeline root, alongside `run-pipeline.ps1`. If selected, the special branch also updates `SG Kinzenbach II 2627.xlsx` and `SG Kinzenbach II 2627 - Deutsch.xlsx`. The per-team squad JSON files remain in each league's `Teams\` folder. Workbook columns are kept in this order: `Player ID`, `Name`, `Appearances`, `Starter`, `substitute`, `Minutes`, `Goals`, `Torwart`, `Unused Torwart`, `Cleansheet`, `Captain`; German column labels are retained in the German Kinzenbach workbook.

The team-stat stage fetches each team's squad page using its ID in `team_ids.json`, then updates the corresponding per-team squad JSON file by team ID. It creates a file for a listed team that does not yet have one. Pages explicitly marked as unpublished are skipped and any existing JSON for that team is preserved. If another team page fails to fetch or parse, that league's existing squad files are preserved and later pipeline stages do not run. When a page uses a font missing from `glyph-map.json`, the fetcher reuses names from the existing squad file or cached `players.csv`; an otherwise unknown player's squad-page name may remain blank rather than being guessed. The workbook updater also uses player names from matchday lineups to fill missing squad names, including existing player-ID rows. If no source provides a name, the player row is kept, its `Name` cell remains blank, and processing continues; the unresolved count and player IDs are recorded in the availability report. Players absent from squad files but present in completed-match lineups are added with `Appearances` equal to their starter count and blank minutes, matching the current KLB handling. The `substitute` count means named in the matchday squad, not confirmed minutes played. Only `finished` and `completed` matches contribute to the match-derived columns.

Every normal run creates or refreshes `pipeline-reports\team-data-availability.csv` for the selected leagues. It records each team's fetch status (`Updated`, `Unpublished`, `Failed`, or `Not committed`), saved/refreshed player counts, unresolved names, last successful refresh, and reconciliation results. After a successful run, the runner also displays a compact per-team table in the terminal. The report keeps the last successful refresh time when a page is unavailable or a league's staged updates are not committed.

The updater validates squad-file structure and player IDs before reconciliation; invalid files stop the update with an explicit error. Missing names alone do not stop workbook updates: unresolved player IDs are listed in `unresolved_player_ids` and counted in `unresolved_name_count` in `pipeline-reports\team-data-availability.csv`, and are also shown in the terminal summary. Reconciliation compares published appearances with locally counted starts and finished matches, compares player goals with identifiable match goal events, and notes lineup player IDs missing from published squad data. These reconciliation findings are diagnostic warnings and do not stop the pipeline. Unpublished teams are marked `Not checked`, rather than treated as having zero statistics. `-PlanOnly` does not create the report or run reconciliation, but its offline workbook dry-run still exercises workbook updates without saving.

This runner does not refresh fixture schedules; they remain local inputs and must be updated separately when they change.

For setting up the pipeline on another Windows computer, see [REQUIREMENTS.md](./REQUIREMENTS.md). Python dependencies are listed in [requirements.txt](./requirements.txt). [CONVERSATION-LOG.md](./CONVERSATION-LOG.md) summarizes the project history and current handoff state. The recommended handoff is a ZIP of the complete folder with its directory structure preserved.
