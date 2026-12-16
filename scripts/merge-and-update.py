import argparse
import json
import os
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook

from team_data_report import read_report, update_report_rows


HEADERS = [
    "Player ID",
    "Name",
    "Appearances",
    "Starter",
    "substitute",
    "Minutes",
    "Goals",
    "Torwart",
    "Unused Torwart",
    "Cleansheet",
    "Captain",
]
GERMAN_HEADERS = {
    "Player ID": "Spieler-ID",
    "Name": "Name",
    "Appearances": "Einsätze",
    "Starter": "Startelfeinsätze",
    "substitute": "Ersatzbank-Nennungen",
    "Minutes": "Minuten",
    "Goals": "Tore",
    "Torwart": "Torwart-Einsätze",
    "Unused Torwart": "Ungenutzte Torwart-Nennungen",
    "Cleansheet": "Zu-Null-Spiele",
    "Captain": "Kapitän",
}
HEADER_ALIASES = {
    value.casefold(): key for key, value in GERMAN_HEADERS.items()
}
METRIC_KEYS = {
    "Starter": "starter",
    "substitute": "substitute",
    "Torwart": "torwart",
    "Unused Torwart": "unused_torwart",
    "Cleansheet": "cleansheet",
    "Captain": "captain",
}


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


def match_data(item):
    return item.get("data", {}) if isinstance(item, dict) else {}


def player_id(player):
    value = player.get("PlayerId") or player.get("player_id") or ""
    return str(value).strip()


def normalized_name(value):
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def repair_mojibake(value):
    for encoding in ("cp1252", "latin-1"):
        try:
            repaired = value.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if repaired != value:
            return repaired
    return value


def score_value(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def canonical_header(value):
    label = str(value or "").strip()
    if label in HEADERS:
        return label
    return HEADER_ALIASES.get(label.casefold())


def is_played(data):
    return str(data.get("status") or "").strip().casefold() in {"finished", "completed"}


def team_id_for_side(data, side):
    team = data.get("home" if side == "Home" else "away")
    return str(team.get("team_id") or "") if isinstance(team, dict) else ""


def merge_lineups(details_path, lineups_path, merged_path):
    details = load_json(details_path)
    lineups = load_json(lineups_path)
    if not isinstance(details, list) or not isinstance(lineups, list):
        raise ValueError("Match details and lineup files must each contain a JSON array")

    lineups_by_id = {}
    for lineup in lineups:
        match_id = str(lineup.get("MatchId") or "")
        if not match_id:
            continue
        if match_id in lineups_by_id:
            raise ValueError(f"Duplicate lineup match ID: {match_id}")
        lineups_by_id[match_id] = lineup

    merged = []
    seen = set()
    for item in details:
        data = match_data(item)
        match_id = str(data.get("id") or "")
        if not match_id:
            raise ValueError("A match-detail record has no data.id")
        if match_id in seen:
            raise ValueError(f"Duplicate match-detail ID: {match_id}")
        seen.add(match_id)
        lineup = lineups_by_id.get(match_id, {})
        data["lineups"] = {
            "starters": lineup.get("Starters", []),
            "substitutes": lineup.get("Substitutes", []),
            "coaches": lineup.get("Coaches", []),
        }
        merged.append(item)

    write_json_atomic(merged_path, merged)
    return merged


def collect_team_stats(league_root):
    stats_by_team = {}
    for path in league_root.rglob("*.json"):
        if "lineup-results" in path.parts:
            continue
        content = load_json(path)
        data = content.get("data") if isinstance(content, dict) else None
        if not isinstance(data, dict) or data.get("kind") != "squad":
            continue
        team_id = str(data.get("team_id") or "").strip()
        if not team_id:
            raise ValueError(f"Squad JSON has no team_id: {path}")
        players = data.get("players")
        if not isinstance(players, list):
            raise ValueError(f"Squad JSON players value must be a list: {path}")
        if "count" in data and data["count"] != len(players):
            raise ValueError(f"Squad JSON count does not match players list: {path}")
        seen_player_ids = set()
        for player in players:
            if not isinstance(player, dict):
                raise ValueError(f"Squad JSON contains an invalid player record: {path}")
            pid = str(player.get("player_id") or "").strip()
            if not pid:
                raise ValueError(f"Squad JSON player has no player_id: {path}")
            if pid in seen_player_ids:
                raise ValueError(f"Duplicate player ID {pid} in squad JSON: {path}")
            seen_player_ids.add(pid)
            for field in ("appearances", "minutes", "goals"):
                value = player.get(field)
                if value is None:
                    continue
                valid_integer = (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0
                ) or (isinstance(value, str) and value.strip().isdigit())
                if not valid_integer:
                    raise ValueError(
                        f"Invalid {field} value for player {pid} in {path}: {value!r}"
                    )
        if team_id in stats_by_team:
            raise ValueError(f"Duplicate team-stat JSON for team ID {team_id}")
        stats_by_team[team_id] = data
    return stats_by_team


def build_player_metrics(merged):
    metrics = defaultdict(lambda: {key: 0 for key in METRIC_KEYS.values()})
    new_player_goals = defaultdict(int)

    for item in merged:
        data = match_data(item)
        if not is_played(data):
            continue

        home_id = team_id_for_side(data, "Home")
        away_id = team_id_for_side(data, "Away")
        if not home_id or not away_id:
            continue

        home_score = score_value(data.get("home_score"))
        away_score = score_value(data.get("away_score"))
        if home_score is None or away_score is None:
            events = data.get("events") or []
            if all(event.get("type") != "unknown" for event in events):
                event_scores = {"home": 0, "away": 0}
                for event in events:
                    side = str(event.get("side") or "").casefold()
                    if event.get("type") == "goal" and side in event_scores:
                        event_scores[side] += 1
                if home_score is None:
                    home_score = event_scores["home"]
                if away_score is None:
                    away_score = event_scores["away"]
        lineups = data.get("lineups") or {}
        starters = lineups.get("starters") or []
        substitutes = lineups.get("substitutes") or []

        names_by_team = defaultdict(lambda: defaultdict(set))
        for player in starters + substitutes:
            side = player.get("Side")
            team_id = home_id if side == "Home" else away_id if side == "Away" else ""
            pid = player_id(player)
            if team_id and pid:
                first = str(player.get("FirstName") or "").strip()
                last = str(player.get("LastName") or "").strip()
                full_name = " ".join(part for part in (first, last) if part)
                if full_name:
                    names_by_team[team_id][normalized_name(full_name)].add(pid)
                    names_by_team[team_id][normalized_name(f"{last}, {first}")].add(pid)

        for player in starters:
            side = player.get("Side")
            team_id = home_id if side == "Home" else away_id if side == "Away" else ""
            pid = player_id(player)
            if not team_id or not pid:
                continue
            row = metrics[(team_id, pid)]
            row["starter"] += 1
            marker = str(player.get("Marker") or "").upper()
            if "T" in marker:
                row["torwart"] += 1
            if "C" in marker:
                row["captain"] += 1
            conceded = away_score if side == "Home" else home_score
            if conceded == 0:
                row["cleansheet"] += 1

        for player in substitutes:
            side = player.get("Side")
            team_id = home_id if side == "Home" else away_id if side == "Away" else ""
            pid = player_id(player)
            if not team_id or not pid:
                continue
            row = metrics[(team_id, pid)]
            row["substitute"] += 1
            if "T" in str(player.get("Marker") or "").upper():
                row["unused_torwart"] += 1

        for side, goals in (("Home", data.get("home_goals") or []), ("Away", data.get("away_goals") or [])):
            team_id = home_id if side == "Home" else away_id
            for goal in goals:
                name = normalized_name(goal.get("player") if isinstance(goal, dict) else "")
                matches = names_by_team[team_id].get(name, set())
                if len(matches) == 1:
                    new_player_goals[(team_id, next(iter(matches)))] += 1

    return metrics, new_player_goals


def collect_lineup_player_names(merged):
    names = defaultdict(dict)
    for item in merged:
        data = match_data(item)
        home_id = team_id_for_side(data, "Home")
        away_id = team_id_for_side(data, "Away")
        lineups = data.get("lineups") or {}
        for player in (lineups.get("starters") or []) + (
            lineups.get("substitutes") or []
        ):
            side = player.get("Side")
            team_id = home_id if side == "Home" else away_id if side == "Away" else ""
            pid = player_id(player)
            if not team_id or not pid:
                continue
            first = str(player.get("FirstName") or "").strip()
            last = str(player.get("LastName") or "").strip()
            if not first and not last:
                continue
            name = repair_mojibake(
                f"{last}, {first}" if first and last else last or first
            )
            if "\ufffd" in name:
                continue
            names[(team_id, pid)].setdefault(normalized_name(name), name)
    return {
        key: next(iter(candidates.values()))
        for key, candidates in names.items()
        if len(candidates) == 1
    }


def reconcile_team_stats(stats_by_team, merged, availability_by_team):
    metrics, match_goal_counts = build_player_metrics(merged)
    lineup_players = defaultdict(set)
    played_matches = defaultdict(int)

    for (team_id, pid), _values in metrics.items():
        lineup_players[team_id].add(pid)

    for item in merged:
        data = match_data(item)
        if not is_played(data):
            continue
        for side in ("Home", "Away"):
            team_id = team_id_for_side(data, side)
            if team_id:
                played_matches[team_id] += 1

    team_ids = (
        set(availability_by_team)
        if availability_by_team
        else set(stats_by_team) | set(lineup_players)
    )
    reconciliation = {}
    for team_id in team_ids:
        availability = availability_by_team.get(team_id, "Updated")
        if availability != "Updated":
            reconciliation[team_id] = {
                "reconciliation_status": "Not checked",
                "reconciliation_warning_count": 0,
                "reconciliation_warnings": "",
            }
            continue

        team_stats = stats_by_team.get(team_id)
        if not team_stats:
            reconciliation[team_id] = {
                "reconciliation_status": "Not checked",
                "reconciliation_warning_count": 0,
                "reconciliation_warnings": "No refreshed squad stats available.",
            }
            continue

        players = team_stats.get("players", [])
        player_ids = {str(player.get("player_id") or "").strip() for player in players}
        warnings = []
        for player in players:
            pid = str(player.get("player_id") or "").strip()
            appearances = score_value(player.get("appearances"))
            goals = score_value(player.get("goals"))
            starter_count = metrics.get((team_id, pid), {}).get("starter", 0)
            if appearances is not None and starter_count > appearances:
                warnings.append(
                    f"{pid}: {starter_count} starts exceed {appearances} appearances."
                )
            match_count = played_matches.get(team_id, 0)
            if appearances is not None and match_count and appearances > match_count:
                warnings.append(
                    f"{pid}: {appearances} appearances exceed {match_count} "
                    "locally processed finished matches."
                )
            event_goals = match_goal_counts.get((team_id, pid))
            if event_goals and goals is not None and goals != event_goals:
                warnings.append(
                    f"{pid}: team page lists {goals} goals but {event_goals} "
                    "were matched from events."
                )

        missing_ids = sorted(lineup_players.get(team_id, set()) - player_ids)
        if missing_ids:
            warnings.append(
                f"{len(missing_ids)} matchday player ID(s) are absent from the "
                "published squad data."
            )
        reconciliation[team_id] = {
            "reconciliation_status": "Warning" if warnings else "OK",
            "reconciliation_warning_count": len(warnings),
            "reconciliation_warnings": " | ".join(warnings),
        }
    return reconciliation


def update_availability_reconciliation(report_path, competition, reconciliation):
    updates = {
        team_id: result
        for team_id, result in reconciliation.items()
    }
    if updates:
        update_report_rows(report_path, competition, updates)


def availability_statuses(report_path, competition):
    return {
        row["team_id"]: row["availability_status"]
        for row in read_report(report_path)
        if row.get("league") == competition and row.get("team_id")
    }


def run_reconciliation(stats_by_team, merged, report_path, competition):
    statuses = (
        availability_statuses(report_path, competition)
        if report_path
        else {}
    )
    reconciliation = reconcile_team_stats(stats_by_team, merged, statuses)
    if report_path:
        if not competition:
            raise ValueError(
                "A competition name is required when writing an availability report"
            )
        update_availability_reconciliation(
            report_path, competition, reconciliation
        )
    warning_teams = [
        team_id
        for team_id, result in reconciliation.items()
        if result["reconciliation_status"] == "Warning"
    ]
    print(
        f"Reconciliation: {len(warning_teams)} team(s) have data warnings."
    )
    for team_id in warning_teams:
        print(
            f"  {team_id}: "
            f"{reconciliation[team_id]['reconciliation_warnings']}"
        )
    return reconciliation


def read_existing_players(worksheet, header_row):
    headers = {
        canonical_header(worksheet.cell(header_row, column).value): column
        for column in range(1, worksheet.max_column + 1)
        if worksheet.cell(header_row, column).value is not None
        and canonical_header(worksheet.cell(header_row, column).value)
    }
    players = {}
    order = []
    for row in range(header_row + 1, worksheet.max_row + 1):
        pid = worksheet.cell(row, headers.get("Player ID", 1)).value
        if pid is None or not str(pid).strip():
            continue
        pid = str(pid).strip()
        if pid in players:
            continue
        players[pid] = {
            name: worksheet.cell(row, column).value
            for name, column in headers.items()
        }
        order.append(pid)
    return players, order


def update_workbook(
    workbook_path,
    stats_by_team,
    merged,
    dry_run,
    report_path=None,
    competition=None,
):
    if bool(report_path) != bool(competition):
        raise ValueError(
            "A competition name and availability report must be supplied together"
        )
    metrics, goal_counts = build_player_metrics(merged)
    lineup_names = collect_lineup_player_names(merged)
    workbook = load_workbook(workbook_path)
    updated_sheets = 0
    total_players = 0
    unresolved_names_by_team = {}

    for worksheet in workbook.worksheets:
        team_id = str(worksheet.cell(1, 2).value or "").strip()
        if not team_id:
            continue
        header_row = 5
        existing, order = read_existing_players(worksheet, header_row)
        roster = existing

        team_stats = stats_by_team.get(team_id, {})
        for player in team_stats.get("players", []):
            pid = str(player.get("player_id") or "").strip()
            if not pid:
                continue
            if pid not in roster:
                roster[pid] = {}
                order.append(pid)
            if player.get("name"):
                roster[pid]["Name"] = player["name"]
            elif not str(roster[pid].get("Name") or "").strip():
                lineup_name = lineup_names.get((team_id, pid))
                if lineup_name:
                    roster[pid]["Name"] = lineup_name
            for field in ("appearances", "minutes", "goals"):
                if player.get(field) is not None:
                    column = field.title()
                    roster[pid][column] = player[field]

        for (player_team_id, pid), values in metrics.items():
            if player_team_id != team_id:
                continue
            if pid not in roster:
                roster[pid] = {
                    "Player ID": pid,
                    "Name": lineup_names.get((team_id, pid), ""),
                    "Appearances": values["starter"],
                    "Minutes": None,
                    "Goals": goal_counts.get((team_id, pid), 0),
                }
                order.append(pid)
            elif not str(roster[pid].get("Name") or "").strip():
                roster[pid]["Name"] = lineup_names.get((team_id, pid), "")

        for pid in order:
            row = roster[pid]
            row["Player ID"] = pid
            for header, metric_key in METRIC_KEYS.items():
                row[header] = metrics.get((team_id, pid), {}).get(metric_key, 0)

        missing_names = [
            pid for pid in order if not str(roster[pid].get("Name") or "").strip()
        ]
        unresolved_names_by_team[team_id] = missing_names

        if not dry_run:
            localized_headers = {
                canonical_header(worksheet.cell(header_row, column).value):
                worksheet.cell(header_row, column).value
                for column in range(1, worksheet.max_column + 1)
                if canonical_header(worksheet.cell(header_row, column).value)
            }
            for column, header in enumerate(HEADERS, start=1):
                worksheet.cell(header_row, column).value = localized_headers.get(
                    header, header
                )
            last_row = max(worksheet.max_row, header_row + len(order))
            for row_number in range(header_row + 1, last_row + 1):
                values = roster.get(order[row_number - header_row - 1], {}) if row_number <= header_row + len(order) else {}
                for column, header in enumerate(HEADERS, start=1):
                    worksheet.cell(row_number, column).value = values.get(header)
            worksheet.cell(3, 2).value = len(order)

        updated_sheets += 1
        total_players += len(order)

    if not dry_run:
        temporary_path = workbook_path.with_name(
            f"{workbook_path.stem}.pipeline-tmp{workbook_path.suffix}"
        )
        try:
            workbook.save(temporary_path)
            os.replace(temporary_path, workbook_path)
        finally:
            workbook.close()
            if temporary_path.exists():
                temporary_path.unlink()
    else:
        workbook.close()

    if report_path and not dry_run:
        update_report_rows(
            report_path,
            competition,
            {
                team_id: {
                    "unresolved_name_count": len(player_ids),
                    "unresolved_player_ids": "; ".join(player_ids),
                }
                for team_id, player_ids in unresolved_names_by_team.items()
            },
        )

    return updated_sheets, total_players


def validate_inputs(league_root, workbook_path):
    stats_by_team = collect_team_stats(league_root)
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    team_ids = set()
    required_headers = {"Player ID", "Name", "Appearances", "Minutes", "Goals"}
    for worksheet in workbook.worksheets:
        team_id = str(worksheet.cell(1, 2).value or "").strip()
        if not team_id:
            continue
        if team_id in team_ids:
            raise ValueError(f"Duplicate team ID in workbook {workbook_path}: {team_id}")
        team_ids.add(team_id)
        headers = {
            canonical_header(worksheet.cell(5, column).value)
            for column in range(1, worksheet.max_column + 1)
            if worksheet.cell(5, column).value is not None
            and canonical_header(worksheet.cell(5, column).value)
        }
        missing_headers = required_headers - headers
        if missing_headers:
            raise ValueError(
                f"Sheet {worksheet.title} is missing headers: "
                + ", ".join(sorted(missing_headers))
            )
    workbook.close()
    missing_stats = sorted(team_ids - set(stats_by_team))
    lineups_path = league_root / "lineup-results" / "lineups.json"
    if not lineups_path.is_file():
        raise FileNotFoundError(f"Lineups not found: {lineups_path}")
    lineups = load_json(lineups_path)
    if not isinstance(lineups, list):
        raise ValueError(f"{lineups_path} must contain a JSON array")
    lineup_ids = [str(item.get("MatchId") or "") for item in lineups]
    if len(lineup_ids) != len(set(lineup_ids)):
        raise ValueError(f"Duplicate match IDs in {lineups_path}")
    return len(team_ids), len(stats_by_team), len(lineups), missing_stats


def main():
    parser = argparse.ArgumentParser(
        description="Merge lineups into match details and refresh one league workbook."
    )
    parser.add_argument("--league-root", type=Path, required=True)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--merge-only", action="store_true")
    parser.add_argument("--availability-report", type=Path)
    parser.add_argument("--competition")
    args = parser.parse_args()

    if bool(args.availability_report) != bool(args.competition):
        raise ValueError(
            "--availability-report and --competition must be supplied together"
        )

    data_dir = args.league_root / "lineup-results"
    details_path = data_dir / "all-match-details.json"
    lineups_path = data_dir / "lineups.json"
    merged_path = data_dir / "all-merged-match-details.json"
    if not args.workbook.is_file():
        raise FileNotFoundError(f"Workbook not found: {args.workbook}")

    if args.validate_only:
        sheets, stats, lineups, missing_stats = validate_inputs(
            args.league_root, args.workbook
        )
        print(
            f"Validated {sheets} workbook teams, {stats} team-stat files, "
            f"and {lineups} lineup records."
        )
        if missing_stats:
            print("Teams without a matching team-stat JSON: " + ", ".join(missing_stats))
        return

    if not details_path.is_file():
        raise FileNotFoundError(f"Match details not found: {details_path}")
    if not lineups_path.is_file():
        raise FileNotFoundError(f"Lineups not found: {lineups_path}")
    if args.merge_only:
        merged = merge_lineups(details_path, lineups_path, merged_path)
        stats_by_team = collect_team_stats(args.league_root)
        run_reconciliation(
            stats_by_team,
            merged,
            args.availability_report,
            args.competition,
        )
        print(f"Merged {len(merged)} matches into {merged_path}; workbook was not changed.")
        return

    if args.dry_run:
        details = load_json(details_path)
        lineups = load_json(lineups_path)
        merged = []
        lineups_by_id = {str(item.get("MatchId")): item for item in lineups}
        for item in details:
            data = match_data(item)
            lineup = lineups_by_id.get(str(data.get("id")), {})
            data["lineups"] = {
                "starters": lineup.get("Starters", []),
                "substitutes": lineup.get("Substitutes", []),
                "coaches": lineup.get("Coaches", []),
            }
            merged.append(item)
    else:
        merged = merge_lineups(details_path, lineups_path, merged_path)

    stats_by_team = collect_team_stats(args.league_root)
    if args.dry_run:
        print("Dry run: reconciliation checks were not run.")
    else:
        run_reconciliation(
            stats_by_team,
            merged,
            args.availability_report,
            args.competition,
        )
    sheets, players = update_workbook(
        args.workbook,
        stats_by_team,
        merged,
        dry_run=args.dry_run,
        report_path=args.availability_report,
        competition=args.competition,
    )
    action = "Would refresh" if args.dry_run else "Refreshed"
    print(
        f"{action} {sheets} sheets / {players} player rows in {args.workbook}; "
        f"merged {len(merged)} matches from {len(stats_by_team)} team-stat files."
    )
    if args.dry_run:
        print(f"Dry run: no files were changed; merged output would be {merged_path}.")


if __name__ == "__main__":
    main()
