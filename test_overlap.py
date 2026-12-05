"""Unit tests for the myice-overlap resolution policy."""

import unittest
from datetime import date, datetime

from extract_events import Event
from overlap import (
    KEEP,
    REMOVE,
    SHADOW,
    MihInterval,
    classify_mih_kind,
    resolve_mih_overlap,
    validate_policy,
)


def make_event(
    start="14:30", end="16:00", is_error=False, all_day=False, myice_replaceable=True,
    is_game=True,
):
    return Event(
        source="Wochenplan-39.pdf/U14-A",
        day_date=date(2026, 9, 26),
        weekday="Samstag",
        type="ZC",
        type_full="Züri-Cup",
        place="Bäretswil",
        opponent="Wetzikon",
        time_start=None if all_day else start,
        time_end=None if all_day else end,
        garderobe="",
        transport="",
        summary="game",
        all_day=all_day,
        is_game=is_game,
        is_error=is_error,
        myice_replaceable=myice_replaceable,
    )


def iv(uid, start="14:30", end="16:00", props=None):
    """A myice event on the fixture day (default: exactly the game's slot)."""
    h0, m0 = map(int, start.split(":"))
    h1, m1 = map(int, end.split(":"))
    return MihInterval(
        datetime(2026, 9, 26, h0, m0), datetime(2026, 9, 26, h1, m1), uid, props or {},
    )


GAME_IV = iv("myice-ehc-game-1")
ET_IV = iv("myice-ehc-training-2")
# A myice game that overlaps the 14:30-16:00 plan game.
OVERLAP = [GAME_IV]
# A myice event on the same day but at a different time (no overlap).
NO_OVERLAP = [iv("myice-ehc-game-3", "09:00", "10:00")]


class ValidatePolicyTest(unittest.TestCase):
    def test_valid(self):
        for p in (REMOVE, KEEP, SHADOW):
            self.assertEqual(validate_policy(p), p)

    def test_invalid_raises(self):
        with self.assertRaises(ValueError):
            validate_policy("MAYBE")


class ResolveOverlapTest(unittest.TestCase):
    def test_keep_leaves_everything(self):
        events = [make_event()]
        out = resolve_mih_overlap(events, OVERLAP, KEEP)
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0].color_id)

    def test_remove_drops_overlapping(self):
        out = resolve_mih_overlap([make_event()], OVERLAP, REMOVE)
        self.assertEqual(out, [])

    def test_remove_keeps_non_overlapping(self):
        out = resolve_mih_overlap([make_event()], NO_OVERLAP, REMOVE)
        self.assertEqual(len(out), 1)

    def test_shadow_recolours_and_notes(self):
        out = resolve_mih_overlap([make_event()], OVERLAP, SHADOW)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].color_id, "8")
        self.assertTrue(any("myice" in n.lower() for n in out[0].notes))

    def test_error_events_never_touched(self):
        err = make_event(is_error=True)
        out = resolve_mih_overlap([err], OVERLAP, REMOVE)
        self.assertEqual(out, [err])

    def test_non_replaceable_survives_overlap(self):
        # Förder trainings / free-skates are not on myice: an overlap is a
        # coincidence, so REMOVE must leave them in place.
        keep = make_event(myice_replaceable=False)
        self.assertEqual(resolve_mih_overlap([keep], OVERLAP, REMOVE), [keep])
        # SHADOW must not recolour them either.
        out = resolve_mih_overlap([make_event(myice_replaceable=False)], OVERLAP, SHADOW)
        self.assertIsNone(out[0].color_id)

    def test_no_intervals_is_noop(self):
        events = [make_event()]
        self.assertEqual(resolve_mih_overlap(events, [], REMOVE), events)

    def test_remove_reports_what_it_dropped(self):
        # The caller must learn which events myice took over, otherwise a later
        # disappearance of the myice entry resurrects them.
        e = make_event()
        removed = []
        out = resolve_mih_overlap([e], OVERLAP, REMOVE, removed=removed)
        self.assertEqual(out, [])
        self.assertEqual(removed, [e])

    def test_policies_that_keep_report_nothing_dropped(self):
        for policy in (KEEP, SHADOW):
            removed = []
            resolve_mih_overlap([make_event()], OVERLAP, policy, removed=removed)
            self.assertEqual(removed, [], policy)

    def test_untouchable_events_are_never_reported_as_dropped(self):
        removed = []
        resolve_mih_overlap(
            [make_event(is_error=True), make_event(myice_replaceable=False)],
            OVERLAP, REMOVE, removed=removed,
        )
        self.assertEqual(removed, [])



class KindMatchingTest(unittest.TestCase):
    """Like replaces like: an all-U14 ice training in the same hour as a U14-A
    game is a different commitment, so both stay."""

    def _resolve(self, events, intervals, policy=REMOVE):
        self.removed, self.cross, self.unknown = [], [], []
        return resolve_mih_overlap(
            events, intervals, policy, removed=self.removed,
            kept_cross_kind=self.cross, kept_unknown=self.unknown,
        )

    def test_myice_training_does_not_remove_plan_game(self):
        game = make_event()
        self.assertEqual(self._resolve([game], [ET_IV]), [game])
        self.assertEqual(self.removed, [])
        self.assertEqual(self.cross, [game])

    def test_myice_training_removes_plan_training(self):
        training = make_event(is_game=False)
        self.assertEqual(self._resolve([training], [ET_IV]), [])
        self.assertEqual(self.removed, [training])

    def test_myice_game_does_not_remove_plan_training(self):
        training = make_event(is_game=False)
        self.assertEqual(self._resolve([training], [GAME_IV]), [training])
        self.assertEqual(self.cross, [training])

    def test_any_same_kind_overlap_supersedes(self):
        # A duty entry copies its game's exact slot, and a shared ET may sit
        # on top too - the myice game still replaces the plan game.
        out = self._resolve(
            [make_event()], [GAME_IV, iv("myice-ehc-game-duty-1-ab"), ET_IV])
        self.assertEqual(out, [])
        self.assertEqual(self.cross, [])

    def test_prep_and_duty_are_not_overlaps(self):
        training = make_event(is_game=False)
        out = self._resolve(
            [training], [iv("myice-ehc-game-prep-1"), iv("myice-ehc-game-duty-1-ab")])
        self.assertEqual(out, [training])
        self.assertEqual(self.cross, [])
        self.assertEqual(self.unknown, [])

    def test_unknown_keeps_and_is_reported(self):
        game = make_event()
        self.assertEqual(self._resolve([game], [iv("mih-ehc-PP1")]), [game])
        self.assertEqual(self.unknown, [(game, ["mih-ehc-PP1"])])
        self.assertEqual(self.cross, [])

    def test_cross_kind_plus_unknown_counts_as_cross_kind(self):
        game = make_event()
        self.assertEqual(self._resolve([game], [ET_IV, iv("mih-ehc-PP1")]), [game])
        self.assertEqual(self.cross, [game])
        self.assertEqual(self.unknown, [])

    def test_shadow_cross_kind_is_untouched(self):
        out = self._resolve([make_event()], [ET_IV], SHADOW)
        self.assertIsNone(out[0].color_id)
        self.assertEqual(out[0].notes, [])

    def test_shadow_same_kind_still_recolours(self):
        out = self._resolve([make_event()], [GAME_IV], SHADOW)
        self.assertEqual(out[0].color_id, "8")

    def test_all_day_fallback_is_replaced_by_a_myice_game(self):
        # A Wochenplan cell with no coded/timed session becomes an all-day
        # placeholder ("joint game whose time lives in another team's row"),
        # is_game=False. Its kind is unknown to us, so either real myice kind
        # replaces it - as before kinds existed - and it is no cross-kind keep.
        fallback = make_event(all_day=True, is_game=False)
        self.assertEqual(self._resolve([fallback], [GAME_IV]), [])
        self.assertEqual(self.removed, [fallback])
        self.assertEqual(self.cross, [])

    def test_all_day_fallback_is_replaced_by_a_myice_training(self):
        fallback = make_event(all_day=True, is_game=False)
        self.assertEqual(self._resolve([fallback], [ET_IV]), [])

    def test_all_day_fallback_ignores_prep_and_unknown(self):
        fallback = make_event(all_day=True, is_game=False)
        out = self._resolve([fallback], [iv("myice-ehc-game-prep-1"), iv("mih-ehc-PP1")])
        self.assertEqual(out, [fallback])
        self.assertEqual(self.unknown, [(fallback, ["mih-ehc-PP1"])])

    def test_label_drives_matching(self):
        labelled = iv("opaque-1", props={"kind": "game"})
        self.assertEqual(self._resolve([make_event()], [labelled]), [])


class ClassifyMihKindTest(unittest.TestCase):
    def test_uid_game(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-48977", {}), "game")

    def test_uid_training(self):
        self.assertEqual(classify_mih_kind("myice-ehc-training-48213", {}), "training")

    def test_uid_prep_under_game(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-prep-48977", {}), "prep")

    def test_uid_duty_under_game(self):
        self.assertEqual(
            classify_mih_kind("myice-ehc-game-duty-48977-a1b2c3", {}), "duty")

    def test_sihf_prefix_classifies_too(self):
        self.assertEqual(classify_mih_kind("myice-sihf-training-7", {}), "training")

    def test_no_kind_token_is_unknown(self):
        self.assertEqual(classify_mih_kind("mih-ehc-PP818426", {}), "unknown")

    def test_label_is_used(self):
        self.assertEqual(classify_mih_kind("anything-1", {"kind": "training"}), "training")

    def test_label_wins_over_disagreeing_uid(self):
        self.assertEqual(
            classify_mih_kind("myice-ehc-game-1", {"kind": "training"}), "training")

    def test_unrecognised_label_falls_back_to_uid(self):
        self.assertEqual(
            classify_mih_kind("myice-ehc-game-1", {"kind": "scrimmage"}), "game")


if __name__ == "__main__":
    unittest.main()
