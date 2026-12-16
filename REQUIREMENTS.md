# Setup and distribution requirements

## Runtime requirements

- A Windows computer with PowerShell available. Windows PowerShell 5.1 or PowerShell 7 is a suitable target.
- Python 3 installed and available as `python` in PowerShell's `PATH`. The pipeline invokes that command.
- Install the Python dependency from this folder:

  ```powershell
  python -m pip install -r requirements.txt
  ```

  The only third-party Python dependency is `openpyxl`. The scripts otherwise use Python's standard library. This workspace has been checked with Python 3.14.6 and `openpyxl` 3.1.5.
- The PowerShell execution policy must allow the local script to run. Follow the laptop owner's or organization's policy; do not lower machine-wide security settings just for this pipeline.
- Internet access to FUSSBALL.DE over HTTPS is needed for team-stat, lineup, and match-detail fetching.

## Files and folder layout

Distribute the whole `KL Wetzlar 2627` folder, keeping its names and structure intact. The runner resolves paths relative to itself, but expects these files and folders:

- `run-pipeline.ps1`, `scripts\`, `requirements.txt`, `PIPELINE.md`, and `CONVERSATION-LOG.md`
- `KLB Wetzlar 2627\`, `KLC Wetzlar 2627\`, and `KLC 2 Wetzlar 2627\`
- Each league's `lineup-results\matches.json`, `lineup-results\matchids.txt`, and `lineup-results\players.csv`
- Each league's `team_ids.json`, which maps team names to FUSSBALL.DE team IDs
- The root-level workbooks `KLB Teams 2627.xlsx`, `KLC 1 Teams 2627.xlsx`, and `KLC 2 Wetzlar 2627.xlsx`
- Each league's `Teams\` folder with its per-team squad JSON files
- `scripts\fetch-team-stats.py`, which refreshes those squad files before the existing crawl stages
- `scripts\team_data_report.py`, which initializes the generated availability report
- Optional Kinzenbach inputs: `Kinzenbach 2627\team_ids.json` and the seeded `Kinzenbach 2627\Teams\SG Kinzenbach II.json` name cache
- Optional Kinzenbach workbooks: `SG Kinzenbach II 2627.xlsx` and `SG Kinzenbach II 2627 - Deutsch.xlsx`
- `scripts\fetch-kinzenbach-fixtures.py` and `scripts\refresh-kinzenbach-reports.py` for the opt-in KLB Gießen branch
- Root-level `glyph-map.json`, shared by the fetchers for obfuscated text

A normal pipeline run creates `pipeline-reports\team-data-availability.csv` for the selected leagues. It is an output and does not need to exist before running.

If using `-SkipLineups`, the cached `lineups.json` and `players.csv` must also exist. If using `-SkipDetails`, the cached `all-match-details.json` must exist.

## Running safely

- Extract or copy the folder to a writable local directory. OneDrive or other sync tools may temporarily lock workbooks; avoid running while files are syncing.
- Close the Excel workbooks before a run. Do not run two pipeline instances at the same time.
- Start with a validation-only run:

  ```powershell
  .\run-pipeline.ps1 -PlanOnly
  ```

  This checks inputs without network requests or file changes. Then test one league, for example `.\run-pipeline.ps1 -League KLB`, before running all leagues.
- After a normal Wetzlar run, the runner asks whether to refresh Kinzenbach. Enter exactly `yes` or `no`; answering `yes` fetches the latest squad, discovers verified completed KLB Gießen fixtures, refreshes the match data, and updates both Kinzenbach workbooks. `-PlanOnly` does not ask or run this network-dependent branch. `-SkipWorkbook` also skips the prompt.
- The default is resume mode and reuses unchanged cached data. `-RefreshLineups` and `-RefreshDetails` force those stages to fetch again and will take longer.
- Review `lineup-errors.json` and `match-details-errors.json` under each league's `lineup-results\` folder. Unknown glyph mappings can remain unresolved and are reported by the match-detail fetcher.
- The pipeline refreshes published per-team squad JSON files before fetching lineups and match details. Unpublished pages are skipped with a warning and their existing files are preserved; other fetch or parse failures leave that league's squad files unchanged and stop later stages.
- Review the terminal's per-team summary table or `pipeline-reports\team-data-availability.csv` after a normal run for page status and reconciliation warnings. Reconciliation warnings are diagnostic; unpublished teams are not evaluated as zero-stat teams. `-PlanOnly` remains read-only and does not produce this report.
- The pipeline does not refresh fixture schedules. Update those inputs separately when required.
- The Wetzlar fixture schedules are local inputs and remain manually maintained. Kinzenbach is the exception: when selected, its completed KLB Gießen fixtures are discovered from the official team match plan.
- The workbooks contain player and team performance data. Share the package only with people authorized to receive that data.

## Making a portable package

For this PowerShell-based project, the simplest distribution is a ZIP of the entire `KL Wetzlar 2627` folder. In File Explorer, right-click the folder and choose **Compress to ZIP file**. Include the scripts, documentation, requirements file, glyph map, league folders, source JSON/CSV files, and workbooks; preserve the folder hierarchy.

Do not include a local `.venv`, temporary workbook files, or unrelated files. The ZIP is not a standalone application: the recipient still needs PowerShell, Python, the Python dependency, and internet access for fresh fetches. After extracting it, the recipient should install dependencies and run `-PlanOnly` before doing a live update.

An installer or single executable would be a separate packaging project. It would need to bundle or install Python and `openpyxl`, preserve the data-folder layout, and be tested on a clean Windows laptop. A ZIP is easier to maintain and is the recommended first handoff.
