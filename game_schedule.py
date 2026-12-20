"""
Builds one team's game schedule from the configured sources.

Two readers each turn one source into ScheduledGames: the SIHF game center
(sihf_schedule.py) and the season Spielplan PDF (parse_spielplan.py). This
module decides which of them to use and combines the result:

  * SIHF configured and readable -> its games are the schedule. The PDF is a
    season-start snapshot whose extra games are games that were moved since,
    so it is not mixed in.
  * SIHF not configured, or it failed -> the PDF, per the team's
    spielplan_mode (IGNORE / OPTIONAL / REQUIRE), as before SIHF existed.

Never raises: a failing source becomes a visible error marker and the other
source still contributes.
"""

from pathlib import Path

from extract_events import Event, _error_event
from fetch_plans import DOWNLOAD_DIR
from parse_spielplan import DEFAULT_CLUB_NAME, parse_spielplan
from scheduled_game import CANCELLED, SIHF, SPIELPLAN, ScheduledGame
from sihf_schedule import fetch_sihf_csv, parse_sihf_csv

# Per-team Spielplan PDF policy (config "spielplan_mode"):
#   IGNORE   - never use the Spielplan PDF
#   OPTIONAL - use it if found, no-op if the team has none (default)
#   REQUIRE  - a missing Spielplan is an error (a loud marker), not silence
IGNORE, OPTIONAL, REQUIRE = "IGNORE", "OPTIONAL", "REQUIRE"
_MODES = {IGNORE, OPTIONAL, REQUIRE}
DEFAULT_MODE = OPTIONAL


def find_spielplan(
    team: str, config: dict, download_dir: Path = DOWNLOAD_DIR
) -> Path | None:
    """The Spielplan PDF for a team: an explicit config `spielplan` path wins,
    otherwise a downloads/ file whose name contains the team label. Returns None
    when the team has no Spielplan."""
    explicit = config.get("spielplan")
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for path in sorted(download_dir.glob("Spielplan*.pdf")):
        if team.lower() in path.stem.lower():
            return path
    return None


def _drop_cancelled_duplicates(games: list[ScheduledGame]) -> list[ScheduledGame]:
    """A rescheduled game can be listed twice on one day, once cancelled; keep
    only the live row then."""
    live_dates = {g.date for g in games if g.status != CANCELLED}
    return [g for g in games if g.status != CANCELLED or g.date not in live_dates]


def _sihf_games(text: str, club: str) -> list[ScheduledGame]:
    return _drop_cancelled_duplicates(parse_sihf_csv(text, club))


def _fetch(config: dict, fetch) -> str:
    sihf = config["sihf"]
    return fetch(int(sihf["team_id"]), int(sihf["league_id"]), int(sihf["region_id"]))


def _pdf_games(
    config: dict, club: str, team_slug: str, download_dir: Path
) -> tuple[list[ScheduledGame], list[Event], dict]:
    team = config["team"]
    mode = str(config.get("spielplan_mode", DEFAULT_MODE)).upper()
    if mode == IGNORE:
        return [], [], {"spielplan": None, "spielplan_mode": IGNORE}
    if mode not in _MODES:
        allowed = ", ".join(sorted(_MODES))
        return [], [
            _error_event(
                f"?/{team_slug}", None,
                f"Ungültiger spielplan_mode {mode!r} (erlaubt: {allowed})",
            )
        ], {"spielplan": None, "spielplan_mode": mode, "error": "invalid mode"}

    path = find_spielplan(team, config, download_dir)
    if path is None:
        stats = {"spielplan": None, "spielplan_mode": mode}
        if mode == REQUIRE:
            return [], [
                _error_event(
                    f"Spielplan?/{team_slug}", None,
                    f"Spielplan für Team {team!r} erforderlich, aber nicht gefunden",
                )
            ], {**stats, "error": "missing"}
        return [], [], stats

    try:
        plan = parse_spielplan(path, club_name=club)
    except Exception as exc:
        return [], [
            _error_event(f"{path.name}/{team_slug}", None, f"Spielplan nicht lesbar: {exc}")
        ], {"spielplan": path.name, "spielplan_mode": mode, "error": str(exc)}
    return plan.games, [], {"spielplan": path.name, "spielplan_mode": mode}


def build_schedule(
    config: dict, download_dir: Path = DOWNLOAD_DIR, fetch=fetch_sihf_csv,
    cache: dict | None = None,
) -> tuple[list[ScheduledGame], list[Event], dict]:
    """(games, error markers, stats) for one team. Never raises.

    `cache` ({team: last good SIHF CSV}, kept in the sync state) is updated on
    every successful read and used when SIHF fails, so a SIHF outage shows a
    marker but changes nothing else on the calendar. Only without a cached
    copy does the Spielplan PDF step in."""
    team = config["team"]
    team_slug = team.replace(" ", "-")
    club = config.get("club_name", DEFAULT_CLUB_NAME)
    markers: list[Event] = []
    stats: dict = {}

    if config.get("sihf"):
        sihf_stats = {
            "schedule_source": SIHF,
            "spielplan": None,
            "spielplan_mode": str(config.get("spielplan_mode", DEFAULT_MODE)).upper(),
        }
        try:
            text = _fetch(config, fetch)
            games = _sihf_games(text, club)
            if cache is not None:
                cache[team] = text
            return games, [], {**sihf_stats, "sihf_games": len(games)}
        except Exception as exc:
            stats["sihf_error"] = str(exc)
            cached = (cache or {}).get(team)
            if cached:
                try:
                    games = _sihf_games(cached, club)
                    marker = _error_event(
                        f"SIHF/{team_slug}", None,
                        f"SIHF-Spielplan nicht lesbar ({exc}) - zuletzt gespeicherte "
                        f"SIHF-Daten verwendet",
                    )
                    return games, [marker], {
                        **sihf_stats, **stats, "sihf_games": len(games), "sihf_cached": True,
                    }
                except Exception:
                    pass  # a broken cache entry: fall through to the PDF
            markers.append(
                _error_event(f"SIHF/{team_slug}", None, f"SIHF-Spielplan nicht lesbar: {exc}")
            )

    games, pdf_markers, pdf_stats = _pdf_games(config, club, team_slug, download_dir)
    stats.update(pdf_stats)
    stats["schedule_source"] = SPIELPLAN if games else None
    return games, markers + pdf_markers, stats
