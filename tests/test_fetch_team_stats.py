import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock

script_path = Path(__file__).resolve().parents[1] / "scripts" / "fetch-team-stats.py"
sys.path.insert(0, str(script_path.parent))
import team_data_report


spec = importlib.util.spec_from_file_location("fetch_team_stats", script_path)
fetch_team_stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_team_stats)


TEAM_ID = "011MIA0EM0000000VTVG0001VTR8C1K7"
PLAYER_ID = "01TR0N5D0C000000VS541L4JVUGE74HP"


def squad_page(team_id=TEAM_ID, player_id=PLAYER_ID, encoded_name="&#xE000;&#xE001;"):
    return f"""
    <div data-team-id="{team_id}"></div>
    <table>
      <thead><tr><th>Spieler</th><th>Einsätze</th>
      <th>Einsatzminuten</th><th>Tore</th></tr></thead>
      <tbody><tr>
        <td><a class="player-wrapper" href="/spielerprofil/-/userid/{player_id}">
          <span data-obfuscation="font-a">{encoded_name}</span>
        </a></td>
        <td>16</td><td>1419</td><td>5</td>
      </tr></tbody>
    </table>
    """


def unpublished_squad_page(team_id=TEAM_ID):
    return f"""
    <div data-team-id="{team_id}">
      <div class="filter-message">
        <p class="headline">Die Kaderliste ist bisher nicht zur Veröffentlichung freigegeben.</p>
      </div>
    </div>
    """


class FetchTeamStatsTests(unittest.TestCase):
    def test_decodes_names_and_numeric_stats(self):
        players, warnings = fetch_team_stats.parse_squad_page(
            squad_page(),
            TEAM_ID,
            {"font-a": {"E000": "Dallas,", "E001": " Ioannis"}},
            {},
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            players,
            [
                {
                    "player_id": PLAYER_ID,
                    "name": "Dallas, Ioannis",
                    "appearances": 16,
                    "minutes": 1419,
                    "goals": 5,
                    "cells": ["16", "1419", "5"],
                }
            ],
        )

    def test_keeps_existing_name_when_glyph_is_unmapped(self):
        players, warnings = fetch_team_stats.parse_squad_page(
            squad_page(encoded_name="&#xE999;"),
            TEAM_ID,
            {"font-a": {}},
            {PLAYER_ID: "Saved Name"},
        )

        self.assertEqual(players[0]["name"], "Saved Name")
        self.assertEqual(len(warnings), 1)

    def test_keeps_stats_when_new_player_name_is_unmapped(self):
        players, warnings = fetch_team_stats.parse_squad_page(
            squad_page(encoded_name="&#xE999;"),
            TEAM_ID,
            {"font-a": {}},
            {},
        )

        self.assertEqual(players[0]["name"], "")
        self.assertEqual(players[0]["goals"], 5)
        self.assertEqual(len(warnings), 1)

    def test_unpublished_page_is_skipped_without_changing_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory)
            root = project_root / "KLB Wetzlar 2627"
            teams_directory = root / "Teams"
            teams_directory.mkdir(parents=True)
            (root / "team_ids.json").write_text(
                json.dumps([{"name": "First Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            original = {
                "code": 200,
                "msg": "OK",
                "data": {"team_id": TEAM_ID, "kind": "squad", "players": []},
            }
            squad_path = teams_directory / "first.json"
            squad_path.write_text(json.dumps(original), encoding="utf-8")
            (project_root / "glyph-map.json").write_text("{}", encoding="utf-8")
            report_path = project_root / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLB", root)])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = fetch_team_stats.refresh_team_stats(
                    root,
                    "2627",
                    fetcher=Mock(return_value=unpublished_squad_page()),
                    report_file=report_path,
                    competition="KLB",
                )

            self.assertEqual(result, 0)
            self.assertEqual(json.loads(squad_path.read_text(encoding="utf-8")), original)
            report_row = team_data_report.read_report(report_path)[0]
            self.assertEqual(report_row["availability_status"], "Unpublished")
            self.assertEqual(report_row["players_in_file"], "0")

    def test_successful_refresh_updates_by_team_id_and_creates_missing_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory)
            root = project_root / "KLB Wetzlar 2627"
            teams_directory = root / "Teams"
            teams_directory.mkdir(parents=True)
            second_team_id = "SECOND123"
            (root / "team_ids.json").write_text(
                json.dumps(
                    [
                        {"name": "First Team", "teamId": TEAM_ID},
                        {"team_name": "Second Team", "team_id": second_team_id},
                    ]
                ),
                encoding="utf-8",
            )
            (project_root / "glyph-map.json").write_text(
                json.dumps({"font-a": {"E000": "Dallas,", "E001": " Ioannis"}}),
                encoding="utf-8",
            )
            old_path = teams_directory / "old-first-name.json"
            old_path.write_text(
                json.dumps(
                    {
                        "code": 200,
                        "msg": "OK",
                        "data": {
                            "team_id": TEAM_ID,
                            "kind": "squad",
                            "players": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            report_path = project_root / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLB", root)])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = fetch_team_stats.refresh_team_stats(
                    root,
                    "2627",
                    fetcher=Mock(
                        side_effect=[
                            squad_page(team_id=TEAM_ID),
                            squad_page(team_id=second_team_id),
                        ]
                    ),
                    report_file=report_path,
                    competition="KLB",
                )

            self.assertEqual(result, 0)
            self.assertEqual(json.loads(old_path.read_text(encoding="utf-8"))["data"]["players"][0]["name"], "Dallas, Ioannis")
            new_path = teams_directory / "Second Team.json"
            self.assertTrue(new_path.is_file())
            created = json.loads(new_path.read_text(encoding="utf-8"))
            self.assertEqual(created["data"]["team_id"], second_team_id)
            self.assertEqual(created["data"]["players"][0]["goals"], 5)
            report_rows = {
                row["team_id"]: row for row in team_data_report.read_report(report_path)
            }
            self.assertEqual(report_rows[TEAM_ID]["availability_status"], "Updated")
            self.assertEqual(report_rows[TEAM_ID]["players_refreshed"], "1")
            self.assertTrue(report_rows[TEAM_ID]["last_successful_fetch_utc"])
            self.assertEqual(
                report_rows[second_team_id]["availability_status"], "Updated"
            )

    def test_unresolved_player_name_is_reported_with_its_player_id(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory)
            root = project_root / "KLB Wetzlar 2627"
            teams_directory = root / "Teams"
            teams_directory.mkdir(parents=True)
            (root / "team_ids.json").write_text(
                json.dumps([{"name": "First Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            (project_root / "glyph-map.json").write_text(
                json.dumps({"font-a": {}}), encoding="utf-8"
            )
            report_path = project_root / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLB", root)])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = fetch_team_stats.refresh_team_stats(
                    root,
                    "2627",
                    fetcher=Mock(
                        return_value=squad_page(encoded_name="&#xE999;")
                    ),
                    report_file=report_path,
                    competition="KLB",
                )

            self.assertEqual(result, 0)
            report_row = team_data_report.read_report(report_path)[0]
            self.assertEqual(report_row["unresolved_name_count"], "1")
            self.assertEqual(report_row["unresolved_player_ids"], PLAYER_ID)

    def test_failed_team_fetch_does_not_replace_any_squad_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory)
            root = project_root / "KLB Wetzlar 2627"
            teams_directory = root / "Teams"
            teams_directory.mkdir(parents=True)
            (root / "team_ids.json").write_text(
                json.dumps(
                    [
                        {"name": "First Team", "teamId": TEAM_ID},
                        {"team_name": "Second Team", "team_id": "SECOND123"},
                    ]
                ),
                encoding="utf-8",
            )
            original = {
                "code": 200,
                "msg": "OK",
                "data": {
                    "team_id": TEAM_ID,
                    "kind": "squad",
                    "players": [{"player_id": PLAYER_ID, "name": "Old Name"}],
                },
            }
            squad_path = teams_directory / "first.json"
            squad_path.write_text(json.dumps(original), encoding="utf-8")
            (project_root / "glyph-map.json").write_text(
                json.dumps({"font-a": {"E000": "New", "E001": " Name"}}),
                encoding="utf-8",
            )
            fetcher = Mock(side_effect=[squad_page(), RuntimeError("network unavailable")])
            report_path = project_root / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLB", root)])

            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = fetch_team_stats.refresh_team_stats(
                    root,
                    "2627",
                    fetcher=fetcher,
                    report_file=report_path,
                    competition="KLB",
                )

            self.assertEqual(result, 1)
            self.assertEqual(json.loads(squad_path.read_text(encoding="utf-8")), original)
            self.assertFalse((teams_directory / "Second Team.json").exists())
            report_rows = {
                row["team_id"]: row for row in team_data_report.read_report(report_path)
            }
            self.assertEqual(
                report_rows[TEAM_ID]["availability_status"], "Not committed"
            )
            self.assertEqual(
                report_rows["SECOND123"]["availability_status"], "Failed"
            )

    def test_dry_run_does_not_fetch_or_write(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "KLB Wetzlar 2627"
            teams_directory = root / "Teams"
            teams_directory.mkdir(parents=True)
            (root / "team_ids.json").write_text(
                json.dumps([{"name": "First Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            fetcher = Mock()

            with redirect_stdout(io.StringIO()):
                result = fetch_team_stats.refresh_team_stats(
                    root, "2627", dry_run=True, fetcher=fetcher
                )

            self.assertEqual(result, 0)
            fetcher.assert_not_called()
            self.assertEqual(list(teams_directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
