"""
All plan-derived events for one team, before the myice overlap check and the
calendar sync: one place for the chain, shared by sync.py and list_events.py.

    Wochenplan PDFs -> extract -> game schedule (SIHF / Spielplan PDF)
                    -> SIHF details on Wochenplan games -> fill other days
"""

from datetime import date
from pathlib import Path

from extract_events import Event, safe_extract
from fetch_plans import DOWNLOAD_DIR
from game_details import apply_game_details
from game_schedule import build_schedule
from spielplan_events import covered_dates, schedule_supplement


def build_team_events(
    config: dict, pdfs: list[Path], today: date, download_dir: Path = DOWNLOAD_DIR,
    sihf_cache: dict | None = None,
) -> tuple[list[Event], dict]:
    """(events, stats) for one team. Never raises: every source problem is a
    visible error marker among the events. `sihf_cache` is the sync state's
    last-good SIHF data (see game_schedule.build_schedule)."""
    events: list[Event] = []
    for pdf in pdfs:
        events.extend(safe_extract(pdf, config))

    games, markers, stats = build_schedule(config, download_dir, cache=sihf_cache)
    events, details_stats = apply_game_details(config, events, games)
    extra, supplement_stats = schedule_supplement(
        config, games, events, covered_dates(pdfs), today
    )
    return events + markers + extra, {**stats, **details_stats, **supplement_stats}
