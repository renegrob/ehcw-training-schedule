"""
Fills the days around the Wochenplan from a team's combined game schedule
(see game_schedule.py - SIHF, or the season Spielplan PDF as fallback).

The Wochenplan's own game events get their SIHF details elsewhere
(game_details.py); this module only adds events for days that have no
Wochenplan game:

  * A game on a date **beyond** the downloaded Wochenplan window has no
    Wochenplan counterpart yet, so it becomes a tentative ("provisional") game
    entry - superseded the moment that week's Wochenplan appears (the
    Wochenplan game then takes over under its own UID, and this one is
    reconciled away). Games SIHF lists as cancelled are skipped.

  * A game whose week **is** covered by a Wochenplan, but which has no game in
    it that day:
      - from SIHF, not cancelled: created as a game, noted "Nicht im
        Wochenplan" (SIHF decides whether a game takes place);
      - from the Spielplan PDF: probably cancelled or moved, surfaced as a loud
        all-day marker so a human notices - never silently created.
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

from extract_events import (
    DEFAULT_AWAY_LABEL,
    DEFAULT_HOME_LABEL,
    DEFAULT_TRANSPORT_ICONS,
    OUTDOOR_PLACE,
    TYPE_MAP,
    Event,
    _make_event,
)
from parse_plan import WEEKDAYS, parse_week
from scheduled_game import CANCELLED, SIHF, ScheduledGame

# Tomato - the loud colour the sync also uses for error markers.
MARKER_COLOR_ID = "11"

def covered_dates(pdfs: list[Path]) -> set[date]:
    """Every calendar day the downloaded Wochenplans cover (whole weeks)."""
    dates: set[date] = set()
    for pdf in pdfs:
        try:
            for d in parse_week(pdf).dates:
                if d:
                    dates.add(d)
        except Exception:
            continue  # a broken week just narrows coverage; not fatal here
    return dates


def _town(place: str) -> str:
    """Drop a trailing 2-letter canton code: "Rapperswil SG" -> "Rapperswil"."""
    parts = place.rsplit(" ", 1)
    if len(parts) == 2 and len(parts[1]) == 2 and parts[1].isupper():
        return parts[0]
    return place


def game_identity(team_slug: str, g: ScheduledGame) -> str | None:
    """The calendar identity of a SIHF game (None for a PDF game): SIHF is
    the primary source for games, so its game id keys the event."""
    return f"SIHF/{team_slug}/{g.game_id}" if g.source == SIHF else None


def _game_event(
    source: str, team: str, config: dict, g: ScheduledGame, extra_notes: tuple[str, ...] = ()
) -> Event:
    game_fmt = config.get(
        "game_summary_format", config.get("summary_format", "{type} {place} {time}")
    )
    # Mirror the Wochenplan: away games show the venue town, home games none
    # (or the outdoor rink).
    if g.is_home:
        place = OUTDOOR_PLACE if g.is_outdoor else ""
    else:
        place = _town(g.place)
    venue = ", ".join(p for p in (g.rink, g.place) if p)
    notes = [f"Gegner: {g.opponent}"]
    if venue:
        notes.append(f"Ort: {venue}")
    if g.round:
        notes.append(f"Spielrunde {g.round}")
    notes.extend(extra_notes)
    notes.append("Quelle: SIHF" if g.source == SIHF else "Provisorisch (aus Spielplan)")
    event = _make_event(
        source,
        WEEKDAYS[g.date.weekday()],
        g.date,
        g.game_type,
        TYPE_MAP.get(g.game_type, g.game_type),
        place,
        g.opponent,
        g.time,
        None,  # only a start time is known; _make_event assumes a duration
        "",
        "",
        game_fmt,
        team,
        notes,
        is_game=True,
        is_home=g.is_home,
        home_label=config.get("home_label", DEFAULT_HOME_LABEL),
        away_label=config.get("away_label", DEFAULT_AWAY_LABEL),
        transport_icons=config.get("transport_icons", DEFAULT_TRANSPORT_ICONS),
        myice_replaceable=True,
    )
    return replace(event, identity=game_identity(team.replace(" ", "-"), g))


def _cancellation_marker(source: str, g: ScheduledGame) -> Event:
    """A loud, all-day heads-up that a Spielplan game is missing from the
    Wochenplan covering its week - probably cancelled or moved."""
    return Event(
        source=source,
        day_date=g.date,
        weekday=WEEKDAYS[g.date.weekday()],
        type="ABSAGE?",
        type_full="Mögliche Absage",
        place="",
        opponent=g.opponent,
        time_start=None,
        time_end=None,
        garderobe="",
        transport="",
        summary=f"⚠️ Spiel evtl. abgesagt: {g.game_type} vs {g.opponent} "
        f"({g.time or '?'})",
        all_day=True,
        is_game=False,
        is_home=False,
        is_error=False,
        # A marker is a confirmed alert, never replaced by a myice booking.
        myice_replaceable=False,
        color_id=MARKER_COLOR_ID,
        notes=[
            f"Laut Spielplan Spiel am {g.date.isoformat()} gegen {g.opponent} "
            f"({g.time or '?'}), aber nicht im Wochenplan dieser Woche - "
            f"evtl. abgesagt oder verschoben.",
            "Quelle: Spielplan",
        ],
    )


def schedule_supplement(
    config: dict,
    games: list[ScheduledGame],
    wp_events: list[Event],
    covered: set[date],
    today: date,
) -> tuple[list[Event], dict]:
    """Extra events for one team's days without a Wochenplan game. Returns
    (events, stats).

    `covered` is the set of days the Wochenplans cover; `wp_events` are that
    team's already-extracted Wochenplan events (only their game days matter).
    `today` gates covered-week additions so past games are left alone."""
    team = config["team"]
    team_slug = team.replace(" ", "-")
    real_games = [e for e in wp_events if e.is_game and not e.is_error]
    wp_game_dates = {e.day_date for e in real_games}
    # SIHF games game_details already merged with a Wochenplan game.
    merged = {e.identity for e in real_games if e.identity}

    events: list[Event] = []
    future = cancelled = covered_skip = sihf_added = 0
    for g in games:
        # A SIHF game is in the Wochenplan only if game_details matched it (a
        # second game that day is not); a PDF game whenever that day has one.
        in_wochenplan = (
            game_identity(team_slug, g) in merged if g.source == SIHF
            else g.date in wp_game_dates
        )
        if in_wochenplan:
            covered_skip += 1
            continue
        source = f"{SIHF if g.source == SIHF else 'Spielplan'}/{team_slug}"
        if g.source == SIHF and g.status == CANCELLED:
            continue  # called off - nothing to show
        if g.date not in covered:
            events.append(_game_event(source, team, config, g))
            future += 1
        elif g.date < today:
            covered_skip += 1  # past & gone: nothing to do
        elif g.source == SIHF:
            events.append(_game_event(source, team, config, g, ("Nicht im Wochenplan",)))
            sihf_added += 1
        else:
            # Its week is covered but the game isn't in it -> probable cancel.
            events.append(_cancellation_marker(source, g))
            cancelled += 1

    return events, {
        "spielplan_future": future,
        "spielplan_cancelled": cancelled,
        "spielplan_covered": covered_skip,
        "sihf_added": sihf_added,
    }
