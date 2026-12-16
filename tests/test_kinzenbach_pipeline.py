import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixtures = load_script("fetch_kinzenbach_fixtures", "fetch-kinzenbach-fixtures.py")
merge_and_update = load_script("merge_and_update", "merge-and-update.py")
scouting_reports = load_script(
    "refresh_kinzenbach_reports", "refresh-kinzenbach-reports.py"
)


TEAM_ID = "02I8LDHEA8000000VS5489B2VSVC88K8"
OTHER_TEAM_ID = "OTHERTEAM001"
MATCH_ID = "MATCH001"
TEAM_URL = fixtures.TEAM_URL.format(season="2627", team_id=TEAM_ID)


def match_row(
    match_id,
    date,
    time,
    verified,
    home_score="1",
    away_score="0",
    competition="Kreisliga B",
):
    verified_icon = '<span class="icon-verified"></span>' if verified else ""
    return f"""
    <tr class="row-competition">
      <td class="column-date"></td>
      <td class="column-team"><a>{competition}</a></td>
      <td>ME | 340046001</td>
    </tr>
    <tr class="odd">
      <td class="column-date"><span>So, {date} |&nbsp;</span>{time}</td>
      <td class="column-club">
        <a class="club-wrapper" href="https://www.fussball.de/mannschaft/kinzenbach/team-id/{TEAM_ID}">SG Kinzenbach II</a>
      </td>
      <td class="column-club">
        <a class="club-wrapper" href="https://www.fussball.de/mannschaft/other/team-id/{OTHER_TEAM_ID}">Opponent</a>
      </td>
      <td class="column-score"><a>
        <span data-obfuscation="font" class="score-left">{home_score}</span>
        <span class="colon">:</span>
        <span data-obfuscation="font" class="score-right">{away_score}{verified_icon}</span>
      </a></td>
      <td class="column-detail">
        <a href="https://www.fussball.de/spiel/kinzenbach-opponent/-/spiel/{match_id}">Details</a>
      </td>
    </tr>
    """


def team_page():
    return f"""
    <html>
      <div data-team-id="{TEAM_ID}"></div>
      <section id="team-competitions">
        <a href="https://www.fussball.de/spieltagsuebersicht/-/staffel/COMPETITION-G">
          KLB Gießen Gr.1
        </a>
      </section>
      <a data-ajax-resource="https://www.fussball.de/ajax.team.matchplan/-/mode/PAGE/team-id/{TEAM_ID}">Mannschaftsspielplan</a>
    </html>
    """


def matchplan_page():
    return f"""
    <form data-ajax-resource="https://www.fussball.de/ajax.team.matchplan.loadmore/-/datum-bis/2027-06-30/datum-von/2026-12-16/id/CLUB001/match-type/-1/mime-type/JSON/mode/PAGE/show-venues/false/team-id/{TEAM_ID}"></form>
    """


class KinzenbachFixtureTests(unittest.TestCase):
    def test_fixture_date_can_be_read_from_mobile_matchday_heading(self):
        date_value, time_value = fixtures.parse_fixture_date(
            "",
            "Sonntag, 06.09.2026 - 15:00 Uhr | Kreisliga B",
        )

        self.assertEqual(date_value, "2026-09-06")
        self.assertEqual(time_value, "15:00")

    def test_only_verified_klb_matches_are_returned_after_reschedule_deduplication(self):
        body = (
            match_row(
                "FRIENDLY001",
                "03.07.26",
                "19:00",
                True,
                competition="Kreisfreundschaftsspiele",
            )
            + match_row(MATCH_ID, "06.09.26", "15:00", False)
            + match_row(MATCH_ID, "13.09.26", "16:00", True, "2", "1")
        )

        discovered = fixtures.parse_matchplan(body, TEAM_ID)

        self.assertEqual(len(discovered), 1)
        self.assertEqual(discovered[0]["id"], MATCH_ID)
        self.assertEqual(discovered[0]["date"], "2026-09-13")
        self.assertEqual(discovered[0]["status"], "finished")
        self.assertEqual(discovered[0]["home_score"], 2)
        self.assertEqual(discovered[0]["away_score"], 1)

    def test_discovery_uses_team_page_competition_and_writes_validated_outputs(self):
        fixture_html = match_row(MATCH_ID, "13.09.26", "16:00", True, "2", "1")
        responses = [
            team_page(),
            matchplan_page(),
            json.dumps({"success": True, "html": fixture_html}),
        ]

        def fake_fetcher(_url, _referer):
            return responses.pop(0)

        competition_id, discovered = fixtures.discover_fixtures(
            TEAM_URL,
            TEAM_ID,
            "2627",
            fetcher=fake_fetcher,
        )
        self.assertEqual(competition_id, "COMPETITION-G")
        self.assertEqual([item["id"] for item in discovered], [MATCH_ID])

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            fixtures.write_outputs(root, competition_id, discovered)
            matches = json.loads(
                (root / "lineup-results" / "matches.json").read_text(
                    encoding="utf-8"
                )
            )
            match_ids = (
                root / "lineup-results" / "matchids.txt"
            ).read_text(encoding="utf-8").splitlines()

        self.assertEqual(matches["data"]["competition_id"], competition_id)
        self.assertEqual(matches["data"]["count"], 1)
        self.assertEqual(match_ids, [MATCH_ID])

    def test_german_workbook_headers_are_preserved_during_stats_update(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workbook_path = Path(temporary_directory) / "kinzenbach-de.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet["B1"] = TEAM_ID
            german_headers = [
                merge_and_update.GERMAN_HEADERS[header]
                for header in merge_and_update.HEADERS
            ]
            for column, header in enumerate(german_headers, start=1):
                worksheet.cell(5, column).value = header
            workbook.save(workbook_path)

            merge_and_update.update_workbook(
                workbook_path,
                {
                    TEAM_ID: {
                        "players": [
                            {
                                "player_id": "PLAYER001",
                                "name": "Example Player",
                                "appearances": 2,
                                "minutes": 180,
                                "goals": 1,
                            }
                        ]
                    }
                },
                [],
                dry_run=False,
            )

            updated = load_workbook(workbook_path, data_only=True)
            worksheet = updated.active
            self.assertEqual(worksheet["C5"].value, "Einsätze")
            self.assertEqual(worksheet["G5"].value, "Tore")
            self.assertEqual(worksheet["C6"].value, 2)
            self.assertEqual(worksheet["G6"].value, 1)
            updated.close()

    def test_clean_sheet_can_be_derived_from_goal_events_when_fixture_scores_are_unmapped(self):
        merged = [
            {
                "data": {
                    "status": "finished",
                    "home": {"team_id": TEAM_ID},
                    "away": {"team_id": OTHER_TEAM_ID},
                    "events": [{"type": "goal", "side": "home"}],
                    "lineups": {
                        "starters": [
                            {
                                "Side": "Home",
                                "PlayerId": "KEEPER001",
                                "Marker": "T",
                            }
                        ],
                        "substitutes": [],
                    },
                }
            }
        ]

        metrics, _ = merge_and_update.build_player_metrics(merged)

        self.assertEqual(metrics[(TEAM_ID, "KEEPER001")]["cleansheet"], 1)

    def test_scouting_sheets_and_charts_follow_refreshed_team_stats_in_both_languages(self):
        language_cases = [
            ("SG Kinzenbach II 2627.xlsx", "Players", "Keepers", "Dashboard"),
            (
                "SG Kinzenbach II 2627 - Deutsch.xlsx",
                "Feldspieler",
                "Torhüter",
                "Übersicht",
            ),
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            for filename, player_sheet_name, keeper_sheet_name, dashboard_name in language_cases:
                target = Path(temporary_directory) / filename
                shutil.copy2(ROOT / filename, target)
                workbook = load_workbook(target)
                team_sheet = workbook.worksheets[0]
                columns = {
                    merge_and_update.canonical_header(team_sheet.cell(5, column).value): column
                    for column in range(1, team_sheet.max_column + 1)
                    if merge_and_update.canonical_header(team_sheet.cell(5, column).value)
                }
                for row in range(6, team_sheet.max_row + 1):
                    for column in range(1, team_sheet.max_column + 1):
                        team_sheet.cell(row, column).value = None
                player = {
                    "Player ID": "PLAYER001",
                    "Name": "Scoring Keeper",
                    "Appearances": 2,
                    "Starter": 2,
                    "substitute": 0,
                    "Minutes": 180,
                    "Goals": 1,
                    "Torwart": 1,
                    "Unused Torwart": 0,
                    "Cleansheet": 1,
                    "Captain": 0,
                }
                for header, value in player.items():
                    team_sheet.cell(6, columns[header]).value = value
                workbook.save(target)
                workbook.close()

                counts = scouting_reports.refresh_workbook(target, TEAM_ID)

                refreshed = load_workbook(target, data_only=True)
                players = refreshed[player_sheet_name]
                keepers = refreshed[keeper_sheet_name]
                dashboard = refreshed[dashboard_name]
                self.assertEqual(counts, (1, 1))
                self.assertEqual(players["B2"].value, "Scoring Keeper")
                self.assertEqual(players["F2"].value, 0.5)
                self.assertIn(
                    str(players["J2"].value).casefold(),
                    {"not verified", "nicht verifiziert"},
                )
                self.assertEqual(keepers["B2"].value, "Scoring Keeper")
                self.assertEqual(dashboard.max_row, 67)
                self.assertEqual([len(chart.ser) for chart in dashboard._charts], [3, 3])
                refreshed.close()


if __name__ == "__main__":
    unittest.main()
