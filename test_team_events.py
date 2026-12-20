"""Unit tests for team_events: the per-team chain wires the Wochenplan events,
the game schedule, SIHF details and the supplement together."""

import unittest
from datetime import date
from unittest import mock

import team_events
from extract_events import _error_event, extract_events
from test_game_details import CFG, GLARUS_WP, _sihf
from test_helpers import build_week


class BuildTeamEventsTest(unittest.TestCase):
    def test_marker_and_details_reach_the_event_list(self):
        wp = extract_events(build_week({"U14 A": {0: GLARUS_WP}}), CFG)
        marker = _error_event("SIHF/U14-A", None, "SIHF-Spielplan nicht lesbar: x")
        with mock.patch.object(team_events, "safe_extract", lambda pdf, cfg: wp), \
             mock.patch.object(team_events, "covered_dates", lambda pdfs: {wp[0].day_date}), \
             mock.patch.object(team_events, "build_schedule",
                               lambda cfg, download_dir, cache=None: ([_sihf()], [marker],
                                                          {"schedule_source": "SIHF"})):
            events, stats = team_events.build_team_events(
                CFG, ["Wochenplan-39.pdf"], date(2026, 1, 1))
        self.assertIn(marker, events)
        game = next(e for e in events if e.is_game)
        self.assertFalse(game.is_home)
        self.assertEqual(game.opponent, "Glarner EC")
        self.assertEqual(stats["schedule_source"], "SIHF")
        self.assertEqual(stats["sihf_matched"], 1)
        self.assertEqual(len([e for e in events if e.is_game]), 1)  # no duplicate
    def test_second_sihf_game_on_a_wochenplan_game_day_is_kept(self):
        wp = extract_events(build_week({"U14 A": {0: GLARUS_WP}}), CFG)
        second = _sihf(game_id="other", time="10:00", opponent="EHC Wil", home_team="EHC Wil")
        with mock.patch.object(team_events, "safe_extract", lambda pdf, cfg: wp), \
             mock.patch.object(team_events, "covered_dates", lambda pdfs: {wp[0].day_date}), \
             mock.patch.object(team_events, "build_schedule",
                               lambda cfg, download_dir, cache=None: ([_sihf(), second], [], {})):
            events, _ = team_events.build_team_events(
                CFG, ["Wochenplan-39.pdf"], date(2026, 1, 1))
        games = sorted((e for e in events if e.is_game), key=lambda e: e.time_start)
        self.assertEqual([g.opponent for g in games], ["EHC Wil", "Glarner EC"])
        self.assertIn("Nicht im Wochenplan", games[0].notes)


if __name__ == "__main__":
    unittest.main()
