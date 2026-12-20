"""Unit tests for game_details: SIHF decides the details of Wochenplan games it
lists (home/away, opponent, place, time, cancellation) and every override is
noted. Synthetic Wochenplan rows and SIHF games - no PDF, no network."""

import unittest
from dataclasses import replace

from extract_events import extract_events
from game_details import apply_game_details
from scheduled_game import CANCELLED, SIHF, ScheduledGame
from test_helpers import CONFIG, WEEK_DATES, build_week, cells

CFG = {**CONFIG, "game_summary_format": "{home_away} {type} vs {opponent} {place}"}
DAY = WEEK_DATES[0]
EMPTY = ("", "", "")


def _wp_events(day_cells):
    return extract_events(build_week({"U14 A": {0: day_cells}}), CFG)


def _sihf(**fields) -> ScheduledGame:
    base = dict(
        game_id="20270009263400", date=DAY, time="17:00", weekday="So", round=None,
        group="Züri-Cup Regular Season", is_home=False, home_team="Glarner EC",
        away_team="EHC Winterthur", opponent="Glarner EC", rink="GLKB Arena Glarus",
        place="Glarus GL", game_type="ZC", source_name=SIHF, source=SIHF,
    )
    return ScheduledGame(**{**base, **fields})


GLARUS_WP = cells(0, EMPTY, ("Glarus", "", ""), ("ZC 1700", "", ""))


class ApplyGameDetailsTest(unittest.TestCase):
    def _one_game(self, day_cells, game):
        events, stats = apply_game_details(CFG, _wp_events(day_cells), [game])
        games = [e for e in events if e.is_game]
        self.assertEqual(len(games), 1)
        return games[0], stats

    def test_glarus_becomes_away(self):
        e, stats = self._one_game(GLARUS_WP, _sihf())
        self.assertFalse(e.is_home)
        self.assertEqual(e.opponent, "Glarner EC")
        self.assertEqual(e.place, "Glarus")
        self.assertTrue(e.summary.startswith("🚗"))
        self.assertIn("Ort: GLKB Arena Glarus, Glarus GL", e.notes)
        self.assertIn("Wochenplan: Heimspiel", e.notes)
        # SIHF's name is the precise one; a shorter plan name is no conflict.
        self.assertFalse(any(n.startswith("Wochenplan: vs") for n in e.notes))
        self.assertIn("Quelle: SIHF", e.notes)
        self.assertEqual((stats["sihf_matched"], stats["sihf_overrides"]), (1, 1))

    def test_sihf_time_wins_and_is_noted(self):
        wp = cells(0, ("St. Gallen", "", ""), ("Eisbären", "", ""), ("MS 1100", "", "Pw"))
        e, _ = self._one_game(wp, _sihf(time="11:15", game_type="MS"))
        self.assertEqual(e.time_start, "11:15")
        self.assertIn("Wochenplan: 11:00", e.notes)
        self.assertEqual(e.transport, "Pw")  # kept from the Wochenplan

    def test_game_keeps_its_sihf_identity_from_provisional_to_wochenplan(self):
        # SIHF is the primary source for games: the provisional entry (before
        # the week's Wochenplan exists) and the Wochenplan-week entry are the
        # same calendar event, even when SIHF moves the start time.
        from spielplan_events import schedule_supplement
        from sync import _uid
        provisional, _ = schedule_supplement(CFG, [_sihf()], [], set(), DAY)
        e, _ = self._one_game(GLARUS_WP, _sihf())
        moved, _ = self._one_game(GLARUS_WP, _sihf(time="17:30"))
        self.assertEqual(_uid(e, "ehc-"), _uid(provisional[0], "ehc-"))
        self.assertEqual(_uid(moved, "ehc-"), _uid(e, "ehc-"))

    def test_type_comes_from_sihf(self):
        wp = cells(0, EMPTY, ("Glarus", "", ""), ("MS 1700", "", ""))
        e, _ = self._one_game(wp, _sihf())  # SIHF: Züri-Cup
        self.assertEqual(e.type, "ZC")

    def test_missing_sihf_time_keeps_wochenplan_time(self):
        e, _ = self._one_game(GLARUS_WP, _sihf(time=None))
        self.assertEqual(e.time_start, "17:00")
        self.assertFalse(any(n.startswith("Wochenplan: 1") for n in e.notes))

    def test_cancelled_game_presentation(self):
        e, stats = self._one_game(GLARUS_WP, _sihf(status=CANCELLED))
        self.assertTrue(e.summary.startswith("❌ Abgesagt: "))
        self.assertEqual(e.color_id, "11")
        self.assertFalse(e.myice_replaceable)
        self.assertIn("Laut SIHF abgesagt", e.notes)
        self.assertEqual(stats["sihf_cancelled"], 1)

    def test_outdoor_home_game_place(self):
        game = _sihf(is_home=True, home_team="EHC Winterthur I", away_team="Argovia Stars",
                     opponent="Argovia Stars", rink="Eishalle Deutweg Aussenfeld",
                     place="Winterthur ZH", is_outdoor=True, time="11:00")
        wp = cells(0, EMPTY, ("ZC 1100", "6", ""), ("Argovia", "4", ""))
        e, _ = self._one_game(wp, game)
        self.assertTrue(e.is_home)
        self.assertEqual(e.place, "Aussenfeld")

    def test_pdf_games_and_trainings_untouched(self):
        wp = cells(0, ("ET 0800-0900", "", ""), ("Glarus", "", ""), ("ZC 1700", "", ""))
        wp_events = _wp_events(wp)
        pdf_game = replace(_sihf(), source="Spielplan", source_name="Spielplan U14 A.pdf")
        events, stats = apply_game_details(CFG, wp_events, [pdf_game])
        self.assertEqual(len(events), len(wp_events))
        for before, after in zip(wp_events, events):
            self.assertIs(before, after)
        self.assertEqual(stats["sihf_matched"], 0)

    def test_two_games_same_day_match_by_time(self):
        wp = cells(0, ("MS 1000", "", ""), ("Glarus", "", ""), ("ZC 1700", "", ""))
        wp_events = _wp_events(wp)
        events, _ = apply_game_details(CFG, wp_events, [_sihf()])
        by_time = {e.time_start: e for e in events}
        self.assertIs(by_time["10:00"], next(e for e in wp_events if e.time_start == "10:00"))
        self.assertEqual(by_time["17:00"].opponent, "Glarner EC")


if __name__ == "__main__":
    unittest.main()
