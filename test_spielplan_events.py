"""Unit tests for spielplan_events: the future-game / cancellation-marker
classification and its fail-loud handling. The classification tests run on a
small synthetic Spielplan (the parser is patched out), so they need no real PDF
and run in CI; one optional smoke test re-checks the real U14 A Spielplan when
it is present in downloads/ (local only - downloads/ is gitignored)."""

import contextlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import spielplan_events
from extract_events import Event
from parse_spielplan import Spielplan, SpielplanGame
from spielplan_events import _town, spielplan_supplement

REAL_SPIELPLAN = Path("downloads/Spielplan U14 A.pdf")
CONFIG = {
    "team": "U14 A",
    "game_summary_format": "❓ {home_away} {type} vs {opponent} {time}",
}
FIRST_GAME = date(2026, 9, 20)  # earliest game in the synthetic Spielplan


def _game(day: date, is_home: bool, opponent: str, game_type: str) -> SpielplanGame:
    """A synthetic Spielplan game for EHC Winterthur on a given day."""
    club = "EHC Winterthur"
    return SpielplanGame(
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


@contextlib.contextmanager
def _synthetic_spielplan():
    """Yield a config whose Spielplan 'PDF' parses to SYNTHETIC_GAMES."""
    plan = Spielplan(
        source_name="Spielplan U14 A.pdf", club_name="EHC Winterthur",
        games=list(SYNTHETIC_GAMES),
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Spielplan U14 A.pdf"
        path.touch()  # find_spielplan only needs it to exist
        with mock.patch.object(
            spielplan_events, "parse_spielplan", return_value=plan
        ):
            yield {**CONFIG, "spielplan": str(path)}


def _wp_game(day: date) -> Event:
    """A minimal Wochenplan game event on a given day."""
    return Event(
        source="wp", day_date=day, weekday="", type="ZC", type_full="Züri-Cup",
        place="", opponent="X", time_start="10:00", time_end="11:30",
        garderobe="", transport="", summary="game", is_game=True,
    )


class SupplementTest(unittest.TestCase):
    def test_all_future_when_nothing_covered(self):
        with _synthetic_spielplan() as cfg:
            extra, stats = spielplan_supplement(
                cfg, [], covered=set(), today=date(2026, 1, 1)
            )
        self.assertEqual(stats["spielplan_future"], len(SYNTHETIC_GAMES))
        self.assertEqual(stats["spielplan_cancelled"], 0)
        self.assertEqual(len(extra), len(SYNTHETIC_GAMES))
        self.assertTrue(all(e.is_game for e in extra))

    def test_wochenplan_game_wins(self):
        # A Wochenplan game on the first game's day -> that game is skipped.
        with _synthetic_spielplan() as cfg:
            extra, stats = spielplan_supplement(
                cfg, [_wp_game(FIRST_GAME)], covered={FIRST_GAME},
                today=date(2026, 1, 1),
            )
        self.assertEqual(stats["spielplan_covered"], 1)
        self.assertFalse(any(e.day_date == FIRST_GAME for e in extra))

    def test_missing_from_covered_week_is_marked(self):
        # Covered week, no Wochenplan game that day, still upcoming -> marker.
        with _synthetic_spielplan() as cfg:
            extra, stats = spielplan_supplement(
                cfg, [], covered={FIRST_GAME}, today=date(2026, 9, 1)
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
        with _synthetic_spielplan() as cfg:
            extra, stats = spielplan_supplement(
                cfg, [], covered={FIRST_GAME}, today=date(2026, 10, 1)
            )
        self.assertEqual(stats["spielplan_cancelled"], 0)
        self.assertFalse(any(e.type == "ABSAGE?" for e in extra))


class SupplementModeTest(unittest.TestCase):
    """Mode handling and fail-loud paths: none of these parse a real PDF."""

    def test_missing_spielplan_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            extra, stats = spielplan_supplement(
                {"team": "No Such Team"}, [], covered=set(),
                today=date(2026, 1, 1), download_dir=Path(tmp),
            )
        self.assertEqual(extra, [])
        self.assertIsNone(stats["spielplan"])

    def test_ignore_mode_skips_supplement(self):
        cfg = {**CONFIG, "spielplan_mode": "IGNORE"}
        extra, stats = spielplan_supplement(
            cfg, [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertEqual(extra, [])
        self.assertIsNone(stats["spielplan"])
        self.assertEqual(stats["spielplan_mode"], "IGNORE")

    def test_require_mode_errors_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            extra, stats = spielplan_supplement(
                {"team": "No Such Team", "spielplan_mode": "REQUIRE"}, [],
                covered=set(), today=date(2026, 1, 1), download_dir=Path(tmp),
            )
        self.assertEqual(len(extra), 1)
        self.assertTrue(extra[0].is_error)
        self.assertEqual(stats["error"], "missing")

    def test_invalid_mode_errors(self):
        extra, stats = spielplan_supplement(
            {"team": "U14 A", "spielplan_mode": "bogus"}, [], covered=set(),
            today=date(2026, 1, 1),
        )
        self.assertEqual(len(extra), 1)
        self.assertTrue(extra[0].is_error)
        self.assertIn("mode", stats["error"])

    def test_broken_spielplan_yields_error_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "Spielplan Bad.pdf"
            bad.write_text("not a pdf")
            extra, stats = spielplan_supplement(
                {"team": "Bad", "spielplan": str(bad)}, [], covered=set(),
                today=date(2026, 1, 1),
            )
        self.assertEqual(len(extra), 1)
        self.assertTrue(extra[0].is_error)
        self.assertIn("error", stats)


@unittest.skipUnless(
    REAL_SPIELPLAN.exists(), "local only: real Spielplan PDF in downloads/"
)
class RealSpielplanSmokeTest(unittest.TestCase):
    """The real U14 A Spielplan still parses into the expected games."""

    def test_real_spielplan_future_games(self):
        cfg = {**CONFIG, "spielplan": str(REAL_SPIELPLAN)}
        extra, stats = spielplan_supplement(
            cfg, [], covered=set(), today=date(2026, 1, 1)
        )
        self.assertNotIn("error", stats)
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
