param(
    [ValidateSet("All", "KLB", "KLC", "KLC2")]
    [string]$League = "All",
    [switch]$SkipLineups,
    [switch]$SkipDetails,
    [switch]$SkipWorkbook,
    [switch]$RefreshLineups,
    [switch]$RefreshDetails,
    [switch]$PlanOnly
)

$ErrorActionPreference = "Stop"

$workspaceRoot = $PSScriptRoot
$scriptsRoot = Join-Path $workspaceRoot "scripts"
$reportScript = Join-Path $scriptsRoot "team_data_report.py"
$teamStatsScript = Join-Path $scriptsRoot "fetch-team-stats.py"
$lineupScript = Join-Path $scriptsRoot "fetch-lineups.ps1"
$detailsScript = Join-Path $scriptsRoot "fetch-match-details.py"
$mergeScript = Join-Path $scriptsRoot "merge-and-update.py"
$kinzenbachFixturesScript = Join-Path $scriptsRoot "fetch-kinzenbach-fixtures.py"
$kinzenbachReportsScript = Join-Path $scriptsRoot "refresh-kinzenbach-reports.py"
$glyphMap = Join-Path $workspaceRoot "glyph-map.json"
$availabilityReport = Join-Path $workspaceRoot "pipeline-reports\team-data-availability.csv"
$kinzenbachRoot = Join-Path $workspaceRoot "Kinzenbach 2627"
$kinzenbachTeamId = "02I8LDHEA8000000VS5489B2VSVC88K8"
$kinzenbachTeamName = "SG Kinzenbach II"
$kinzenbachCompetition = "KLB Gießen Gr. 1"
$kinzenbachSeason = "2627"
$kinzenbachWorkbook = Join-Path $workspaceRoot "SG Kinzenbach II 2627.xlsx"
$kinzenbachGermanWorkbook = Join-Path $workspaceRoot "SG Kinzenbach II 2627 - Deutsch.xlsx"
$kinzenbachAvailabilityReport = Join-Path $workspaceRoot "pipeline-reports\kinzenbach-team-data-availability.csv"
$pythonCommand = Get-Command python -ErrorAction Stop

$leagues = @(
    [PSCustomObject]@{
        Key = "KLB"
        Name = "KLB Wetzlar"
        Root = Join-Path $workspaceRoot "KLB Wetzlar 2627"
        Season = "2627"
        Matches = "lineup-results\matches.json"
        Workbook = "KLB Teams 2627.xlsx"
    },
    [PSCustomObject]@{
        Key = "KLC"
        Name = "KLC Wetzlar"
        Root = Join-Path $workspaceRoot "KLC Wetzlar 2627"
        Season = "2627"
        Matches = "lineup-results\matches.json"
        Workbook = "KLC 1 Teams 2627.xlsx"
    },
    [PSCustomObject]@{
        Key = "KLC2"
        Name = "KLC 2 Wetzlar"
        Root = Join-Path $workspaceRoot "KLC 2 Wetzlar 2627"
        Season = "2627"
        Matches = "lineup-results\matches.json"
        Workbook = "KLC 2 Wetzlar 2627.xlsx"
    }
)

if ($League -ne "All") {
    $leagues = @($leagues | Where-Object { $_.Key -eq $League })
}

foreach ($requiredScript in @($reportScript, $teamStatsScript)) {
    if (-not (Test-Path -LiteralPath $requiredScript -PathType Leaf)) {
        throw "Required pipeline script is missing: $requiredScript"
    }
}

foreach ($config in $leagues) {
    $leagueRoot = $config.Root
    $dataDir = Join-Path $leagueRoot "lineup-results"
    $matchesFile = Join-Path $leagueRoot $config.Matches
    $workbook = Join-Path $workspaceRoot $config.Workbook
    $teamsDirectory = Join-Path $leagueRoot "Teams"
    $teamIdsFile = Join-Path $leagueRoot "team_ids.json"
    $matchIds = Join-Path $dataDir "matchids.txt"
    $playersFile = Join-Path $dataDir "players.csv"
    $lineupsFile = Join-Path $dataDir "lineups.json"
    $detailsOutput = Join-Path $dataDir "all-match-details.json"

    foreach ($requiredPath in @(
        $leagueRoot,
        $teamsDirectory,
        $teamIdsFile,
        $matchesFile,
        $matchIds,
        $glyphMap,
        $workbook
    )) {
        if (-not (Test-Path -LiteralPath $requiredPath)) {
            throw "Required pipeline input is missing: $requiredPath"
        }
    }
    if ($SkipLineups) {
        foreach ($cachedLineupFile in @($playersFile, $lineupsFile)) {
            if (-not (Test-Path -LiteralPath $cachedLineupFile -PathType Leaf)) {
                throw "Cannot skip lineup fetching because a cached lineup file is missing: $cachedLineupFile"
            }
        }
    }
    if ($SkipDetails -and -not (Test-Path -LiteralPath $detailsOutput -PathType Leaf)) {
        throw "Cannot skip match-detail fetching because the cached file is missing: $detailsOutput"
    }

    Write-Host "`n=== Preflight: $($config.Name) ===" -ForegroundColor Cyan
    $teamStatsValidationArgs = @(
        $teamStatsScript,
        "--league-root", $leagueRoot,
        "--season", $config.Season,
        "--dry-run"
    )
    & $pythonCommand.Source @teamStatsValidationArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Team ID or squad-file validation failed for $($config.Name)."
    }

    if ($PlanOnly) {
        $validationArgs = @($mergeScript, "--league-root", $leagueRoot, "--workbook", $workbook, "--validate-only")
        & $pythonCommand.Source @validationArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Workbook or team-stat validation failed for $($config.Name)."
        }

        $detailsArgs = @(
            $detailsScript,
            "--league-root", $leagueRoot,
            "--matches-file", $matchesFile,
            "--competition", $config.Name,
            "--glyph-map", $glyphMap,
            "--dry-run"
        )
        & $pythonCommand.Source @detailsArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Input validation failed for $($config.Name)."
        }

        if (Test-Path -LiteralPath $detailsOutput -PathType Leaf) {
            $updateArgs = @($mergeScript, "--league-root", $leagueRoot, "--workbook", $workbook, "--dry-run")
            & $pythonCommand.Source @updateArgs
            if ($LASTEXITCODE -ne 0) {
                throw "Offline workbook validation failed for $($config.Name)."
            }
        }
        else {
            Write-Host "Workbook refresh will be checked after match details are fetched."
        }
    }
}

if ($PlanOnly) {
    Write-Host "`nPlan validation completed. No requests were made and no files were changed." -ForegroundColor Green
    return
}

$reportArgs = @($reportScript, "--report-file", $availabilityReport)
foreach ($config in $leagues) {
    $reportArgs += @("--league", $config.Name, $config.Root)
}
& $pythonCommand.Source @reportArgs
if ($LASTEXITCODE -ne 0) {
    throw "Could not initialize team availability report: $availabilityReport"
}

foreach ($config in $leagues) {
    Write-Host "`n=== Refreshing team stats: $($config.Name) ===" -ForegroundColor Cyan
    $teamStatsArgs = @(
        $teamStatsScript,
        "--league-root", $config.Root,
        "--season", $config.Season,
        "--competition", $config.Name,
        "--report-file", $availabilityReport
    )
    & $pythonCommand.Source @teamStatsArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Team-stat refresh failed for $($config.Name); remaining pipeline stages were not run. Review $availabilityReport."
    }
}

foreach ($config in $leagues) {
    $leagueRoot = $config.Root
    $dataDir = Join-Path $leagueRoot "lineup-results"
    $matchesFile = Join-Path $leagueRoot $config.Matches
    $workbook = Join-Path $workspaceRoot $config.Workbook
    $lineupsFile = Join-Path $dataDir "lineups.json"
    $detailsOutput = Join-Path $dataDir "all-match-details.json"

    Write-Host "`n=== $($config.Name) ===" -ForegroundColor Cyan
    if (-not $SkipLineups) {
        if ($RefreshLineups) {
            & $lineupScript -LeagueRoot $leagueRoot -GlyphMapFile $glyphMap
        }
        else {
            & $lineupScript -LeagueRoot $leagueRoot -GlyphMapFile $glyphMap -Resume
        }
    }

    if (-not $SkipDetails) {
        $detailsArgs = @(
            $detailsScript,
            "--league-root", $leagueRoot,
            "--matches-file", $matchesFile,
            "--competition", $config.Name,
            "--glyph-map", $glyphMap
        )
        if (-not $RefreshDetails) {
            $detailsArgs += "--resume"
        }
        & $pythonCommand.Source @detailsArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Match-detail fetching failed for $($config.Name); see lineup-results\match-details-errors.json."
        }
    }

    if ($SkipWorkbook) {
        $updateArgs = @($mergeScript, "--league-root", $leagueRoot, "--workbook", $workbook, "--merge-only")
    }
    else {
        $updateArgs = @($mergeScript, "--league-root", $leagueRoot, "--workbook", $workbook)
    }
    $updateArgs += @(
        "--availability-report", $availabilityReport,
        "--competition", $config.Name
    )
    & $pythonCommand.Source @updateArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Merge or workbook update failed for $($config.Name)."
    }
}

Write-Host "`nPipeline completed for $League." -ForegroundColor Green
Write-Host "Team data availability report: $availabilityReport" -ForegroundColor Green

if (-not (Test-Path -LiteralPath $availabilityReport -PathType Leaf)) {
    throw "Availability report was not created: $availabilityReport"
}
$availabilityRows = @(Import-Csv -LiteralPath $availabilityReport)
if ($availabilityRows.Count -eq 0) {
    throw "Availability report contains no team rows: $availabilityReport"
}

Write-Host "`n=== Team data availability ===" -ForegroundColor Cyan
$availabilityRows |
    Select-Object `
        @{Name = "League"; Expression = { $_.league } },
        @{Name = "Team"; Expression = { $_.team } },
        @{Name = "Fetch"; Expression = { $_.availability_status } },
        @{Name = "Players"; Expression = { $_.players_in_file } },
        @{Name = "Refreshed"; Expression = { $_.players_refreshed } },
        @{Name = "Unresolved"; Expression = { $_.unresolved_name_count } },
        @{Name = "Unresolved IDs"; Expression = { $_.unresolved_player_ids } },
        @{Name = "Reconcile"; Expression = { $_.reconciliation_status } },
        @{Name = "Warnings"; Expression = { $_.reconciliation_warning_count } } |
    Format-Table -AutoSize -Wrap

if ($SkipWorkbook) {
    Write-Host "`nKinzenbach update prompt skipped because -SkipWorkbook was specified."
    return
}

$kinzenbachAnswer = ""
while ($kinzenbachAnswer -notin @("yes", "no")) {
    $kinzenbachAnswer = (Read-Host "Also update the Kinzenbach workbooks? (yes/no)").Trim().ToLowerInvariant()
    if ($kinzenbachAnswer -notin @("yes", "no")) {
        Write-Host "Please enter exactly yes or no." -ForegroundColor Yellow
    }
}

if ($kinzenbachAnswer -eq "no") {
    Write-Host "Kinzenbach workbook refresh skipped."
    return
}

foreach ($requiredPath in @(
    $kinzenbachFixturesScript,
    $kinzenbachReportsScript,
    $kinzenbachRoot,
    (Join-Path $kinzenbachRoot "team_ids.json"),
    (Join-Path $kinzenbachRoot "Teams"),
    $kinzenbachWorkbook,
    $kinzenbachGermanWorkbook,
    $glyphMap
)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required Kinzenbach pipeline input is missing: $requiredPath"
    }
}

Write-Host "`n=== Refreshing ${kinzenbachTeamName}: $kinzenbachCompetition ===" -ForegroundColor Cyan
$kinzenbachReportArgs = @(
    $reportScript,
    "--report-file", $kinzenbachAvailabilityReport,
    "--league", $kinzenbachCompetition, $kinzenbachRoot
)
& $pythonCommand.Source @kinzenbachReportArgs
if ($LASTEXITCODE -ne 0) {
    throw "Could not initialize Kinzenbach availability report: $kinzenbachAvailabilityReport"
}

$kinzenbachStatsArgs = @(
    $teamStatsScript,
    "--league-root", $kinzenbachRoot,
    "--season", $kinzenbachSeason,
    "--competition", $kinzenbachCompetition,
    "--report-file", $kinzenbachAvailabilityReport
)
& $pythonCommand.Source @kinzenbachStatsArgs
if ($LASTEXITCODE -ne 0) {
    throw "Kinzenbach team-stat refresh failed; workbooks were not updated."
}

$kinzenbachFixtureArgs = @(
    $kinzenbachFixturesScript,
    "--league-root", $kinzenbachRoot,
    "--team-id", $kinzenbachTeamId,
    "--season", $kinzenbachSeason,
    "--competition", "KLB Gießen Gr.1",
    "--glyph-map", $glyphMap
)
& $pythonCommand.Source @kinzenbachFixtureArgs
if ($LASTEXITCODE -ne 0) {
    throw "Kinzenbach fixture discovery failed; workbooks were not updated."
}

$kinzenbachDataDir = Join-Path $kinzenbachRoot "lineup-results"
$kinzenbachMatchIds = Join-Path $kinzenbachDataDir "matchids.txt"
$kinzenbachMatches = Join-Path $kinzenbachDataDir "matches.json"
$kinzenbachPlayers = Join-Path $kinzenbachDataDir "players.csv"
$kinzenbachLineups = Join-Path $kinzenbachDataDir "lineups.json"
$kinzenbachDetails = Join-Path $kinzenbachDataDir "all-match-details.json"
foreach ($fixtureFile in @($kinzenbachMatches, $kinzenbachMatchIds)) {
    if (-not (Test-Path -LiteralPath $fixtureFile -PathType Leaf)) {
        throw "Kinzenbach fixture discovery did not create its expected input: $fixtureFile"
    }
}
if ($SkipLineups) {
    foreach ($cachedLineupFile in @($kinzenbachPlayers, $kinzenbachLineups)) {
        if (-not (Test-Path -LiteralPath $cachedLineupFile -PathType Leaf)) {
            throw "Cannot skip Kinzenbach lineup fetching because a cached file is missing: $cachedLineupFile"
        }
    }
}
else {
    if ($RefreshLineups) {
        & $lineupScript -LeagueRoot $kinzenbachRoot -GlyphMapFile $glyphMap
    }
    else {
        & $lineupScript -LeagueRoot $kinzenbachRoot -GlyphMapFile $glyphMap -Resume
    }
}

if ($SkipDetails) {
    if (-not (Test-Path -LiteralPath $kinzenbachDetails -PathType Leaf)) {
        throw "Cannot skip Kinzenbach match-detail fetching because the cached file is missing: $kinzenbachDetails"
    }
}
else {
    $kinzenbachDetailsArgs = @(
        $detailsScript,
        "--league-root", $kinzenbachRoot,
        "--matches-file", $kinzenbachMatches,
        "--competition", $kinzenbachCompetition,
        "--glyph-map", $glyphMap
    )
    if (-not $RefreshDetails) {
        $kinzenbachDetailsArgs += "--resume"
    }
    & $pythonCommand.Source @kinzenbachDetailsArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Kinzenbach match-detail fetching failed; workbooks were not updated."
    }
}

foreach ($workbook in @($kinzenbachWorkbook, $kinzenbachGermanWorkbook)) {
    $validateKinzenbachArgs = @(
        $mergeScript,
        "--league-root", $kinzenbachRoot,
        "--workbook", $workbook,
        "--availability-report", $kinzenbachAvailabilityReport,
        "--competition", $kinzenbachCompetition,
        "--dry-run"
    )
    & $pythonCommand.Source @validateKinzenbachArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Kinzenbach validation failed for $workbook; neither workbook was updated."
    }
}

foreach ($workbook in @($kinzenbachWorkbook, $kinzenbachGermanWorkbook)) {
    $updateKinzenbachArgs = @(
        $mergeScript,
        "--league-root", $kinzenbachRoot,
        "--workbook", $workbook,
        "--availability-report", $kinzenbachAvailabilityReport,
        "--competition", $kinzenbachCompetition
    )
    & $pythonCommand.Source @updateKinzenbachArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Kinzenbach workbook update failed for $workbook."
    }
}

$kinzenbachScoutingArgs = @(
    $kinzenbachReportsScript,
    "--team-id", $kinzenbachTeamId,
    "--workbook", $kinzenbachWorkbook,
    "--workbook", $kinzenbachGermanWorkbook
)
& $pythonCommand.Source @kinzenbachScoutingArgs
if ($LASTEXITCODE -ne 0) {
    throw "Kinzenbach scouting sheets could not be refreshed."
}
Write-Host "Kinzenbach English and German workbooks refreshed." -ForegroundColor Green
Write-Host "Kinzenbach data availability report: $kinzenbachAvailabilityReport" -ForegroundColor Green
