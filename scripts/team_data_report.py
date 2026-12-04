import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path


REPORT_FIELDS = [
    "run_at_utc",
    "league",
    "team",
    "team_id",
    "availability_status",
    "players_in_file",
    "players_refreshed",
    "unresolved_name_count",
    "unresolved_player_ids",
    "last_successful_fetch_utc",
    "reconciliation_status",
    "reconciliation_warning_count",
    "reconciliation_warnings",
    "notes",
]


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def read_report(path):
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def write_report(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=REPORT_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def load_teams(root):
    path = root / "team_ids.json"
    with path.open("r", encoding="utf-8-sig") as file:
        entries = json.load(file)
    if not isinstance(entries, list):
        raise ValueError(f"{path} must contain a JSON list")
    teams = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid team entry in {path}")
        name = str(entry.get("name") or entry.get("team_name") or "").strip()
        team_id = str(entry.get("teamId") or entry.get("team_id") or "").strip()
        if not name or not team_id:
            raise ValueError(f"Team entries in {path} must have a name and ID")
        teams.append({"name": name, "team_id": team_id})
    return teams


def read_saved_team_state(root):
    saved = {}
    teams_directory = root / "Teams"
    for path in sorted(teams_directory.glob("*.json")):
        with path.open("r", encoding="utf-8-sig") as file:
            content = json.load(file)
        data = content.get("data") if isinstance(content, dict) else None
        if not isinstance(data, dict) or data.get("kind") != "squad":
            continue
        team_id = str(data.get("team_id") or "").strip()
        if not team_id:
            continue
        players = data.get("players")
        player_count = len(players) if isinstance(players, list) else ""
        metadata = content.get("pipeline_metadata") or {}
        last_success = (
            metadata.get("last_successful_fetch_utc")
            if isinstance(metadata, dict)
            else ""
        )
        saved[team_id] = {
            "players_in_file": player_count,
            "last_successful_fetch_utc": last_success or "",
        }
    return saved


def initialize_report(report_path, leagues):
    previous_rows = {
        (row.get("league", ""), row.get("team_id", "")): row
        for row in read_report(report_path)
    }
    run_at = utc_now()
    rows = []
    for league, root in leagues:
        teams = load_teams(root)
        saved_state = read_saved_team_state(root)
        for team in teams:
            team_id = team["team_id"]
            previous = previous_rows.get((league, team_id), {})
            saved = saved_state.get(team_id, {})
            rows.append(
                {
                    "run_at_utc": run_at,
                    "league": league,
                    "team": team["name"],
                    "team_id": team_id,
                    "availability_status": "Pending",
                    "players_in_file": saved.get("players_in_file", ""),
                    "players_refreshed": "",
                    "unresolved_name_count": "",
                    "unresolved_player_ids": "",
                    "last_successful_fetch_utc": (
                        previous.get("last_successful_fetch_utc")
                        or saved.get("last_successful_fetch_utc")
                        or ""
                    ),
                    "reconciliation_status": "Pending",
                    "reconciliation_warning_count": "",
                    "reconciliation_warnings": "",
                    "notes": "",
                }
            )
    write_report(report_path, rows)


def update_report_rows(report_path, league, updates):
    rows = read_report(report_path)
    indexed = {
        (row.get("league", ""), row.get("team_id", "")): row
        for row in rows
    }
    for team_id, values in updates.items():
        row = indexed.get((league, team_id))
        if row is None:
            raise ValueError(
                f"Availability report has no row for {league}, team ID {team_id}"
            )
        row.update(values)
    write_report(report_path, rows)


def main():
    parser = argparse.ArgumentParser(
        description="Initialize the pipeline's team-data availability CSV."
    )
    parser.add_argument("--report-file", type=Path, required=True)
    parser.add_argument(
        "--league",
        nargs=2,
        action="append",
        required=True,
        metavar=("NAME", "ROOT"),
    )
    args = parser.parse_args()
    try:
        initialize_report(
            args.report_file,
            [(name, Path(root)) for name, root in args.league],
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    print(f"Initialized availability report: {args.report_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
