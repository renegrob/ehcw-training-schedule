"""Unit tests for spielplan_events: filling the days outside the Wochenplan
from the combined game schedule (future games, SIHF games the Wochenplan
lacks, probable-cancellation markers for PDF games). The tests use synthetic
games, so they need no real PDF and run in CI; one optional smoke test
re-checks the real U14 A Spielplan when it is present in downloads/ (local
only - downloads/ is gitignored)."""

import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from extract_events import Event
from parse_spielplan import parse_spielplan
from scheduled_game import CANCELLED, SIHF, ScheduledGame
from spielplan_events import _town, schedule_supplement

REAL_SPIELPLAN = Path("downloads/Spielplan U14 A.pdf")
CONFIG = {
    "team": "U14 A",
    "game_summary_format": "❓ {home_away} {type} vs {opponent} {time}",
}
FIRST_GAME = date(2026, 9, 20)  # earliest game in the synthetic Spielplan


def _game(day: date, is_home: bool, opponent: str, game_type: str) -> ScheduledGame:
    """A synthetic Spielplan game for EHC Winterthur on a given day."""
    club = "EHC Winterthur"
    return ScheduledGame(
        game_id=f"G-{day.isoformat()}", date=day, time="10:00", weekday="Sun",
        round=None, group="OS Gruppe 2", is_home=is_home,
        home_team=club if is_home else opponent,
        away_team=opponent if is_home else club,
        opponent=opponent, rink="Zielbau Arena",
        place="Winterthur" if is_home else "Rapperswil SG",
        game_type=game_type, source_name="Spielplan U14 A.pdf",
    )


SYNTHETIC_GAMES = [
    _game(FIRST_GAME, True, "EHC Bülach", "ZC"),
    _game(date(2026, 10, 4), False, "SC Rapperswil-Jona", "MS"),
    _game(date(2026, 11, 15), True, "GCK Lions", "MS"),
]


def _wp_game(day: date) -> Event:
    """A minimal Wochenplan game event on a given day."""
    return Event(
        source="wp", day_date=day, weekday="", type="ZC", type_full="Züri-Cup",
        place="", opponent="X", time_start="10:00", time_end="11:30",
        garderobe="", transport="", summary="game", is_game=True,
    )


class SupplementTest(unittest.TestCase):
    def test_all_future_when_nothing_covered(self):
        extra, stats = schedule_supplement(
            CONFIG, SYNTHETIC_GAMES, [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertEqual(stats["spielplan_future"], len(SYNTHETIC_GAMES))
        self.assertEqual(stats["spielplan_cancelled"], 0)
        self.assertEqual(len(extra), len(SYNTHETIC_GAMES))
        self.assertTrue(all(e.is_game for e in extra))

    def test_wochenplan_game_wins(self):
        # A Wochenplan game on the first game's day -> that game is skipped.
        extra, stats = schedule_supplement(
            CONFIG, SYNTHETIC_GAMES, [_wp_game(FIRST_GAME)], covered={FIRST_GAME},
            today=date(2026, 1, 1),
        )
        self.assertEqual(stats["spielplan_covered"], 1)
        self.assertFalse(any(e.day_date == FIRST_GAME for e in extra))

    def test_missing_from_covered_week_is_marked(self):
        # Covered week, no Wochenplan game that day, still upcoming -> marker.
        extra, stats = schedule_supplement(
            CONFIG, SYNTHETIC_GAMES, [], covered={FIRST_GAME}, today=date(2026, 9, 1)
        )
        self.assertEqual(stats["spielplan_cancelled"], 1)
        markers = [e for e in extra if e.type == "ABSAGE?"]
        self.assertEqual(len(markers), 1)
        m = markers[0]
        self.assertEqual(m.day_date, FIRST_GAME)
        self.assertTrue(m.all_day)
        self.assertFalse(m.myice_replaceable)
        self.assertIn("abgesagt", m.summary.lower())

    def test_past_missing_game_is_not_marked(self):
        # Same as above but the game is already in the past -> no marker.
        extra, stats = schedule_supplement(
            CONFIG, SYNTHETIC_GAMES, [], covered={FIRST_GAME}, today=date(2026, 10, 1)
        )
        self.assertEqual(stats["spielplan_cancelled"], 0)
        self.assertFalse(any(e.type == "ABSAGE?" for e in extra))


class SihfScheduleTest(unittest.TestCase):
    """SIHF games: SIHF decides whether a game takes place."""

    def _sihf(self, game, **changes):
        return replace(game, source=SIHF, source_name="SIHF", **changes)

    def test_sihf_game_in_covered_week_is_created(self):
        game = self._sihf(SYNTHETIC_GAMES[0])
        extra, stats = schedule_supplement(
            CONFIG, [game], [], covered={FIRST_GAME}, today=date(2026, 9, 1)
        )
        self.assertEqual(len(extra), 1)
        self.assertTrue(extra[0].is_game)
        self.assertIn("Nicht im Wochenplan", extra[0].notes)
        self.assertIn("Quelle: SIHF", extra[0].notes)
        self.assertEqual(stats["sihf_added"], 1)
        self.assertEqual(stats["spielplan_cancelled"], 0)

    def test_sihf_games_are_keyed_by_game_id(self):
        # SIHF is the primary source for games: its game id is the event's
        # identity; PDF games keep the plain date/time/type identity.
        pdf, _ = schedule_supplement(CONFIG, SYNTHETIC_GAMES[:1], [], set(), date(2026, 1, 1))
        game = self._sihf(SYNTHETIC_GAMES[0])
        sihf, _ = schedule_supplement(CONFIG, [game], [], set(), date(2026, 1, 1))
        self.assertIsNone(pdf[0].identity)
        self.assertEqual(sihf[0].identity, f"SIHF/U14-A/{game.game_id}")

    def test_cancelled_future_game_skipped(self):
        game = self._sihf(SYNTHETIC_GAMES[1], status=CANCELLED)
        extra, _ = schedule_supplement(
            CONFIG, [game], [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertEqual(extra, [])

    def test_outdoor_home_future_game_place(self):
        game = self._sihf(SYNTHETIC_GAMES[2], is_outdoor=True)
        extra, _ = schedule_supplement(
            CONFIG, [game], [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertEqual(extra[0].place, "Aussenfeld")


@unittest.skipUnless(
    REAL_SPIELPLAN.exists(), "local only: real Spielplan PDF in downloads/"
)
class RealSpielplanSmokeTest(unittest.TestCase):
    """The real U14 A Spielplan still parses into the expected games."""

    def test_real_spielplan_future_games(self):
        games = parse_spielplan(REAL_SPIELPLAN).games
        extra, stats = schedule_supplement(
            CONFIG, games, [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertEqual(stats["spielplan_future"], 22)
        self.assertTrue(all(e.is_game for e in extra))


class TownTest(unittest.TestCase):
    def test_strips_canton(self):
        self.assertEqual(_town("Rapperswil SG"), "Rapperswil")
        self.assertEqual(_town("St. Gallen SG"), "St. Gallen")

    def test_keeps_plain_town(self):
        self.assertEqual(_town("Winterthur"), "Winterthur")


if __name__ == "__main__":
    unittest.main()
