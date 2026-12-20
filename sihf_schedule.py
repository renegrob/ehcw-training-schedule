"""
Reads a team's game schedule from the SIHF game center (www.sihf.ch).

The team page's "Export" button serves a CSV of every official game of that
team - league, Züri-Cup and exhibition - with home/away team, stadium and
status. This module only fetches that CSV and turns it into ScheduledGames;
combining it with other sources is game_schedule's job.

The endpoint is undocumented and may change, so both functions raise on
anything unexpected; the caller turns that into a visible error marker.
"""

import csv
import io
import re
from datetime import datetime

import requests

from parse_spielplan import DEFAULT_CLUB_NAME
from scheduled_game import (
    ABANDONED,
    CANCELLED,
    PLAYED,
    SCHEDULED,
    SIHF,
    ScheduledGame,
)

EXPORT_URL = (
    "https://www.sihf.ch/umbraco/GameCenter/Team/ExportSchedule"
    "?teamId={team_id}&leagueId={league_id}&regionId={region_id}"
    "&format=Csv&languageCode=de"
)
USER_AGENT = "ehcw-trainings-sync"
REQUIRED_COLUMNS = ("Datum", "Zeit", "Home", "Away", "Status", "Stadion", "Id", "Region", "Phase")

_STATUS = {"Abgesagt": CANCELLED, "Ende": PLAYED, "Abgebrochen": ABANDONED}
_POSTCODE_RE = re.compile(r"^\d{4}\s+")


def sihf_url(team_id: int, league_id: int, region_id: int) -> str:
    return EXPORT_URL.format(team_id=team_id, league_id=league_id, region_id=region_id)


def fetch_sihf_csv(team_id: int, league_id: int, region_id: int, timeout: int = 30) -> str:
    """The raw CSV text of one team's schedule. Raises RuntimeError on an HTTP
    error or a response that is not CSV (e.g. a maintenance page)."""
    url = sihf_url(team_id, league_id, region_id)
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} von SIHF")
    content_type = resp.headers.get("Content-Type", "")
    if "text/csv" not in content_type:
        raise RuntimeError(f"SIHF lieferte kein CSV ({content_type or 'kein Content-Type'})")
    # SIHF sends UTF-8 but no charset, which requests would decode as Latin-1.
    return resp.content.decode("utf-8-sig")


def _our_name(rows: list[dict], club_name: str) -> str | None:
    """The team this schedule belongs to: the one name on every row. None if
    that is ambiguous (then each row falls back to the club-name prefix)."""
    common: set[str] | None = None
    for row in rows:
        sides = {row["Home"].strip(), row["Away"].strip()}
        common = sides if common is None else common & sides
    if common and len(common) == 1:
        return next(iter(common))
    return None


def _split_stadium(stadium: str) -> tuple[str, str]:
    """"GLKB Arena Glarus, 8750 Glarus GL" -> ("GLKB Arena Glarus", "Glarus GL")."""
    rink, _, rest = stadium.partition(",")
    return rink.strip(), _POSTCODE_RE.sub("", rest.strip())


def _game_type(row: dict) -> str:
    if row["Region"].strip() == "Züri-Cup":
        return "ZC"
    if row["Phase"].strip() == "Exhibition Games":
        return "FS"
    return "MS"


def parse_sihf_csv(text: str, club_name: str = DEFAULT_CLUB_NAME) -> list[ScheduledGame]:
    """ScheduledGames from the SIHF CSV export. Raises ValueError when the text
    is not that CSV or lacks a required column. Rows where neither side is our
    team are skipped."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";")
    header = reader.fieldnames or []
    if "Datum" not in header:
        raise ValueError("Keine SIHF-CSV (Spalte 'Datum' fehlt)")
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"SIHF-CSV ohne Spalte(n): {', '.join(missing)}")

    rows = [r for r in reader if (r.get("Datum") or "").strip()]
    if not rows:
        # A wrong team id or a changed export; "no games" would delete every
        # SIHF-derived event, so this is a failure, not an empty schedule.
        raise ValueError("SIHF-CSV enthält keine Spiele")
    ours = _our_name(rows, club_name)
    club = club_name.lower()

    games: list[ScheduledGame] = []
    for row in rows:
        home, away = row["Home"].strip(), row["Away"].strip()
        if ours is not None:
            is_home = home == ours
            if not is_home and away != ours:
                continue
        else:
            is_home = home.lower().startswith(club)
            if not is_home and not away.lower().startswith(club):
                continue
        rink, place = _split_stadium(row["Stadion"])
        status_raw = row["Status"].strip()
        time = row["Zeit"].strip() or None
        games.append(ScheduledGame(
            game_id=row["Id"].strip(),
            date=datetime.strptime(row["Datum"].strip(), "%d.%m.%Y").date(),
            time=time,
            weekday=(row.get("Tag") or "").strip(),
            round=None,
            group=f"{row['Region'].strip()} {row['Phase'].strip()}".strip(),
            is_home=is_home,
            home_team=home,
            away_team=away,
            opponent=away if is_home else home,
            rink=rink,
            place=place,
            game_type=_game_type(row),
            source_name=SIHF,
            source=SIHF,
            status=_STATUS.get(status_raw, SCHEDULED),
            status_raw=status_raw,
            is_outdoor="aussenfeld" in rink.lower(),
        ))
    return games
