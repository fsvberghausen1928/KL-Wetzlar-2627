import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


REQUEST_DELAY_SECONDS = 0.5


def load_json(path):
    with path.open("r", encoding="utf-8-sig") as file:
        return json.load(file)


def write_json_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def fixture_signature(match):
    return {
        key: match.get(key)
        for key in ("url", "date", "time", "status", "home_score", "away_score", "home", "away")
    }


def load_previous_results(path):
    if not path.exists():
        return {}
    content = load_json(path)
    if not isinstance(content, list):
        raise ValueError(f"{path} must contain a JSON array")
    results = {}
    for item in content:
        data = item.get("data", {}) if isinstance(item, dict) else {}
        match_id = data.get("id")
        if match_id:
            results[str(match_id)] = item
    return results


def load_previous_errors(path):
    if not path.exists():
        return {}
    content = load_json(path)
    if not isinstance(content, list):
        raise ValueError(f"{path} must contain a JSON array")
    errors = {}
    for item in content:
        if isinstance(item, dict) and item.get("id"):
            errors[str(item["id"])] = item
    return errors


def build_player_names(path):
    player_names = {}
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        for player in csv.DictReader(file):
            player_id = player.get("PlayerId", "").strip()
            name = " ".join(
                part.strip()
                for part in (player.get("FirstName", ""), player.get("LastName", ""))
                if part.strip()
            )
            if player_id and name:
                player_names[player_id] = name
    return player_names


def fetch_text(url, referer):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "Referer": referer,
        },
    )
    last_error = None
    for attempt in range(4):
        if attempt or fetch_text.last_request:
            time.sleep(REQUEST_DELAY_SECONDS if attempt == 0 else 2**attempt)
        fetch_text.last_request = True
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                break
        except (urllib.error.URLError, TimeoutError) as error:
            last_error = error
            if attempt == 3:
                break
    raise RuntimeError(f"Request failed for {url}: {last_error}") from last_error


fetch_text.last_request = False


def strip_tags(fragment):
    return html.unescape(re.sub(r"<[^>]*>", "", fragment)).strip()


def decode_obfuscated(font_id, fragment, glyph_maps):
    encoded = strip_tags(fragment)
    mapping = glyph_maps.get(font_id, {})
    decoded = []
    unresolved = False
    for character in encoded:
        codepoint = ord(character)
        if 0xE000 <= codepoint <= 0xF8FF:
            letter = mapping.get(f"{codepoint:04X}")
            if letter is None:
                unresolved = True
                decoded.append(character)
            else:
                decoded.append(letter)
        else:
            decoded.append(character)
    result = "".join(decoded).strip()
    return (None if unresolved else result), unresolved


def parse_page(html_text, glyph_maps):
    warnings = []
    venue_match = re.search(
        r'<a\b(?=[^>]*\bclass="[^"]*\blocation\b)'
        r'(?=[^>]*\bhref="https://www\.google\.de/maps)[^>]*>(.*?)</a>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    venue = strip_tags(venue_match.group(1)) if venue_match else None
    if not venue:
        warnings.append("venue was not present on the match page")

    match_row = re.search(
        r'<li\b[^>]*class="[^"]*\brow\b[^"]*"[^>]*>\s*'
        r"<span>\s*Spiel:\s*</span>\s*<span>(.*?)</span>",
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    match_number = None
    matchday = None
    if match_row:
        text = strip_tags(match_row.group(1))
        details = re.match(r"(\d+)\s*/\s*(.+)", text)
        if details:
            match_number = details.group(1).strip()
            matchday = details.group(2).strip()
    if not match_number:
        warnings.append("match number and matchday were not present on the match page")

    halftime_match = re.search(
        r'<span\b[^>]*class="[^"]*\bhalf-result\b[^"]*"[^>]*>\s*\[(.*?)\]</span>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    halftime_score = (
        re.sub(r"\s+", " ", strip_tags(halftime_match.group(1))).strip()
        if halftime_match
        else None
    )

    referee_match = re.search(
        r'<li\b[^>]*class="[^"]*\brow\b[^"]*"[^>]*>\s*'
        r"<span>\s*Schiedsrichter:\s*</span>\s*"
        r'<span\b[^>]*data-obfuscation="([^"]+)"[^>]*>(.*?)</span>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    referee = None
    if referee_match:
        referee, unresolved = decode_obfuscated(
            referee_match.group(1), referee_match.group(2), glyph_maps
        )
        if unresolved:
            warnings.append(
                f"referee name could not be fully decoded (font {referee_match.group(1)})"
            )
    else:
        warnings.append("referee was not present on the match page")

    return {
        "venue": venue,
        "matchday": matchday,
        "match_number": match_number,
        "halftime_score": halftime_score,
        "referee": referee,
    }, warnings


def parse_minute(row_html):
    match = re.search(
        r'<div\b[^>]*class="[^"]*\bvalign-inner\b[^"]*"[^>]*>(.*?)</div>',
        row_html,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    text = strip_tags(match.group(1))
    minute = re.search(r"(\d+)(?:\s*\+\s*(\d+))?", text)
    if not minute:
        return None
    base = int(minute.group(1))
    added = int(minute.group(2) or 0)
    return base + added


def classify_event(row_html):
    lowered = row_html.lower()
    if "icon-substitute" in lowered:
        return "substitute"
    if "yellow-red-card" in lowered or "red-yellow-card" in lowered:
        return "yellow-red-card"
    if "red-card" in lowered:
        return "red-card"
    if "yellow-card" in lowered:
        return "yellow-card"
    if "score-left" in lowered and "score-right" in lowered:
        return "goal"
    return "unknown"


def parse_course(course_html, player_names):
    warnings = []
    events = []
    goals = {"home": [], "away": []}
    row_matches = list(
        re.finditer(
            r'<div\b[^>]*class="([^"]*\brow-event\b[^"]*)"[^>]*>',
            course_html,
            re.IGNORECASE,
        )
    )
    for index, row_match in enumerate(row_matches):
        end = row_matches[index + 1].start() if index + 1 < len(row_matches) else len(course_html)
        row_html = course_html[row_match.start() : end]
        classes = row_match.group(1).split()
        side = "home" if "event-left" in classes else "away" if "event-right" in classes else None
        event_type = classify_event(row_html)
        minute = parse_minute(row_html)
        if side is None:
            warnings.append("an event row had no recognized side")
            continue
        if minute is None:
            warnings.append(f"{event_type} event had no parseable minute")
        if event_type == "unknown":
            warnings.append(f"event at minute {minute} had an unrecognized type")
        events.append({"minute": minute, "type": event_type, "side": side})

        if event_type == "goal":
            player_ids = re.findall(
                r"/spielerprofil/-/(?:userid|player-id)/([^/?#\"']+)",
                row_html,
                re.IGNORECASE,
            )
            scorer = next(
                (player_names[player_id] for player_id in player_ids if player_id in player_names),
                None,
            )
            if scorer:
                goals[side].append({"minute": minute, "player": scorer})
            else:
                warnings.append(f"goal scorer at minute {minute} was not in the local player list")

    return goals, events, warnings


def write_progress(completed, total, match_id, status):
    if not total:
        return
    width = 24
    percent = int(completed * 100 / total)
    filled = int(width * completed / total)
    bar = "#" * filled + "-" * (width - filled)
    line = (
        f"Match details [{bar}] {percent:3d}% "
        f"({completed}/{total}) {match_id}: {status}"
    )
    sys.stdout.write("\r" + line + " " * max(0, 112 - len(line)))
    if completed == total:
        sys.stdout.write("\n")
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(
        description="Fetch match details for one league from public FUSSBALL.DE pages."
    )
    parser.add_argument("--league-root", type=Path, required=True)
    parser.add_argument("--matches-file", type=Path, required=True)
    parser.add_argument("--competition", required=True)
    parser.add_argument("--glyph-map", type=Path, required=True)
    parser.add_argument("--match-ids-file", type=Path)
    parser.add_argument("--players-file", type=Path)
    parser.add_argument("--output-file", type=Path)
    parser.add_argument("--errors-file", type=Path)
    parser.add_argument("--match-id", help="Fetch one match ID for a quick validation.")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep successful prior results and skip fixtures whose details have not changed.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and report the match count without making network requests.",
    )
    args = parser.parse_args()

    data_dir = args.league_root / "lineup-results"
    match_ids_path = args.match_ids_file or data_dir / "matchids.txt"
    players_path = args.players_file or data_dir / "players.csv"
    output_path = args.output_file or data_dir / "all-match-details.json"
    errors_path = args.errors_file or data_dir / "match-details-errors.json"

    source = load_json(args.matches_file)
    source_data = source.get("data", {}) if isinstance(source, dict) else {}
    source_matches = source_data.get("matches") if isinstance(source_data, dict) else None
    if source_matches is None and isinstance(source, list):
        source_matches = source
    if not isinstance(source_matches, list):
        raise ValueError(f"{args.matches_file} must contain a list of match fixtures")
    matches = {
        str(match["id"]): match
        for match in source_matches
        if isinstance(match, dict) and match.get("id")
    }
    if not matches:
        raise ValueError(f"No match fixtures with IDs were found in {args.matches_file}")

    with match_ids_path.open("r", encoding="utf-8-sig") as file:
        match_ids = [line.strip() for line in file if line.strip()]
    if len(match_ids) != len(set(match_ids)):
        raise ValueError(f"{match_ids_path} contains duplicate IDs")
    output_order = list(match_ids)
    unknown_ids = [match_id for match_id in match_ids if match_id not in matches]
    if unknown_ids:
        raise ValueError(
            f"IDs missing from {args.matches_file}: {', '.join(unknown_ids[:5])}"
        )
    if args.match_id:
        if args.match_id not in match_ids:
            raise ValueError(f"Match ID is not in {match_ids_path}: {args.match_id}")
        match_ids = [args.match_id]

    player_names = build_player_names(players_path)
    glyph_maps = load_json(args.glyph_map)
    if args.dry_run:
        print(
            f"Validated {len(match_ids)} match IDs for {args.competition}; "
            f"fixtures={len(matches)}, player IDs={len(player_names)}."
        )
        return 0

    results_by_id = load_previous_results(output_path) if args.resume or args.match_id else {}
    errors_by_id = load_previous_errors(errors_path) if args.resume or args.match_id else {}
    fixture_source = source_data.get("competition_id")
    for index, match_id in enumerate(match_ids, start=1):
        write_progress(index - 1, len(match_ids), match_id, "processing")
        match = matches[match_id]
        previous = results_by_id.get(match_id)
        previous_data = previous.get("data", {}) if previous else {}
        if (
            previous
            and args.resume
            and fixture_signature(previous_data) == fixture_signature(match)
        ):
            write_progress(index, len(match_ids), match_id, "unchanged; skipped")
            continue

        try:
            page_html = fetch_text(match["url"], "https://www.fussball.de/")
            page_details, page_warnings = parse_page(page_html, glyph_maps)
            course_url = (
                "https://www.fussball.de/ajax.match.course/-/mode/PAGE/spiel/"
                + match_id
            )
            course_html = fetch_text(course_url, match["url"])
            goals, events, course_warnings = parse_course(course_html, player_names)
        except RuntimeError as error:
            errors_by_id[match_id] = {"id": match_id, "error": str(error)}
            print(f"[{index}/{len(match_ids)}] {match_id}: ERROR: {error}", file=sys.stderr)
            ordered_results = [
                results_by_id[item] for item in output_order if item in results_by_id
            ]
            write_json_atomic(output_path, ordered_results)
            write_json_atomic(errors_path, list(errors_by_id.values()))
            write_progress(index, len(match_ids), match_id, "request failed")
            continue

        data = {
            "id": match_id,
            "url": match["url"],
            "competition_id": fixture_source,
            "competition": args.competition,
            "date": match.get("date"),
            "time": match.get("time"),
            "venue": page_details["venue"],
            "matchday": page_details["matchday"],
            "match_number": page_details["match_number"],
            "home": match["home"],
            "away": match["away"],
            "home_score": match.get("home_score"),
            "away_score": match.get("away_score"),
            "halftime_score": page_details["halftime_score"],
            "status": match.get("status"),
            "referee": page_details["referee"],
            "home_goals": goals["home"],
            "away_goals": goals["away"],
            "events": events,
        }
        results_by_id[match_id] = {"code": 200, "msg": "OK", "data": data}
        warnings = page_warnings + course_warnings
        if warnings:
            errors_by_id[match_id] = {"id": match_id, "warnings": warnings}
        else:
            errors_by_id.pop(match_id, None)

        ordered_results = [
            results_by_id[item] for item in output_order if item in results_by_id
        ]
        write_json_atomic(output_path, ordered_results)
        write_json_atomic(errors_path, list(errors_by_id.values()))
        write_progress(
            index,
            len(match_ids),
            match_id,
            f"{len(events)} events, {len(warnings)} warnings",
        )

    ordered_results = [
        results_by_id[item] for item in output_order if item in results_by_id
    ]
    write_json_atomic(output_path, ordered_results)
    write_json_atomic(errors_path, list(errors_by_id.values()))
    print(
        f"Finished: {len(ordered_results)} matches saved to {output_path}; "
        f"{len(errors_by_id)} matches have request errors or parse warnings."
    )
    return 1 if any("error" in item for item in errors_by_id.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
