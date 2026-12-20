"""
The neutral game record every schedule reader produces.

Readers (the Spielplan PDF in parse_spielplan.py, the SIHF game-center CSV in
sihf_schedule.py) each turn their own source format into ScheduledGame entries;
everything downstream (game_schedule, game_details, spielplan_events) works on
this one shape and never on a source format.
"""

from dataclasses import dataclass
from datetime import date

# Where a game came from.
SIHF = "SIHF"
SPIELPLAN = "Spielplan"

# Game status, normalised from the source's own wording.
SCHEDULED = "SCHEDULED"  # will be played as planned
CANCELLED = "CANCELLED"  # called off ("Abgesagt")
PLAYED = "PLAYED"  # finished ("Ende")
ABANDONED = "ABANDONED"  # started but stopped ("Abgebrochen")


@dataclass
class ScheduledGame:
    game_id: str
    date: date
    time: str | None  # "HH:MM", or None if no start time is given
    weekday: str  # raw from the source, e.g. "Sat" / "So"
    round: str | None
    group: str  # e.g. "OS Gruppe 2", "Züri-Cup Regular Season"
    is_home: bool
    home_team: str
    away_team: str
    opponent: str  # the non-club side
    rink: str  # stadium / Eisbahn name
    place: str  # town (+ canton)
    game_type: str  # activity code: "ZC" Züri-Cup, "FS" exhibition, else "MS"
    source_name: str  # e.g. "Spielplan U14 A.pdf" or "SIHF"
    source: str = SPIELPLAN
    status: str = SCHEDULED
    status_raw: str = ""  # the source's own status wording
    is_outdoor: bool = False  # played on an outdoor rink ("Aussenfeld")
