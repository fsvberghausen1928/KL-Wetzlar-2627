import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook


scripts_directory = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(scripts_directory))


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, scripts_directory / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


team_data_report = load_script("team_data_report", "team_data_report.py")
merge_and_update = load_script("merge_and_update", "merge-and-update.py")


TEAM_ID = "TEAM001"
OTHER_TEAM_ID = "TEAM002"
PLAYER_ID = "PLAYER001"
BENCH_PLAYER_ID = "PLAYER002"
LAST_SUCCESS = "2026-11-28T10:00:00Z"


def match(match_id, goal_scored):
    return {
        "data": {
            "id": match_id,
            "status": "finished",
            "home": {"team_id": TEAM_ID},
            "away": {"team_id": OTHER_TEAM_ID},
            "home_score": 1 if goal_scored else 0,
            "away_score": 0,
            "home_goals": [{"player": "Alice One"}] if goal_scored else [],
            "away_goals": [],
            "lineups": {
                "starters": [
                    {
                        "Side": "Home",
                        "PlayerId": PLAYER_ID,
                        "FirstName": "Alice",
                        "LastName": "One",
                        "Marker": "",
                    }
                ],
                "substitutes": [
                    {
                        "Side": "Home",
                        "PlayerId": BENCH_PLAYER_ID,
                        "FirstName": "Bench",
                        "LastName": "Player",
                        "Marker": "",
                    }
                ],
            },
        }
    }


class TeamDataReportTests(unittest.TestCase):
    def create_player_workbook(self, path, name=None):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet["B1"] = TEAM_ID
        for column, header in enumerate(merge_and_update.HEADERS, start=1):
            worksheet.cell(5, column).value = header
        worksheet["A6"] = PLAYER_ID
        worksheet["B6"] = name
        workbook.save(path)

    def test_initializes_report_with_saved_count_and_last_success(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project = Path(temporary_directory)
            league_root = project / "KLB"
            teams_directory = league_root / "Teams"
            teams_directory.mkdir(parents=True)
            (league_root / "team_ids.json").write_text(
                json.dumps([{"name": "Example Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            squad = {
                "pipeline_metadata": {"last_successful_fetch_utc": LAST_SUCCESS},
                "data": {
                    "team_id": TEAM_ID,
                    "kind": "squad",
                    "players": [{"player_id": PLAYER_ID}],
                    "count": 1,
                },
            }
            (teams_directory / "example.json").write_text(
                json.dumps(squad), encoding="utf-8"
            )
            report_path = project / "pipeline-reports" / "availability.csv"

            team_data_report.initialize_report(report_path, [("KLB", league_root)])
            row = team_data_report.read_report(report_path)[0]

            self.assertEqual(row["availability_status"], "Pending")
            self.assertEqual(row["players_in_file"], "1")
            self.assertEqual(row["unresolved_player_ids"], "")
            self.assertEqual(row["last_successful_fetch_utc"], LAST_SUCCESS)
            self.assertEqual(row["reconciliation_status"], "Pending")

    def test_reconciliation_warns_on_starts_goals_and_missing_roster_ids(self):
        stats = {
            TEAM_ID: {
                "players": [
                    {
                        "player_id": PLAYER_ID,
                        "appearances": 1,
                        "minutes": 90,
                        "goals": 2,
                    }
                ]
            }
        }
        results = merge_and_update.reconcile_team_stats(
            stats,
            [match("MATCH001", True), match("MATCH002", False)],
            {TEAM_ID: "Updated"},
        )

        self.assertEqual(results[TEAM_ID]["reconciliation_status"], "Warning")
        warnings = results[TEAM_ID]["reconciliation_warnings"]
        self.assertIn("starts exceed", warnings)
        self.assertIn("team page lists 2 goals but 1", warnings)
        self.assertIn("matchday player ID(s) are absent", warnings)

    def test_unpublished_team_is_not_reconciled_as_zero_stats(self):
        results = merge_and_update.reconcile_team_stats(
            {TEAM_ID: {"players": []}},
            [match("MATCH001", True)],
            {TEAM_ID: "Unpublished"},
        )

        self.assertEqual(results[TEAM_ID]["reconciliation_status"], "Not checked")
        self.assertEqual(results[TEAM_ID]["reconciliation_warning_count"], 0)

    def test_reconciliation_results_are_written_to_availability_report(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project = Path(temporary_directory)
            league_root = project / "KLB"
            league_root.mkdir()
            (league_root / "team_ids.json").write_text(
                json.dumps([{"name": "Example Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            report_path = project / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLB", league_root)])
            team_data_report.update_report_rows(
                report_path, "KLB", {TEAM_ID: {"availability_status": "Updated"}}
            )
            stats = {
                TEAM_ID: {
                    "players": [
                        {
                            "player_id": PLAYER_ID,
                            "appearances": 0,
                            "minutes": 90,
                            "goals": 2,
                        }
                    ]
                }
            }

            merge_and_update.run_reconciliation(
                stats, [match("MATCH001", True)], report_path, "KLB"
            )

            row = team_data_report.read_report(report_path)[0]
            self.assertEqual(row["reconciliation_status"], "Warning")
            self.assertEqual(row["reconciliation_warning_count"], "3")
            self.assertIn("starts exceed", row["reconciliation_warnings"])

    def test_workbook_uses_lineup_name_for_existing_blank_player_row(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workbook_path = Path(temporary_directory) / "teams.xlsx"
            self.create_player_workbook(workbook_path)

            merge_and_update.update_workbook(
                workbook_path, {}, [match("MATCH001", False)], dry_run=False
            )

            workbook = load_workbook(workbook_path, data_only=True)
            self.assertEqual(workbook.active["B6"].value, "One, Alice")
            workbook.close()

    def test_lineup_names_with_mojibake_resolve_to_clean_variant(self):
        merged = [match("MATCH001", False), match("MATCH002", False)]
        merged[0]["data"]["lineups"]["starters"][0]["LastName"] = "\u00d6mir"
        merged[1]["data"]["lineups"]["starters"][0]["LastName"] = "\u00c3\u2013mir"

        names = merge_and_update.collect_lineup_player_names(merged)

        self.assertEqual(names[(TEAM_ID, PLAYER_ID)], "\u00d6mir, Alice")

    def test_workbook_keeps_missing_name_and_reports_player_id(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            project = Path(temporary_directory)
            workbook_path = project / "teams.xlsx"
            self.create_player_workbook(workbook_path)
            league_root = project / "KLC"
            league_root.mkdir()
            (league_root / "team_ids.json").write_text(
                json.dumps([{"name": "Example Team", "teamId": TEAM_ID}]),
                encoding="utf-8",
            )
            report_path = project / "availability.csv"
            team_data_report.initialize_report(report_path, [("KLC", league_root)])

            merge_and_update.update_workbook(
                workbook_path,
                {},
                [],
                dry_run=False,
                report_path=report_path,
                competition="KLC",
            )

            workbook = load_workbook(workbook_path, data_only=True)
            self.assertEqual(workbook.active["A6"].value, PLAYER_ID)
            self.assertIsNone(workbook.active["B6"].value)
            workbook.close()
            row = team_data_report.read_report(report_path)[0]
            self.assertEqual(row["unresolved_name_count"], "1")
            self.assertEqual(row["unresolved_player_ids"], PLAYER_ID)


if __name__ == "__main__":
    unittest.main()
