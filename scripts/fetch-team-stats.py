import argparse
import csv
import html
from html.parser import HTMLParser
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from team_data_report import update_report_rows, utc_now


REQUEST_DELAY_SECONDS = 0.5
TRANSIENT_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_last_request_at = None


class SquadNotPublishedError(Exception):
    pass


def load_json(path):
    with path.open("r", encoding="utf-8-sig") as file:
        return json.load(file)


def write_json_atomic(path, value):
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def load_team_ids(league_root):
    path = league_root / "team_ids.json"
    if not path.is_file():
        raise FileNotFoundError(f"Team ID file not found: {path}")
    entries = load_json(path)
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{path} must contain a non-empty team list")

    teams = []
    seen_ids = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"Team entry {index} in {path} is not an object")
        name = str(entry.get("name") or entry.get("team_name") or "").strip()
        team_id = str(entry.get("teamId") or entry.get("team_id") or "").strip()
        if not name or not re.fullmatch(r"[A-Za-z0-9]+", team_id):
            raise ValueError(f"Team entry {index} in {path} needs a name and valid team ID")
        if team_id in seen_ids:
            raise ValueError(f"Duplicate team ID in {path}: {team_id}")
        seen_ids.add(team_id)
        teams.append({"name": name, "team_id": team_id})
    return teams


def safe_filename(name):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not value:
        raise ValueError(f"Cannot create a filename for team name {name!r}")
    return value


def resolve_team_files(teams_directory, teams):
    if not teams_directory.is_dir():
        raise FileNotFoundError(f"Teams folder not found: {teams_directory}")

    existing_by_id = {}
    existing_names = {}
    for path in sorted(teams_directory.glob("*.json")):
        content = load_json(path)
        data = content.get("data") if isinstance(content, dict) else None
        if not isinstance(data, dict) or data.get("kind") != "squad":
            continue
        team_id = str(data.get("team_id") or "").strip()
        if not team_id:
            raise ValueError(f"Squad JSON has no team_id: {path}")
        players = data.get("players", [])
        if not isinstance(players, list):
            raise ValueError(f"Squad JSON players value must be a list: {path}")
        if team_id in existing_by_id:
            raise ValueError(
                f"Duplicate squad JSON for team ID {team_id}: "
                f"{existing_by_id[team_id]} and {path}"
            )
        existing_by_id[team_id] = path
        existing_names[team_id] = {
            str(player.get("player_id")): str(player.get("name") or "")
            for player in players
            if isinstance(player, dict) and player.get("player_id") and player.get("name")
        }

    destinations = {}
    claimed_paths = set()
    for team in teams:
        team_id = team["team_id"]
        path = existing_by_id.get(team_id)
        if path is None:
            path = teams_directory / (safe_filename(team["name"]) + ".json")
            if path.exists() or path in claimed_paths:
                path = teams_directory / (
                    safe_filename(team["name"]) + " [" + team_id + "].json"
                )
            if path.exists() or path in claimed_paths:
                raise FileExistsError(f"Cannot safely choose a squad JSON path: {path}")
        if path in claimed_paths:
            raise ValueError(f"Multiple teams resolve to the same squad JSON path: {path}")
        destinations[team_id] = path
        claimed_paths.add(path)
    return destinations, existing_names


def load_cached_player_names(league_root):
    path = league_root / "lineup-results" / "players.csv"
    if not path.is_file():
        return {}
    names = {}
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        for player in csv.DictReader(file):
            player_id = (player.get("PlayerId") or "").strip()
            first_name = (player.get("FirstName") or "").strip()
            last_name = (player.get("LastName") or "").strip()
            if not player_id or not (first_name or last_name):
                continue
            if last_name and first_name:
                name = f"{last_name}, {first_name}"
            else:
                name = last_name or first_name
            names.setdefault(player_id, name)
    return names


class SquadPageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headers = []
        self.rows = []
        self.row = None
        self.cell = None
        self.cell_tag = None
        self.capturing_name = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "tr":
            self.row = {"player_id": None, "cells": [], "name_font": None, "encoded_name": []}
            return
        if self.row is None:
            return
        if tag in ("td", "th"):
            self.cell = []
            self.cell_tag = tag
        elif tag == "a":
            classes = (attributes.get("class") or "").split()
            href = attributes.get("href") or ""
            if "player-wrapper" in classes:
                match = re.search(r"/(?:userid|player-id)/([^/?#]+)", href)
                if match:
                    self.row["player_id"] = match.group(1)
        elif tag == "span" and attributes.get("data-obfuscation"):
            self.row["name_font"] = attributes["data-obfuscation"]
            self.capturing_name = True

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        if self.row is not None and self.capturing_name:
            self.row["encoded_name"].append(data)

    def handle_endtag(self, tag):
        if tag == "span" and self.capturing_name:
            self.capturing_name = False
        if tag in ("td", "th") and self.cell is not None and tag == self.cell_tag:
            text = html.unescape("".join(self.cell)).strip()
            if self.row is not None and tag == "td":
                self.row["cells"].append(text)
            elif tag == "th":
                self.headers.append(text)
            self.cell = None
            self.cell_tag = None
        if tag == "tr" and self.row is not None:
            if self.row["player_id"]:
                self.rows.append(self.row)
            self.row = None
            self.cell = None
            self.cell_tag = None
            self.capturing_name = False


def decode_player_name(encoded_name, font_id, glyph_maps):
    mapping = glyph_maps.get(font_id, {}) if font_id else {}
    if not isinstance(mapping, dict):
        mapping = {}
    decoded = []
    for character in encoded_name:
        codepoint = ord(character)
        if 0xE000 <= codepoint <= 0xF8FF:
            value = mapping.get(f"{codepoint:04X}")
            if value is None:
                return None
            decoded.append(str(value))
        else:
            decoded.append(character)
    value = "".join(decoded).strip()
    return value or None


def parse_stat(value, label):
    normalized = value.replace("\xa0", " ").strip()
    if normalized in ("", "-", "–", "—"):
        return 0
    if not re.fullmatch(r"\d+", normalized):
        raise ValueError(f"Invalid {label} value in team squad table: {value!r}")
    return int(normalized)


def parse_squad_page(page, team_id, glyph_maps, existing_names):
    if team_id not in page:
        raise ValueError(f"Squad response does not contain expected team ID {team_id}")
    if (
        re.search(r'class=["\'][^"\']*\bfilter-message\b', page, re.IGNORECASE)
        and re.search(r"Kaderliste", page, re.IGNORECASE)
        and re.search(r"nicht\s+zur\s+Ver", page, re.IGNORECASE)
    ):
        raise SquadNotPublishedError("team squad is not publicly published")

    parser = SquadPageParser()
    parser.feed(page)
    parser.close()

    normalized_headers = {header.casefold() for header in parser.headers}
    expected_headers = {"spieler", "einsätze", "einsatzminuten", "tore"}
    if not expected_headers.issubset(normalized_headers):
        raise ValueError("Squad response is missing expected player-stat columns")
    if not parser.rows:
        raise ValueError("Squad response contains no player rows; existing file was preserved")

    players = []
    seen_player_ids = set()
    warnings = []
    warned_fonts = set()
    for row in parser.rows:
        player_id = row["player_id"]
        if player_id in seen_player_ids:
            raise ValueError(f"Duplicate player ID in team squad response: {player_id}")
        seen_player_ids.add(player_id)
        cells = row["cells"]
        if len(cells) < 4:
            raise ValueError(f"Player {player_id} has an incomplete stats row")

        encoded_name = "".join(row["encoded_name"]).strip()
        name = decode_player_name(encoded_name, row["name_font"], glyph_maps)
        if name is None:
            name = existing_names.get(player_id)
            if not name:
                name = ""
            font_id = row["name_font"] or "unknown"
            if font_id not in warned_fonts:
                warnings.append(
                    f"Font {font_id} is not in glyph-map.json; saved or cached "
                    "names were reused where available and unresolved names were left blank."
                )
                warned_fonts.add(font_id)

        appearances = parse_stat(cells[1], "appearances")
        minutes = parse_stat(cells[2], "minutes")
        goals = parse_stat(cells[3], "goals")
        players.append(
            {
                "player_id": player_id,
                "name": name,
                "appearances": appearances,
                "minutes": minutes,
                "goals": goals,
                "cells": [str(appearances), str(minutes), str(goals)],
            }
        )
    return players, warnings


def fetch_squad_page(team_id, season):
    global _last_request_at
    url = squad_page_url(team_id, season)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
            ),
            "Referer": "https://www.fussball.de/",
        },
    )
    last_error = None
    for attempt in range(4):
        if _last_request_at is not None:
            elapsed = time.monotonic() - _last_request_at
            if elapsed < REQUEST_DELAY_SECONDS:
                time.sleep(REQUEST_DELAY_SECONDS - elapsed)
        if attempt:
            time.sleep(2**attempt)
        _last_request_at = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code not in TRANSIENT_HTTP_STATUS_CODES or attempt == 3:
                break
        except (urllib.error.URLError, TimeoutError) as error:
            last_error = error
            if attempt == 3:
                break
    raise RuntimeError(f"Request failed for team {team_id}: {last_error}") from last_error


def squad_page_url(team_id, season):
    return (
        "https://www.fussball.de/ajax.team.squad/-/team-id/"
        + team_id
        + "/saison_id/"
        + season
    )


def saved_team_state(path):
    if not path.is_file():
        return 0, ""
    content = load_json(path)
    data = content.get("data") if isinstance(content, dict) else {}
    players = data.get("players", []) if isinstance(data, dict) else []
    metadata = content.get("pipeline_metadata", {}) if isinstance(content, dict) else {}
    last_success = (
        metadata.get("last_successful_fetch_utc", "")
        if isinstance(metadata, dict)
        else ""
    )
    return len(players) if isinstance(players, list) else 0, last_success


def refresh_team_stats(
    league_root,
    season,
    dry_run=False,
    fetcher=fetch_squad_page,
    report_file=None,
    competition=None,
):
    if bool(report_file) != bool(competition):
        raise ValueError("A competition name and report file must be supplied together")
    if not re.fullmatch(r"\d{4}", season):
        raise ValueError(f"Invalid season ID: {season}")
    teams = load_team_ids(league_root)
    teams_directory = league_root / "Teams"
    destinations, existing_names_by_team = resolve_team_files(teams_directory, teams)
    new_files = sum(
        not (teams_directory / path.name).exists()
        for path in destinations.values()
    )

    if dry_run:
        print(
            f"Validated {len(teams)} team IDs and squad-file paths in {league_root}; "
            f"{len(teams) - new_files} files to update, {new_files} to create."
        )
        return 0

    glyph_map_path = league_root.parent / "glyph-map.json"
    if not glyph_map_path.is_file():
        raise FileNotFoundError(f"Glyph map file not found: {glyph_map_path}")
    glyph_maps = load_json(glyph_map_path)
    if not isinstance(glyph_maps, dict):
        raise ValueError(f"{glyph_map_path} must contain a JSON object")
    cached_names = load_cached_player_names(league_root)

    staged = []
    failures = []
    unpublished = []
    saved_counts = {}
    saved_last_success = {}
    outcomes = {}
    run_at = utc_now()
    for index, team in enumerate(teams, start=1):
        team_id = team["team_id"]
        saved_counts[team_id], saved_last_success[team_id] = saved_team_state(
            destinations[team_id]
        )
        try:
            page = fetcher(team_id, season)
            known_names = dict(existing_names_by_team.get(team_id, {}))
            for player_id, name in cached_names.items():
                known_names.setdefault(player_id, name)
            players, warnings = parse_squad_page(
                page,
                team_id,
                glyph_maps,
                known_names,
            )
            staged_content = {
                "code": 200,
                "msg": "OK",
                "pipeline_metadata": {
                    "source": "FUSSBALL.DE team squad page",
                    "source_url": squad_page_url(team_id, season),
                    "last_successful_fetch_utc": run_at,
                },
                "data": {
                    "team_id": team_id,
                    "season": season,
                    "kind": "squad",
                    "columns": ["Spieler", "Einsätze", "Einsatzminuten", "Tore"],
                    "count": len(players),
                    "players": players,
                },
            }
            staged.append((destinations[team_id], staged_content))
            unresolved_player_ids = [
                player["player_id"] for player in players if not player["name"]
            ]
            outcomes[team_id] = {
                "availability_status": "Updated",
                "players_in_file": len(players),
                "players_refreshed": len(players),
                "unresolved_name_count": len(unresolved_player_ids),
                "unresolved_player_ids": "; ".join(unresolved_player_ids),
                "last_successful_fetch_utc": run_at,
                "notes": "; ".join(warnings),
            }
            percent = round(index * 100 / len(teams))
            print(
                f"[{index}/{len(teams)}] {percent:3d}% "
                f"{team['name']}: fetched {len(players)} players"
            )
            for warning in warnings:
                print(f"  Warning: {warning}", file=sys.stderr)
        except SquadNotPublishedError as error:
            unpublished.append(team["name"])
            outcomes[team_id] = {
                "availability_status": "Unpublished",
                "players_in_file": saved_counts[team_id],
                "players_refreshed": "",
                "unresolved_name_count": "",
                "unresolved_player_ids": "",
                "last_successful_fetch_utc": saved_last_success[team_id],
                "notes": (
                    "No published squad page; prior JSON retained."
                    if saved_counts[team_id]
                    else "No published squad page or prior player data."
                ),
            }
            print(
                f"[{index}/{len(teams)}] {team['name']}: skipped; {error}. "
                "Any existing squad JSON was left unchanged.",
                file=sys.stderr,
            )
        except (RuntimeError, ValueError) as error:
            failures.append((team["name"], str(error)))
            outcomes[team_id] = {
                "availability_status": "Failed",
                "players_in_file": saved_counts[team_id],
                "players_refreshed": "",
                "unresolved_name_count": "",
                "unresolved_player_ids": "",
                "last_successful_fetch_utc": saved_last_success[team_id],
                "notes": str(error),
            }
            print(
                f"[{index}/{len(teams)}] {team['name']}: ERROR: {error}",
                file=sys.stderr,
            )

    if failures:
        for team in teams:
            team_id = team["team_id"]
            if outcomes[team_id]["availability_status"] == "Updated":
                outcomes[team_id].update(
                    {
                        "availability_status": "Not committed",
                        "players_in_file": saved_counts[team_id],
                        "players_refreshed": "",
                        "unresolved_name_count": "",
                        "unresolved_player_ids": "",
                        "last_successful_fetch_utc": saved_last_success[team_id],
                        "notes": "League refresh was not committed because another team failed.",
                    }
                )
        if report_file:
            if not competition:
                raise ValueError("A competition name is required when writing a report")
            update_report_rows(report_file, competition, outcomes)
        print(
            f"No squad JSON files were changed; {len(failures)} of "
            f"{len(teams)} team pages failed.",
            file=sys.stderr,
        )
        return 1

    for path, content in staged:
        write_json_atomic(path, content)
    if report_file:
        if not competition:
            raise ValueError("A competition name is required when writing a report")
        update_report_rows(report_file, competition, outcomes)
    print(
        f"Refreshed squad statistics for {len(staged)} teams in {teams_directory}; "
        f"{len(unpublished)} unpublished team pages were skipped."
    )
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Refresh one league's player statistics from FUSSBALL.DE team pages."
    )
    parser.add_argument("--league-root", type=Path, required=True)
    parser.add_argument("--season", required=True)
    parser.add_argument("--competition")
    parser.add_argument("--report-file", type=Path)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate team IDs and output paths without making requests or changing files.",
    )
    args = parser.parse_args()
    try:
        if args.report_file and not args.competition:
            raise ValueError("--competition is required when --report-file is supplied")
        return refresh_team_stats(
            args.league_root,
            args.season,
            dry_run=args.dry_run,
            report_file=args.report_file,
            competition=args.competition,
        )
    except (OSError, ValueError) as error:
        print(f"Team-stat refresh failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
