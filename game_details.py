"""
Merges the Wochenplan's game events into the SIHF games they stand for.

SIHF is the primary source for games: the Wochenplan's game rows are filled in
by hand, so home/away and the rink read from their layout are guesses. A
Wochenplan game that the SIHF game center also lists (same day, nearest start
time) becomes that SIHF game - keyed by its game id, with SIHF's type,
home/away, opponent, place and start time; a game SIHF lists as cancelled is
shown as cancelled. The Wochenplan only adds garderobe and transport. A
contradiction in the plan (start time, home/away) is noted in the description
("Wochenplan: 11:00").

The Spielplan PDF never changes a Wochenplan event.
"""

from dataclasses import replace

from extract_events import (
    DEFAULT_AWAY_LABEL,
    DEFAULT_HOME_LABEL,
    DEFAULT_TRANSPORT_ICONS,
    OUTDOOR_PLACE,
    TYPE_MAP,
    Event,
    _make_event,
)
from scheduled_game import CANCELLED, SIHF, ScheduledGame
from spielplan_events import MARKER_COLOR_ID, _town, game_identity

CANCELLED_PREFIX = "❌ Abgesagt: "


def _minutes(hhmm: str | None) -> int | None:
    if not hhmm:
        return None
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _distance(event: Event, game: ScheduledGame) -> int:
    a, b = _minutes(event.time_start), _minutes(game.time)
    return 0 if a is None or b is None else abs(a - b)


def _place(game: ScheduledGame) -> str:
    if game.is_home:
        return OUTDOOR_PLACE if game.is_outdoor else ""
    return _town(game.place)


def _with_details(config: dict, event: Event, game: ScheduledGame) -> tuple[Event, bool]:
    """The Wochenplan event rebuilt with the SIHF game's details, and whether
    any of them differed from the Wochenplan."""
    time = game.time or event.time_start
    differences = []
    if time != event.time_start:
        differences.append(f"Wochenplan: {event.time_start}")
    if game.is_home != event.is_home:
        differences.append("Wochenplan: Heimspiel" if event.is_home else "Wochenplan: Auswärtsspiel")

    venue = ", ".join(p for p in (game.rink, game.place) if p)
    notes = [n for n in event.notes if not n.startswith("Gegner:")]
    notes.insert(0, f"Gegner: {game.opponent}")
    if venue:
        notes.append(f"Ort: {venue}")
    notes.append("Quelle: SIHF")
    notes.extend(differences)

    summary_format = config.get("summary_format", "{type} {place} {time}")
    team_slug = config["team"].replace(" ", "-")
    rebuilt = _make_event(
        f"{SIHF}/{team_slug}", event.weekday, event.day_date, game.game_type,
        TYPE_MAP.get(game.game_type, game.game_type),
        _place(game), game.opponent, time,
        # A moved game gets the default duration; otherwise keep the plan's end.
        event.time_end if time == event.time_start else None,
        event.garderobe, event.transport,
        config.get("game_summary_format", summary_format), config["team"], notes,
        is_game=True, is_home=game.is_home,
        home_label=config.get("home_label", DEFAULT_HOME_LABEL),
        away_label=config.get("away_label", DEFAULT_AWAY_LABEL),
        transport_icons=config.get("transport_icons", DEFAULT_TRANSPORT_ICONS),
        myice_replaceable=event.myice_replaceable,
    )
    rebuilt = replace(rebuilt, identity=game_identity(team_slug, game))
    if game.status == CANCELLED:
        rebuilt = replace(
            rebuilt,
            summary=CANCELLED_PREFIX + rebuilt.summary,
            color_id=MARKER_COLOR_ID,
            # A called-off game must not be "replaced" by a myice booking.
            myice_replaceable=False,
            notes=rebuilt.notes + ["Laut SIHF abgesagt"],
        )
    return rebuilt, bool(differences)


def _pair(wp_events: list[Event], games: list[ScheduledGame]) -> dict[int, ScheduledGame]:
    """Index of each matched Wochenplan game event -> its SIHF game: same day,
    closest start times first, each side used at most once."""
    pairs = sorted(
        (_distance(event, game), i, j)
        for i, event in enumerate(wp_events)
        if event.is_game and not event.is_error
        for j, game in enumerate(games)
        if game.source == SIHF and game.date == event.day_date
    )
    matched: dict[int, ScheduledGame] = {}
    used: set[int] = set()
    for _, i, j in pairs:
        if i not in matched and j not in used:
            matched[i] = games[j]
            used.add(j)
    return matched


def apply_game_details(
    config: dict, wp_events: list[Event], games: list[ScheduledGame]
) -> tuple[list[Event], dict]:
    """`wp_events` with SIHF details applied to the matching game events (same
    order and length). Returns (events, stats)."""
    matched = _pair(wp_events, games)
    events: list[Event] = []
    overrides = cancelled = 0
    for i, event in enumerate(wp_events):
        game = matched.get(i)
        if game is None:
            events.append(event)
            continue
        rebuilt, differed = _with_details(config, event, game)
        events.append(rebuilt)
        overrides += differed
        cancelled += game.status == CANCELLED
    return events, {
        "sihf_matched": len(matched),
        "sihf_overrides": overrides,
        "sihf_cancelled": cancelled,
    }
