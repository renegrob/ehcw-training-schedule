"""Unit tests for game_schedule: choosing and combining the SIHF and Spielplan
PDF sources into one game list, and the fail-loud paths. Offline: SIHF is a
fake fetch function, the PDF parser is patched."""

import contextlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import game_schedule
from game_schedule import build_schedule
from parse_spielplan import Spielplan
from scheduled_game import PLAYED, SIHF, SPIELPLAN, ScheduledGame
from test_sihf_schedule import CSV, HEADER

SIHF_CFG = {"team_id": 106189, "league_id": 124, "region_id": 2}


def _pdf_game(day: date) -> ScheduledGame:
    return ScheduledGame(
        game_id=f"P-{day}", date=day, time="10:00", weekday="Sun", round=None,
        group="OS Gruppe 2", is_home=True, home_team="EHC Winterthur",
        away_team="GCK Lions", opponent="GCK Lions", rink="Eishalle Deutweg",
        place="Winterthur ZH", game_type="MS", source_name="Spielplan U14 A.pdf",
    )


PDF_GAMES = [_pdf_game(date(2026, 11, 8)), _pdf_game(date(2027, 3, 1))]


@contextlib.contextmanager
def _pdf_config(**extra):
    """A config whose Spielplan 'PDF' parses to PDF_GAMES."""
    plan = Spielplan(source_name="Spielplan U14 A.pdf", club_name="EHC Winterthur",
                     games=list(PDF_GAMES))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Spielplan U14 A.pdf"
        path.touch()
        with mock.patch.object(game_schedule, "parse_spielplan", return_value=plan):
            yield {"team": "U14 A", "spielplan": str(path), **extra}


def _fetch_ok(*_args, **_kwargs):
    return CSV


def _fetch_fail(*_args, **_kwargs):
    raise RuntimeError("HTTP 503 von SIHF")


class SourceSelectionTest(unittest.TestCase):
    def test_sihf_games_only_when_sihf_succeeds(self):
        with _pdf_config(sihf=SIHF_CFG) as cfg:
            games, markers, stats = build_schedule(cfg, fetch=_fetch_ok)
        self.assertEqual(stats["schedule_source"], SIHF)
        self.assertTrue(games)
        self.assertTrue(all(g.source == SIHF for g in games))
        self.assertEqual(markers, [])

    def test_pdf_fallback_and_marker_when_sihf_fails(self):
        with _pdf_config(sihf=SIHF_CFG) as cfg:
            games, markers, stats = build_schedule(cfg, fetch=_fetch_fail)
        self.assertEqual([g.source for g in games], [SPIELPLAN, SPIELPLAN])
        self.assertEqual(len(markers), 1)
        self.assertTrue(markers[0].is_error)
        self.assertIn("SIHF", markers[0].summary)
        self.assertEqual(stats["schedule_source"], SPIELPLAN)
        self.assertIn("503", stats["sihf_error"])

    def test_pdf_when_sihf_not_configured(self):
        with _pdf_config() as cfg:
            games, markers, stats = build_schedule(cfg, fetch=_fetch_fail)
        self.assertEqual(len(games), 2)
        self.assertEqual(markers, [])
        self.assertEqual(stats["spielplan"], "Spielplan U14 A.pdf")

    def test_last_good_sihf_csv_used_when_sihf_fails(self):
        cache: dict = {}
        with _pdf_config(sihf=SIHF_CFG) as cfg:
            good, _, _ = build_schedule(cfg, fetch=_fetch_ok, cache=cache)
            games, markers, stats = build_schedule(cfg, fetch=_fetch_fail, cache=cache)
        self.assertEqual(games, good)  # no PDF fallback, nothing changes
        self.assertEqual(len(markers), 1)
        self.assertIn("gespeichert", markers[0].summary)
        self.assertEqual(stats["schedule_source"], SIHF)

    def test_cancelled_duplicate_dropped(self):
        played = ("So;27.09.2026;14:45;EHC Urdorf;EHC Winterthur; 5:7;;;Ende;False;"
                  "Sportanlage Erlen AG, 8157 Dielsdorf ZH;;;20270009263497;U14-A;OS;Exhibition Games")
        text = CSV + played + "\r\n"
        with _pdf_config(sihf=SIHF_CFG) as cfg:
            games, _, _ = build_schedule(cfg, fetch=lambda *a, **k: text)
        that_day = [g for g in games if g.date == date(2026, 9, 27)]
        self.assertEqual([g.status for g in that_day], [PLAYED])

    def test_unreadable_sihf_csv_is_a_failure(self):
        with _pdf_config(sihf=SIHF_CFG) as cfg:
            games, markers, _ = build_schedule(cfg, fetch=lambda *a, **k: HEADER.replace("Stadion;", ""))
        self.assertEqual(len(markers), 1)
        self.assertEqual(len(games), 2)  # PDF fallback


class SpielplanModeTest(unittest.TestCase):
    """The PDF's spielplan_mode handling, unchanged from before SIHF."""

    def test_missing_spielplan_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            games, markers, stats = build_schedule({"team": "No Such Team"}, Path(tmp))
        self.assertEqual((games, markers), ([], []))
        self.assertIsNone(stats["spielplan"])

    def test_ignore_mode_skips_the_pdf(self):
        with _pdf_config(spielplan_mode="IGNORE") as cfg:
            games, markers, stats = build_schedule(cfg)
        self.assertEqual((games, markers), ([], []))
        self.assertEqual(stats["spielplan_mode"], "IGNORE")

    def test_require_mode_errors_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, markers, stats = build_schedule(
                {"team": "No Such Team", "spielplan_mode": "REQUIRE"}, Path(tmp))
        self.assertEqual(len(markers), 1)
        self.assertTrue(markers[0].is_error)
        self.assertIn("erforderlich, aber nicht gefunden", markers[0].summary)
        self.assertEqual(stats["error"], "missing")

    def test_invalid_mode_errors(self):
        _, markers, stats = build_schedule({"team": "U14 A", "spielplan_mode": "bogus"})
        self.assertEqual(len(markers), 1)
        self.assertIn("mode", stats["error"])

    def test_broken_spielplan_yields_error_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "Spielplan Bad.pdf"
            bad.write_text("not a pdf")
            games, markers, stats = build_schedule({"team": "Bad", "spielplan": str(bad)})
        self.assertEqual(games, [])
        self.assertEqual(len(markers), 1)
        self.assertIn("error", stats)


if __name__ == "__main__":
    unittest.main()
