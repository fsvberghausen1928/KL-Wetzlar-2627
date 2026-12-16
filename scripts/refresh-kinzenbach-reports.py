import argparse
from copy import deepcopy
import os
from pathlib import Path
import sys

from openpyxl import load_workbook
from openpyxl.chart.data_source import NumVal
from openpyxl.utils.cell import get_column_letter, quote_sheetname


TEAM_ID = "02I8LDHEA8000000VS5489B2VSVC88K8"
TEAM_NAME = "SG Kinzenbach II"
COMPETITION_NAME = "KLB Gießen Gr. 1"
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
HEADER_ALIASES = {
    "spieler-id": "Player ID",
    "name": "Name",
    "einsätze": "Appearances",
    "startelfeinsätze": "Starter",
    "ersatzbank-nennungen": "substitute",
    "minuten": "Minutes",
    "tore": "Goals",
    "torwart-einsätze": "Torwart",
    "ungenutzte torwart-nennungen": "Unused Torwart",
    "zu-null-spiele": "Cleansheet",
    "kapitän": "Captain",
}


def canonical_header(value):
    label = str(value or "").strip()
    if label in HEADERS:
        return label
    return HEADER_ALIASES.get(label.casefold())


def nonnegative_integer(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float) and value.is_integer():
        return max(0, int(value))
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def read_roster(workbook, team_id):
    team_sheets = [
        worksheet
        for worksheet in workbook.worksheets
        if str(worksheet.cell(1, 2).value or "").strip() == team_id
    ]
    if len(team_sheets) != 1:
        raise ValueError(
            f"Expected one team sheet for {team_id}; found {len(team_sheets)}"
        )

    worksheet = team_sheets[0]
    columns = {}
    for column in range(1, worksheet.max_column + 1):
        header = canonical_header(worksheet.cell(5, column).value)
        if header:
            if header in columns:
                raise ValueError(f"Duplicate {header!r} header on sheet {worksheet.title}")
            columns[header] = column
    missing = set(HEADERS) - set(columns)
    if missing:
        raise ValueError(
            f"Team sheet {worksheet.title} is missing headers: "
            + ", ".join(sorted(missing))
        )

    players = []
    for row in range(6, worksheet.max_row + 1):
        player_id = str(worksheet.cell(row, columns["Player ID"]).value or "").strip()
        name = str(worksheet.cell(row, columns["Name"]).value or "").strip()
        if not player_id or not name:
            continue
        player = {
            "player_id": player_id,
            "name": name,
        }
        for header in HEADERS:
            if header not in {"Player ID", "Name"}:
                player[header] = worksheet.cell(row, columns[header]).value
        players.append(player)
    return players


def old_report_values(worksheet, name_column, value_column):
    values = {}
    for row in range(2, worksheet.max_row + 1):
        name = str(worksheet.cell(row, name_column).value or "").strip()
        if name:
            values[name] = worksheet.cell(row, value_column).value
    return values


def english_player_note(player):
    appearances = player["appearances"]
    minutes = player["minutes"]
    starts = player["starts"]
    small_sample = " Small sample; interpret cautiously." if appearances < 8 else ""
    minute_text = (
        f"{minutes} minutes total playing time."
        if minutes is not None
        else "Minutes unavailable."
    )
    return (
        f"{appearances} appearance(s); {starts} start(s). "
        f"{minute_text}{small_sample}"
    )


def german_player_note(player):
    appearances = player["appearances"]
    minutes = player["minutes"]
    starts = player["starts"]
    small_sample = " Kleine Stichprobe; vorsichtig bewerten." if appearances < 8 else ""
    minute_text = (
        f"{minutes} Minuten Gesamtspielzeit."
        if minutes is not None
        else "Minuten nicht verfügbar."
    )
    return (
        f"{appearances} Einsatz/Einsätze; {starts} Startelfeinsatz(e). "
        f"{minute_text}{small_sample}"
    )


def make_outfield_candidates(players, existing_colours, language):
    candidates = []
    for source in players:
        appearances = nonnegative_integer(source["Appearances"])
        goals = nonnegative_integer(source["Goals"])
        name = source["name"]
        if appearances == 0 or not name or goals / appearances < 0.5:
            continue
        ratio = goals / appearances
        player = {
            "name": name,
            "goals": goals,
            "appearances": appearances,
            "ratio": ratio,
            "minutes": source["Minutes"],
            "starts": nonnegative_integer(source["Starter"]),
            "substitutes": nonnegative_integer(source["substitute"]),
        }
        same_match_count = "Nicht verifiziert" if language == "de" else "Not verified"
        colour_key = existing_colours.get(name)
        if language == "en":
            note = english_player_note(player)
            assessment = (
                f"{goals} goals in {appearances} appearance(s) "
                f"({ratio:.2f} goals/app) meet the 0.50 screen. "
                "Assess role, chance quality and opposition context live; "
                "this rate alone does not establish overall fit."
            )
        else:
            note = german_player_note(player)
            assessment = (
                f"{goals} Tore in {appearances} Einsatz/Einsätzen "
                f"({ratio:.2f} Tore/Einsatz) erfüllen die 0,50-Grenze. "
                "Rolle, Chancenqualität und Gegnerkontext live beurteilen; "
                "die Quote allein belegt keine Gesamteignung."
            )
        candidates.append(
            {
                "values": [
                    COMPETITION_NAME if language == "en" else "KLB Gießen Gr. 1",
                    name,
                    TEAM_NAME,
                    goals,
                    appearances,
                    ratio,
                    player["minutes"],
                    player["starts"],
                    player["substitutes"],
                    same_match_count,
                    note,
                    assessment,
                    colour_key,
                ],
                "name": name,
                "x": appearances,
                "y": ratio,
            }
        )
    return sorted(
        candidates,
        key=lambda item: (
            -item["y"],
            -item["values"][3],
            -item["x"],
            item["name"].casefold(),
        ),
    )


def make_goalkeeper_candidates(players, language):
    candidates = []
    for source in players:
        goalkeeper_appearances = nonnegative_integer(source["Torwart"])
        unused = nonnegative_integer(source["Unused Torwart"])
        if goalkeeper_appearances == 0 and unused == 0:
            continue
        appearances = nonnegative_integer(source["Appearances"])
        clean_sheets = nonnegative_integer(source["Cleansheet"])
        rate = (
            clean_sheets / goalkeeper_appearances
            if goalkeeper_appearances
            else 0
        )
        name = source["name"]
        if language == "en":
            if goalkeeper_appearances:
                note = (
                    f"{goalkeeper_appearances} goalkeeper appearance(s); "
                    f"{clean_sheets} clean sheet(s) ({rate:.0%}); "
                    f"{unused} unused reserve listing(s)."
                )
                assessment = (
                    f"{clean_sheets} clean sheet(s) in {goalkeeper_appearances} "
                    "goalkeeper appearance(s) is a team-level signal, not an "
                    "individual ability measure. Assess shot-stopping, handling "
                    "and distribution live."
                )
            else:
                note = (
                    f"No goalkeeper appearances; {unused} unused reserve "
                    "listing(s)."
                )
                assessment = (
                    "There is no goalkeeper performance sample in this data. "
                    "Reserve listings may justify confirming the current role, "
                    "but are not evidence of ability or transfer interest."
                )
        elif goalkeeper_appearances:
            note = (
                f"{goalkeeper_appearances} Torwart-Einsatz/Einsätze; "
                f"{clean_sheets} Zu-Null-Spiel(e) ({rate:.0%}); "
                f"{unused} ungenutzte Torwart-Nennung(en)."
            )
            assessment = (
                f"{clean_sheets} Zu-Null-Spiel(e) in {goalkeeper_appearances} "
                "Torwart-Einsatz/Einsätzen sind ein mannschaftsbezogener Hinweis, "
                "kein individuelles Leistungsmaß. Schussabwehr, Fangsicherheit "
                "und Spieleröffnung live beurteilen."
            )
        else:
            note = f"Keine Torwart-Einsätze; {unused} ungenutzte Nennung(en)."
            assessment = (
                "Es liegt keine Torwart-Leistungsstichprobe vor. Ungenutzte "
                "Nennungen können Anlass sein, die aktuelle Rolle zu klären, "
                "sind aber kein Leistungs- oder Wechselinteresse-Nachweis."
            )
        candidates.append(
            {
                "values": [
                    COMPETITION_NAME if language == "en" else "KLB Gießen Gr. 1",
                    name,
                    TEAM_NAME,
                    appearances,
                    goalkeeper_appearances,
                    unused,
                    clean_sheets,
                    rate,
                    note,
                    assessment,
                ],
                "name": name,
                "x": goalkeeper_appearances,
                "y": rate,
            }
        )
    return sorted(
        candidates,
        key=lambda item: (
            -item["x"],
            -item["y"],
            item["name"].casefold(),
        ),
    )


def update_table(worksheet, rows, column_count):
    for row in range(2, worksheet.max_row + 1):
        for column in range(1, column_count + 1):
            worksheet.cell(row, column).value = None
    for row_number, values in enumerate(rows, start=2):
        for column, value in enumerate(values, start=1):
            worksheet.cell(row_number, column).value = value


def set_num_cache(reference, value):
    if reference is None or reference.numCache is None:
        return
    cache = reference.numCache
    cache.pt = [point for point in cache.pt if point.idx != 0]
    cache.pt.append(NumVal(idx=0, v=str(value)))
    if cache.ptCount is not None:
        cache.ptCount = 1


def set_chart_series(chart, sheet_name, candidates, x_column, y_column):
    existing_series = list(chart.ser)
    guide_series = existing_series[-2:] if len(existing_series) >= 2 else []
    candidate_series = existing_series[:-2] if guide_series else existing_series
    by_name = {
        series.tx.v: series
        for series in candidate_series
        if series.tx is not None and series.tx.v
    }
    template = candidate_series[0] if candidate_series else (
        guide_series[0] if guide_series else None
    )
    refreshed = []
    for row_number, candidate in enumerate(candidates, start=2):
        source = by_name.get(candidate["name"]) or template
        if source is None:
            raise ValueError("Cannot create chart series because the workbook has no template")
        series = deepcopy(source)
        if series.tx is not None:
            series.tx.v = candidate["name"]
        series.xVal.numRef.f = (
            f"{quote_sheetname(sheet_name)}!"
            f"${get_column_letter(x_column)}${row_number}"
        )
        series.yVal.numRef.f = (
            f"{quote_sheetname(sheet_name)}!"
            f"${get_column_letter(y_column)}${row_number}"
        )
        set_num_cache(series.xVal.numRef, candidate["x"])
        set_num_cache(series.yVal.numRef, candidate["y"])
        refreshed.append(series)
    chart.ser = refreshed + guide_series


def refresh_workbook(workbook_path, team_id):
    workbook = load_workbook(workbook_path)
    if "Players" in workbook.sheetnames:
        language = "en"
        dashboard_name = "Dashboard"
        players_name = "Players"
        keepers_name = "Keepers"
        readme_name = "Read Me"
    elif "Feldspieler" in workbook.sheetnames:
        language = "de"
        dashboard_name = "Übersicht"
        players_name = "Feldspieler"
        keepers_name = "Torhüter"
        readme_name = "Hinweise"
    else:
        workbook.close()
        raise ValueError(f"Workbook has no Kinzenbach scouting sheets: {workbook_path}")

    if readme_name not in workbook.sheetnames:
        workbook.close()
        raise ValueError(f"Workbook is missing the {readme_name!r} sheet")
    players = read_roster(workbook, team_id)
    player_sheet = workbook[players_name]
    keeper_sheet = workbook[keepers_name]
    existing_colours = old_report_values(player_sheet, 2, 13)
    outfield = make_outfield_candidates(players, existing_colours, language)
    keepers = make_goalkeeper_candidates(players, language)
    update_table(player_sheet, [item["values"] for item in outfield], 13)
    update_table(keeper_sheet, [item["values"] for item in keepers], 10)

    dashboard = workbook[dashboard_name]
    dashboard["A5"] = (
        f"{len(outfield)} screened entries"
        if language == "en"
        else f"{len(outfield)} gefilterte Einträge"
    )
    dashboard["F5"] = (
        f"{len(keepers)} screened entries"
        if language == "en"
        else f"{len(keepers)} gefilterte Einträge"
    )
    if len(dashboard._charts) < 2:
        workbook.close()
        raise ValueError(f"Dashboard is missing its two scouting charts: {workbook_path}")
    set_chart_series(dashboard._charts[0], players_name, outfield, 5, 6)
    set_chart_series(dashboard._charts[1], keepers_name, keepers, 5, 8)

    temporary_path = workbook_path.with_name(
        f"{workbook_path.stem}.scouting-tmp{workbook_path.suffix}"
    )
    try:
        workbook.save(temporary_path)
        workbook.close()
        os.replace(temporary_path, workbook_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return len(outfield), len(keepers)


def main():
    parser = argparse.ArgumentParser(
        description="Refresh Kinzenbach scouting tables and dashboard charts."
    )
    parser.add_argument("--team-id", default=TEAM_ID)
    parser.add_argument("--workbook", type=Path, action="append", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        for path in args.workbook:
            if not path.is_file():
                raise FileNotFoundError(f"Workbook not found: {path}")
            if args.dry_run:
                workbook = load_workbook(path, read_only=True, data_only=True)
                players = read_roster(workbook, args.team_id)
                workbook.close()
                outfield = make_outfield_candidates(players, {}, "en")
                keepers = make_goalkeeper_candidates(players, "en")
                print(
                    f"Validated {path}: {len(outfield)} outfield and "
                    f"{len(keepers)} goalkeeper entries."
                )
                continue
            outfield_count, keeper_count = refresh_workbook(path, args.team_id)
            print(
                f"Refreshed {path}: {outfield_count} outfield and "
                f"{keeper_count} goalkeeper entries."
            )
    except (OSError, ValueError) as error:
        print(f"Kinzenbach scouting refresh failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
