import argparse
from datetime import datetime
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin


TEAM_ID = "02I8LDHEA8000000VS5489B2VSVC88K8"
TEAM_NAME = "SG Kinzenbach II"
TEAM_URL = (
    "https://www.fussball.de/mannschaft/sg-kinzenbach-ii-sg-kinzenbach-hessen/"
    "-/saison/{season}/team-id/{team_id}"
)
COMPETITION_NAME = "KLB Gießen Gr.1"
MATCHPLAN_PAGE_SIZE = 100
REQUEST_DELAY_SECONDS = 0.5
_last_request_at = None


def fetch_text(url, referer):
    global _last_request_at
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
            ),
            "Referer": referer,
            "Accept": "application/json,text/html,*/*",
        },
    )
    last_error = None
    for attempt in range(4):
        if _last_request_at is not None:
            time.sleep(REQUEST_DELAY_SECONDS if attempt == 0 else 2**attempt)
        _last_request_at = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code not in {429, 500, 502, 503, 504} or attempt == 3:
                break
        except (urllib.error.URLError, TimeoutError) as error:
            last_error = error
            if attempt == 3:
                break
    raise RuntimeError(f"Request failed for {url}: {last_error}") from last_error


def strip_tags(fragment):
    text = re.sub(r"<[^>]*>", " ", fragment)
    text = html.unescape(text).replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def normalized_label(value):
    return re.sub(r"[\W_]+", "", value.casefold(), flags=re.UNICODE)


def page_metadata(page_html, team_id, season, competition_name):
    if team_id not in page_html:
        raise ValueError(f"Team page does not contain expected team ID {team_id}")

    section = re.search(
        r'(?is)<section\b(?=[^>]*\bid="team-competitions")[^>]*>(.*?)</section>',
        page_html,
    )
    if not section:
        raise ValueError("Team page does not contain the current competitions section")

    wanted_competition = normalized_label(competition_name)
    competition_id = None
    for anchor in re.finditer(
        r'(?is)<a\b(?P<attrs>[^>]*)>(?P<text>.*?)</a>',
        section.group(1),
    ):
        label = strip_tags(anchor.group("text"))
        if normalized_label(label) != wanted_competition:
            continue
        href = re.search(r'\bhref="([^"]+)"', anchor.group("attrs"), re.IGNORECASE)
        match = re.search(r"/staffel/([A-Za-z0-9-]+)", href.group(1)) if href else None
        if match:
            competition_id = match.group(1)
            break
    if not competition_id:
        raise ValueError(
            f"Team page has no {competition_name!r} competition link for season {season}"
        )

    resource = re.search(
        r'(?is)<a\b[^>]*data-ajax-resource="([^"]*ajax\.team\.matchplan/[^"]*)"',
        page_html,
    )
    if not resource:
        raise ValueError("Team page does not expose its official match-plan page")
    matchplan_page_url = urljoin(
        "https://www.fussball.de/", html.unescape(resource.group(1))
    )
    matchplan_team = re.search(r"/team-id/([A-Za-z0-9]+)", matchplan_page_url)
    if not matchplan_team or matchplan_team.group(1) != team_id:
        raise ValueError("Team page match-plan resource has an unexpected team ID")

    if not re.fullmatch(r"\d{4}", season):
        raise ValueError(f"Invalid season code: {season!r}")
    start_year = 2000 + int(season[:2])
    end_year = 2000 + int(season[2:])
    season_start = f"{start_year:04d}-07-01"
    season_end = f"{end_year:04d}-06-30"

    return {
        "competition_id": competition_id,
        "matchplan_page_url": matchplan_page_url,
        "referer": TEAM_URL.format(season=season, team_id=team_id),
        "season_start": season_start,
        "season_end": season_end,
    }


def loadmore_resource(matchplan_html, team_id):
    resource = re.search(
        r'(?is)<form\b[^>]*data-ajax-resource="([^"]*ajax\.team\.matchplan\.loadmore[^"]*)"',
        matchplan_html,
    )
    if not resource:
        raise ValueError("Official match-plan page does not expose its pagination resource")
    url = urljoin("https://www.fussball.de/", html.unescape(resource.group(1)))
    club = re.search(r"/id/([A-Za-z0-9]+)/match-type/", url)
    matchplan_team = re.search(r"/team-id/([A-Za-z0-9]+)", url)
    if not club or not matchplan_team or matchplan_team.group(1) != team_id:
        raise ValueError("Match-plan pagination resource has an unexpected team or club ID")
    return url


def paginated_matchplan_url(base_url, season_start, season_end, offset):
    url = base_url
    for name, value in (
        ("datum-von", season_start),
        ("datum-bis", season_end),
    ):
        pattern = rf"/{name}/[^/]+"
        if not re.search(pattern, url):
            raise ValueError(f"Match-plan URL is missing {name}")
        url = re.sub(pattern, f"/{name}/{value}", url, count=1)

    if "/max/" in url:
        url = re.sub(r"/max/\d+", f"/max/{MATCHPLAN_PAGE_SIZE}", url, count=1)
    else:
        url = url.replace("/mime-type/", f"/max/{MATCHPLAN_PAGE_SIZE}/mime-type/", 1)

    if "/offset/" in url:
        url = re.sub(r"/offset/\d+", f"/offset/{offset}", url, count=1)
    else:
        url = url.replace("/show-venues/", f"/offset/{offset}/show-venues/", 1)
    return url


def cell_html(row_html, class_name):
    for match in re.finditer(
        r'(?is)<td\b(?P<attrs>[^>]*)>(?P<content>.*?)</td>',
        row_html,
    ):
        attrs = match.group("attrs")
        classes = re.search(r'\bclass="([^"]*)"', attrs, re.IGNORECASE)
        if classes and class_name in classes.group(1).split():
            return match.group("content")
    return ""


def fixture_links(row_html):
    links = []
    for anchor in re.finditer(
        r'(?is)<a\b(?P<attrs>[^>]*)>(?P<content>.*?)</a>',
        row_html,
    ):
        attrs = anchor.group("attrs")
        href = re.search(r'\bhref="([^"]+)"', attrs, re.IGNORECASE)
        classes = re.search(r'\bclass="([^"]*)"', attrs, re.IGNORECASE)
        if not href or not classes or "club-wrapper" not in classes.group(1).split():
            continue
        team_id = re.search(r"/team-id/([A-Za-z0-9]+)", href.group(1))
        if not team_id:
            continue
        links.append(
            {
                "team_id": team_id.group(1),
                "name": strip_tags(anchor.group("content")),
                "url": html.unescape(href.group(1)),
            }
        )
    return links


def parse_fixture_date(date_cell, fallback_text=""):
    text = strip_tags(date_cell)
    date_match = re.search(r"\b(\d{2}\.\d{2}\.\d{2,4})\b", text)
    if not date_match:
        date_match = re.search(r"\b(\d{2}\.\d{2}\.\d{2,4})\b", fallback_text)
    if not date_match:
        raise ValueError(f"Could not read fixture date from {text!r}")
    date_format = "%d.%m.%Y" if len(date_match.group(1).rsplit(".", 1)[-1]) == 4 else "%d.%m.%y"
    date_value = datetime.strptime(date_match.group(1), date_format).date()
    time_match = re.search(r"\b(\d{1,2}:\d{2})\b", text)
    if not time_match:
        time_match = re.search(r"\b(\d{1,2}:\d{2})\b", fallback_text)
    return date_value.isoformat(), time_match.group(1) if time_match else ""


def parse_score_cell(score_cell, glyph_maps):
    scores = {}
    for side in ("left", "right"):
        span = re.search(
            rf'(?is)<span\b(?P<attrs>[^>]*)\bclass="[^"]*\bscore-{side}\b[^"]*"[^>]*>'
            rf"(?P<content>.*?)</span>",
            score_cell,
        )
        if not span:
            scores[side] = None
            continue
        font = re.search(r'\bdata-obfuscation="([^"]+)"', span.group("attrs"))
        mapping = glyph_maps.get(font.group(1), {}) if font else {}
        encoded = strip_tags(span.group("content"))
        decoded = "".join(
            mapping.get(f"{ord(character):04X}", character)
            if 0xE000 <= ord(character) <= 0xF8FF
            else character
            for character in encoded
        )
        scores[side] = int(decoded) if re.fullmatch(r"\d+", decoded) else None
    return scores["left"], scores["right"]


def parse_matchplan(matchplan_html, team_id, glyph_maps=None):
    glyph_maps = glyph_maps or {}
    current_competition = ""
    current_date_context = ""
    league_label = normalized_label("Kreisliga B")
    matches = {}

    for row_match in re.finditer(r"(?is)<tr\b[^>]*>.*?</tr>", matchplan_html):
        row_html = row_match.group(0)
        row_opening = re.match(r"(?is)<tr\b([^>]*)>", row_html)
        row_classes = re.search(r'\bclass="([^"]*)"', row_opening.group(1)) if row_opening else None
        classes = row_classes.group(1).split() if row_classes else []

        if "row-headline" in classes:
            current_date_context = strip_tags(row_html)
            continue
        if "row-competition" in classes:
            current_competition = strip_tags(cell_html(row_html, "column-team"))
            continue
        if (
            "load-more" in classes
            or normalized_label(current_competition) != league_label
        ):
            continue

        match_href = None
        match_id = None
        for anchor in re.finditer(
            r'(?is)<a\b(?P<attrs>[^>]*)>(?P<content>.*?)</a>',
            row_html,
        ):
            href = re.search(r'\bhref="([^"]+)"', anchor.group("attrs"), re.IGNORECASE)
            if not href:
                continue
            match = re.search(r"/-/spiel/([A-Za-z0-9]+)(?:[?#\"']|$)", href.group(1))
            if match:
                match_href = html.unescape(href.group(1))
                match_id = match.group(1)
                break
        if not match_id:
            continue

        teams = fixture_links(row_html)
        if len(teams) < 2 or team_id not in {team["team_id"] for team in teams}:
            continue

        date_value, time_value = parse_fixture_date(
            cell_html(row_html, "column-date"),
            current_date_context,
        )
        score_cell = cell_html(row_html, "column-score")
        status_text = strip_tags(score_cell).casefold()
        if any(term in status_text for term in ("abgesagt", "annulliert", "abgebrochen")):
            status = "abandoned"
        elif "icon-verified" in score_cell:
            status = "finished"
        else:
            status = "scheduled"
        home_score, away_score = parse_score_cell(score_cell, glyph_maps)

        matches[match_id] = {
            "id": match_id,
            "url": match_href,
            "date": date_value,
            "time": time_value,
            "match_number": None,
            "home": teams[0],
            "away": teams[1],
            "home_score": home_score,
            "away_score": away_score,
            "status": status,
        }

    return sorted(matches.values(), key=lambda match: (match["date"], match["id"]))


def discover_fixtures(
    team_url,
    team_id,
    season,
    competition_name=COMPETITION_NAME,
    fetcher=fetch_text,
    glyph_maps=None,
):
    team_page = fetcher(team_url, "https://www.fussball.de/")
    metadata = page_metadata(team_page, team_id, season, competition_name)
    matchplan_page = fetcher(metadata["matchplan_page_url"], metadata["referer"])
    matchplan_url = loadmore_resource(matchplan_page, team_id)
    all_matches = {}
    offset = 0

    for _ in range(100):
        page_url = paginated_matchplan_url(
            matchplan_url,
            metadata["season_start"],
            metadata["season_end"],
            offset,
        )
        response_text = fetcher(page_url, metadata["referer"])
        try:
            response = json.loads(response_text)
        except json.JSONDecodeError as error:
            raise ValueError(f"Match-plan response was not valid JSON: {error}") from error
        if response.get("success") is not True or not isinstance(response.get("html"), str):
            raise ValueError("The official match-plan response did not contain fixture HTML")

        page_matches = parse_matchplan(
            response["html"],
            team_id,
            glyph_maps,
        )
        for match in page_matches:
            all_matches[match["id"]] = match

        has_more = bool(re.search(r'(?is)<tr\b[^>]*class="[^"]*\bload-more\b', response["html"]))
        if not has_more:
            break
        offset += MATCHPLAN_PAGE_SIZE
    else:
        raise ValueError("Stopped after 100 match-plan pages; pagination did not end")

    finished = [match for match in all_matches.values() if match["status"] == "finished"]
    finished.sort(key=lambda match: (match["date"], match["id"]))
    if not finished:
        raise ValueError("No verified completed KLB fixtures were discovered")
    return metadata["competition_id"], finished


def write_outputs(league_root, competition_id, matches, dry_run=False):
    data_dir = league_root / "lineup-results"
    matches_path = data_dir / "matches.json"
    match_ids_path = data_dir / "matchids.txt"
    match_ids = [match["id"] for match in matches]
    if len(match_ids) != len(set(match_ids)):
        raise ValueError("Discovered match list contains duplicate IDs")

    payload = {
        "code": 200,
        "msg": "OK",
        "data": {
            "competition_id": competition_id,
            "count": len(matches),
            "matches": matches,
        },
    }
    if dry_run:
        print(
            f"Discovered {len(matches)} verified KLB fixtures for {TEAM_NAME}; "
            "no files were written."
        )
        return

    data_dir.mkdir(parents=True, exist_ok=True)
    matches_temp = matches_path.with_suffix(matches_path.suffix + ".tmp")
    ids_temp = match_ids_path.with_suffix(match_ids_path.suffix + ".tmp")
    try:
        with matches_temp.open("w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.write("\n")
        with ids_temp.open("w", encoding="utf-8") as file:
            file.write("\n".join(match_ids) + "\n")
        matches_temp.replace(matches_path)
        ids_temp.replace(match_ids_path)
    finally:
        if matches_temp.exists():
            matches_temp.unlink()
        if ids_temp.exists():
            ids_temp.unlink()
    print(f"Saved {len(matches)} verified KLB fixtures to {matches_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Discover Kinzenbach's verified KLB Gießen fixtures from FUSSBALL.DE."
    )
    parser.add_argument("--league-root", type=Path, required=True)
    parser.add_argument("--glyph-map", type=Path)
    parser.add_argument("--team-id", default=TEAM_ID)
    parser.add_argument("--competition", default=COMPETITION_NAME)
    parser.add_argument("--season", default="2627")
    parser.add_argument("--team-url")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and validate fixtures without writing local files.",
    )
    args = parser.parse_args()

    team_url = args.team_url or TEAM_URL.format(season=args.season, team_id=args.team_id)
    glyph_maps = {}
    if args.glyph_map:
        if not args.glyph_map.is_file():
            print(f"Glyph map not found: {args.glyph_map}", file=sys.stderr)
            return 1
        with args.glyph_map.open("r", encoding="utf-8-sig") as file:
            glyph_maps = json.load(file)
    try:
        competition_id, matches = discover_fixtures(
            team_url,
            args.team_id,
            args.season,
            args.competition,
            glyph_maps=glyph_maps,
        )
        write_outputs(args.league_root, competition_id, matches, args.dry_run)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"Fixture refresh failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
