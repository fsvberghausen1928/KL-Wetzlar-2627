
param(
    [Parameter(Mandatory = $true)]
    [string]$LeagueRoot,
    [string]$InputFile,
    [string]$OutputFolder,
    [string]$GlyphMapFile,
    [switch]$Resume
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $LeagueRoot -PathType Container)) {
    throw "League folder does not exist: $LeagueRoot"
}
$LeagueRoot = (Resolve-Path -LiteralPath $LeagueRoot).Path
if (-not $InputFile) {
    $InputFile = Join-Path $LeagueRoot "lineup-results\matchids.txt"
}
elseif (-not [System.IO.Path]::IsPathRooted($InputFile)) {
    $InputFile = Join-Path $LeagueRoot $InputFile
}
if (-not $OutputFolder) {
    $OutputFolder = Join-Path $LeagueRoot "lineup-results"
}
elseif (-not [System.IO.Path]::IsPathRooted($OutputFolder)) {
    $OutputFolder = Join-Path $LeagueRoot $OutputFolder
}
if (-not $GlyphMapFile) {
    $workspaceRoot = Split-Path -Parent $PSScriptRoot
    $GlyphMapFile = Join-Path $workspaceRoot "glyph-map.json"
}
if (-not (Test-Path -LiteralPath $InputFile -PathType Leaf)) {
    throw "Match ID file does not exist: $InputFile"
}
if (-not (Test-Path -LiteralPath $GlyphMapFile -PathType Leaf)) {
    throw "Glyph map file does not exist: $GlyphMapFile"
}

# Create output folders
New-Item -ItemType Directory -Force -Path $OutputFolder | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $OutputFolder "fonts") | Out-Null

$Headers = @{
    "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
    "Referer" = "https://www.fussball.de/"
}

function Get-Attribute {
    param([string]$Html, [string]$Name)

    $pattern = '(?i)\b' + [regex]::Escape($Name) + '="([^"]*)"'
    $m = [regex]::Match($Html, $pattern)

    if ($m.Success) {
        return [System.Net.WebUtility]::HtmlDecode($m.Groups[1].Value)
    }

    return ""
}

function Get-InnerText {
    param([string]$Html)

    $value = [regex]::Replace($Html, '<[^>]+>', '')
    return [System.Net.WebUtility]::HtmlDecode($value).Trim()
}

function Get-NamePart {
    param([string]$Html, [string]$Class)

    $pattern = '(?is)<span\b(?=[^>]*class="[^"]*\b' +
        [regex]::Escape($Class) +
        '\b[^"]*")[^>]*>(.*?)</span>'

    $m = [regex]::Match($Html, $pattern)

    if ($m.Success) {
        return [System.Net.WebUtility]::HtmlDecode($m.Groups[1].Value)
    }

    return ""
}

function Get-Players {
    param(
        [string]$Section,
        [string]$MatchId
    )

    $players = @()

    # Find player links in the selected section
    $anchors = [regex]::Matches(
        $Section,
        '(?is)<a\b(?<attrs>[^>]*)>(?<inner>.*?)</a>'
    )

    foreach ($anchor in $anchors) {
        $attrs = $anchor.Groups["attrs"].Value
        $inner = $anchor.Groups["inner"].Value

        if ($attrs -notmatch 'player-wrapper') {
            continue
        }

        $href = Get-Attribute $attrs "href"

        $playerId = ""
        if ($href -match '/(?:userid|player-id)/([^/?]+)') {
            $playerId = $Matches[1]
        }

        $firstName = Get-NamePart $inner "firstname"
        $lastName = Get-NamePart $inner "lastname"

        $number = ""
        $numberMatch = [regex]::Match(
            $inner,
            '(?is)<span\b[^>]*class="player-number"[^>]*>(.*?)</span>'
        )

        if ($numberMatch.Success) {
            $number = Get-InnerText $numberMatch.Groups[1].Value
        }

        $marker = ""
        $markerMatch = [regex]::Match(
            $inner,
            '(?is)<div\b[^>]*class="captain"[^>]*>.*?<span\b[^>]*class="c"[^>]*>(.*?)</span>'
        )

        if ($markerMatch.Success) {
            $marker = Get-InnerText $markerMatch.Groups[1].Value
        }

        $side = "Unknown"
        if ($attrs -match '\bhome\b') { $side = "Home" }
        if ($attrs -match '\baway\b') { $side = "Away" }

        $obfuscation = ""
        $obfMatch = [regex]::Match(
            $inner,
            'data-obfuscation="([^"]+)"'
        )
        if ($obfMatch.Success) {
            $obfuscation = $obfMatch.Groups[1].Value
        }

        # Keep the encoded text as well as a placeholder for decoded text.
        $players += [PSCustomObject]@{
            MatchId          = $MatchId
            Side             = $side
            PlayerId         = $playerId
            ShirtNumber      = $number
            FirstNameEncoded = $firstName
            LastNameEncoded  = $lastName
            FirstName        = ""
            LastName         = ""
            Marker           = $marker
            ObfuscationId    = $obfuscation
            ProfileUrl       = $href
        }
    }

    return $players
}

function Get-TeamName {
    param([string]$Html, [string]$Side)

    $pattern = '(?is)<div\b[^>]*class="' + $Side +
        '"[^>]*>.*?<div\b[^>]*class="club-name"[^>]*>.*?<a\b[^>]*>(.*?)</a>'

    $m = [regex]::Match($Html, $pattern)

    if ($m.Success) {
        return Get-InnerText $m.Groups[1].Value
    }

    return ""
}

# Optional glyph mapping: each font ID maps hexadecimal Unicode code points to
# readable characters. Legacy flat code-point maps are also supported.
$mappingFile = $GlyphMapFile
$glyphMap = @{}
$globalGlyphMap = @{}

 $loadedMap = Get-Content -LiteralPath $mappingFile -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($fontProperty in $loadedMap.PSObject.Properties) {
    if ($fontProperty.Value -is [string]) {
        $globalGlyphMap[$fontProperty.Name.ToUpper()] = [string]$fontProperty.Value
        continue
    }

    $fontGlyphMap = @{}
    foreach ($glyphProperty in $fontProperty.Value.PSObject.Properties) {
        $fontGlyphMap[$glyphProperty.Name.ToUpper()] = [string]$glyphProperty.Value
    }
    $glyphMap[$fontProperty.Name] = $fontGlyphMap
}

function Convert-ObfuscatedName {
    param(
        [string]$Encoded,
        [string]$ObfuscationId
    )

    if ([string]::IsNullOrEmpty($Encoded)) {
        return ""
    }

    $fontGlyphMap = $glyphMap[$ObfuscationId]
    $result = [System.Text.StringBuilder]::new()

    foreach ($character in $Encoded.ToCharArray()) {
        $code = ([int]$character).ToString("X4")

        if ($fontGlyphMap -and $fontGlyphMap.ContainsKey($code)) {
            [void]$result.Append($fontGlyphMap[$code])
        }
        elseif ($globalGlyphMap.ContainsKey($code)) {
            [void]$result.Append($globalGlyphMap[$code])
        }
        elseif ([int]$character -eq 32) {
            [void]$result.Append(" ")
        }
        elseif ([int]$character -lt 0xE000 -or [int]$character -gt 0xF8FF) {
            [void]$result.Append($character)
        }
        else {
            [void]$result.Append("[" + $code + "]")
        }
    }

    return $result.ToString()
}

$allPlayers = @()
$matchResults = @()
$matchResultsById = @{}
$matchErrors = @()

$matchIds = Get-Content -LiteralPath $InputFile |
    ForEach-Object { $_.Trim() } |
    Where-Object { $_ -and $_ -notmatch '^\s*#' }
if ($matchIds.Count -ne (@($matchIds) | Select-Object -Unique).Count) {
    throw "Match ID file contains duplicate IDs: $InputFile"
}

if ($Resume -and (Test-Path -LiteralPath (Join-Path $OutputFolder "lineups.json") -PathType Leaf)) {
    $existingResults = Get-Content -LiteralPath (Join-Path $OutputFolder "lineups.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($existing in @($existingResults)) {
        $existingId = [string]$existing.MatchId
        if ($existingId) {
            $matchResultsById[$existingId] = $existing
        }
    }
}

$matchIndex = 0
$progressActivity = "Fetching lineups for $(Split-Path -Leaf $LeagueRoot)"
foreach ($matchId in $matchIds) {
    $matchIndex++
    $progressPercent = [int][Math]::Floor((($matchIndex - 1) / $matchIds.Count) * 100)
    Write-Progress -Id 1 -Activity $progressActivity `
        -Status "Match $matchIndex of $($matchIds.Count): $matchId" `
        -PercentComplete $progressPercent

    if ($Resume -and $matchResultsById.ContainsKey($matchId)) {
        $existing = $matchResultsById[$matchId]
        if (@($existing.Starters).Count -gt 0 -or @($existing.Substitutes).Count -gt 0) {
            Write-Host "Match $matchId already has lineup data; skipping."
            continue
        }
    }

    Write-Host "Downloading match $matchId ..." -ForegroundColor Cyan

    $url = "https://www.fussball.de/ajax.match.lineup/-/mode/PAGE/spiel/$matchId/ticker-id/selectedTickerId"

    try {
        $response = Invoke-WebRequest -Uri $url -Headers $Headers -UseBasicParsing
        $html = $response.Content

        if ([string]::IsNullOrWhiteSpace($html)) {
            Write-Warning "Empty response for $matchId"
            $matchErrors += [PSCustomObject]@{ MatchId = $matchId; Error = "Empty lineup response" }
            continue
        }

        $homeTeam = Get-TeamName $html "home"
        $awayTeam = Get-TeamName $html "away"

        # Extract the starters section
        $startingMatch = [regex]::Match(
            $html,
            '(?is)<div\b[^>]*class="starting container"[^>]*>(.*?)<div\b[^>]*class="extra-wrapper"'
        )

        $startingHtml = ""
        if ($startingMatch.Success) {
            $startingHtml = $startingMatch.Groups[1].Value
        }

        # Extract the substitutes section
        $subMatch = [regex]::Match(
            $html,
            '(?is)<div\b[^>]*class="substitutes club-wrapper"[^>]*>(.*?)<div\b[^>]*class="trainer club-wrapper"'
        )

        $subHtml = ""
        if ($subMatch.Success) {
            $subHtml = $subMatch.Groups[1].Value
        }

        $starters = @(Get-Players $startingHtml $matchId)
        $substitutes = @(Get-Players $subHtml $matchId)

        foreach ($player in $starters) {
            $player | Add-Member -NotePropertyName "Role" -NotePropertyValue "Starter"
            $player.FirstName = Convert-ObfuscatedName $player.FirstNameEncoded $player.ObfuscationId
            $player.LastName = Convert-ObfuscatedName $player.LastNameEncoded $player.ObfuscationId
            if ($player.FirstName -notmatch '\[[0-9A-F]{4}\]' -and $player.LastName -notmatch '\[[0-9A-F]{4}\]') {
                $player.PSObject.Properties.Remove("FirstNameEncoded")
                $player.PSObject.Properties.Remove("LastNameEncoded")
            }
        }

        foreach ($player in $substitutes) {
            $player | Add-Member -NotePropertyName "Role" -NotePropertyValue "Substitute"
            $player.FirstName = Convert-ObfuscatedName $player.FirstNameEncoded $player.ObfuscationId
            $player.LastName = Convert-ObfuscatedName $player.LastNameEncoded $player.ObfuscationId
            if ($player.FirstName -notmatch '\[[0-9A-F]{4}\]' -and $player.LastName -notmatch '\[[0-9A-F]{4}\]') {
                $player.PSObject.Properties.Remove("FirstNameEncoded")
                $player.PSObject.Properties.Remove("LastNameEncoded")
            }
        }

        # Extract coaches separately (they are not player links).
        $coaches = @()
        $trainerMatch = [regex]::Match(
            $html,
            '(?is)<div\b[^>]*class="trainer club-wrapper"[^>]*>(.*?)</div>\s*</div>\s*</div>\s*</div>'
        )

        if ($trainerMatch.Success) {
            $trainerHtml = $trainerMatch.Groups[1].Value
            $coachBlocks = [regex]::Matches(
                $trainerHtml,
                '(?is)<div\b[^>]*class="player-wrapper (home|away)"[^>]*>(.*?)</div>\s*</div>'
            )

            foreach ($coach in $coachBlocks) {
                $coachInner = $coach.Groups[2].Value
                $coachFirst = Get-NamePart $coachInner "firstname"
                $coachLast = Get-NamePart $coachInner "lastname"
                $coachObfuscationMatch = [regex]::Match(
                    $coachInner,
                    'data-obfuscation="([^"]+)"'
                )
                $coachObfuscationId = ""
                if ($coachObfuscationMatch.Success) {
                    $coachObfuscationId = $coachObfuscationMatch.Groups[1].Value
                }

                $coachResult = [PSCustomObject]@{
                    MatchId = $matchId
                    Side = if ($coach.Groups[1].Value -eq "home") { "Home" } else { "Away" }
                    FirstNameEncoded = $coachFirst
                    LastNameEncoded = $coachLast
                    FirstName = Convert-ObfuscatedName $coachFirst $coachObfuscationId
                    LastName = Convert-ObfuscatedName $coachLast $coachObfuscationId
                }

                if ($coachResult.FirstName -notmatch '\[[0-9A-F]{4}\]' -and $coachResult.LastName -notmatch '\[[0-9A-F]{4}\]') {
                    $coachResult.PSObject.Properties.Remove("FirstNameEncoded")
                    $coachResult.PSObject.Properties.Remove("LastNameEncoded")
                }
                $coaches += $coachResult
            }
        }

        # Download each font used by the lineup, once.
        $fontIds = [regex]::Matches(
            $html,
            'data-obfuscation="([^"]+)"'
        ) | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique

        foreach ($fontId in $fontIds) {
            $fontPath = Join-Path (Join-Path $OutputFolder "fonts") "$fontId.ttf"

            if (-not (Test-Path $fontPath)) {
                $fontUrl = "https://www.fussball.de/export.fontface/-/format/ttf/id/$fontId/type/font"

                try {
                    Invoke-WebRequest -Uri $fontUrl -Headers $Headers -UseBasicParsing -OutFile $fontPath
                    Write-Host "Downloaded font $fontId"
                }
                catch {
                    Write-Warning "Could not download font $fontId"
                }
            }
        }

        $matchResultsById[$matchId] = [PSCustomObject]@{
            MatchId = $matchId
            HomeTeam = $homeTeam
            AwayTeam = $awayTeam
            Starters = $starters
            Substitutes = $substitutes
            Coaches = $coaches
        }

        Write-Host "$homeTeam vs $awayTeam : $($starters.Count) starters, $($substitutes.Count) substitutes"
    }
    catch {
        Write-Warning "Failed to process $matchId : $_"
        $matchErrors += [PSCustomObject]@{ MatchId = $matchId; Error = "$_" }
    }
}

Write-Progress -Id 1 -Activity $progressActivity `
    -Status "Saving lineup results" -PercentComplete 100

$matchResults = @()
foreach ($matchId in $matchIds) {
    if (-not $matchResultsById.ContainsKey($matchId)) {
        continue
    }
    $result = $matchResultsById[$matchId]
    $matchResults += $result
    $allPlayers += @($result.Starters)
    $allPlayers += @($result.Substitutes)
}

# Export results
$lineupsTemp = Join-Path $OutputFolder "lineups.json.tmp"
ConvertTo-Json -InputObject @($matchResults) -Depth 8 |
    Set-Content -LiteralPath $lineupsTemp -Encoding UTF8
Move-Item -LiteralPath $lineupsTemp -Destination (Join-Path $OutputFolder "lineups.json") -Force

$playersTemp = Join-Path $OutputFolder "players.csv.tmp"
$allPlayers |
    Export-Csv -LiteralPath $playersTemp -NoTypeInformation -Encoding UTF8
Move-Item -LiteralPath $playersTemp -Destination (Join-Path $OutputFolder "players.csv") -Force

$errorsTemp = Join-Path $OutputFolder "lineup-errors.json.tmp"
ConvertTo-Json -InputObject @($matchErrors) -Depth 4 |
    Set-Content -LiteralPath $errorsTemp -Encoding UTF8
Move-Item -LiteralPath $errorsTemp -Destination (Join-Path $OutputFolder "lineup-errors.json") -Force

Write-Progress -Id 1 -Activity $progressActivity -Completed
Write-Host ""
Write-Host "JSON: $(Join-Path $OutputFolder 'lineups.json')"
Write-Host "CSV:  $(Join-Path $OutputFolder 'players.csv')"
if ($matchErrors.Count -gt 0) {
    throw "$($matchErrors.Count) match lineups failed. See $(Join-Path $OutputFolder 'lineup-errors.json')."
}
Write-Host "Finished!" -ForegroundColor Green
