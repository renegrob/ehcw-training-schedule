"""Unit tests for sihf_schedule: reading the SIHF game-center CSV export into
ScheduledGames, and fetching it. All offline - the CSV is synthetic and
requests.get is mocked (CI has no network)."""

import unittest
from datetime import date
from unittest import mock

from scheduled_game import CANCELLED, PLAYED, SCHEDULED, SIHF
from sihf_schedule import fetch_sihf_csv, parse_sihf_csv, sihf_url

HEADER = ("Tag;Datum;Zeit;Home;Away;Resultat;Drittel;OT/SO;Status;Versch.;"
          "Stadion;Zus.;TV/Online;Id;Liga;Region;Phase")
ROWS = [
    "So;13.12.2026;17:00;Glarner EC;EHC Winterthur; 6:4; 2:1|2:2|2:1;;Wie geplant;False;"
    "GLKB Arena Glarus, 8750 Glarus GL;;RED;20270009263400;U14-A;Züri-Cup;Regular Season",
    "So;15.11.2026;11:00;EHC Winterthur;EHC Schaffhausen; 21:5; 1:1|1:1|1:1;;Ende;False;"
    "Eishalle Deutweg Aussenfeld, 8400 Winterthur ZH;;;20270009254264;U14-A;OS;Regular Season",
    "So;27.09.2026;14:45;EHC Urdorf;EHC Winterthur;;;;Abgesagt;False;"
    "Sportanlage Erlen AG, 8157 Dielsdorf ZH;;;20270009250103;U14-A;OS;Exhibition Games",
    "Sa;03.01.2027;;EHC Winterthur;EHC Winterthur I;;;;Wie geplant;False;"
    "Eishalle Deutweg;;;20270009999999;U14-A;OS;Exhibition Games",
]
CSV = "﻿" + "\r\n".join([HEADER, *ROWS]) + "\r\n"


def _by_date(games, day):
    return next(g for g in games if g.date == day)


class ParseSihfCsvTest(unittest.TestCase):
    def setUp(self):
        self.games = parse_sihf_csv(CSV, "EHC Winterthur")

    def test_away_game_with_town_and_zc_type(self):
        g = _by_date(self.games, date(2026, 12, 13))
        self.assertFalse(g.is_home)
        self.assertEqual(g.opponent, "Glarner EC")
        self.assertEqual(g.rink, "GLKB Arena Glarus")
        self.assertEqual(g.place, "Glarus GL")
        self.assertEqual(g.game_type, "ZC")
        self.assertEqual(g.time, "17:00")
        self.assertEqual(g.status, SCHEDULED)
        self.assertEqual(g.source, SIHF)
        self.assertEqual(g.game_id, "20270009263400")

    def test_outdoor_home_game(self):
        g = _by_date(self.games, date(2026, 11, 15))
        self.assertTrue(g.is_home)
        self.assertTrue(g.is_outdoor)
        self.assertEqual(g.status, PLAYED)
        self.assertEqual(g.game_type, "MS")

    def test_cancelled_exhibition(self):
        g = _by_date(self.games, date(2026, 9, 27))
        self.assertEqual(g.status, CANCELLED)
        self.assertEqual(g.status_raw, "Abgesagt")
        self.assertEqual(g.game_type, "FS")

    def test_derby_uses_the_team_name_present_in_every_row(self):
        g = _by_date(self.games, date(2027, 1, 3))
        self.assertTrue(g.is_home)
        self.assertEqual(g.opponent, "EHC Winterthur I")
        self.assertIsNone(g.time)
        self.assertEqual(g.rink, "Eishalle Deutweg")
        self.assertEqual(g.place, "")

    def test_html_instead_of_csv_raises(self):
        with self.assertRaises(ValueError):
            parse_sihf_csv("<!DOCTYPE html><html><body>Wartung</body></html>")

    def test_header_only_csv_raises(self):
        # A wrong team id or a changed export can return just the header; that
        # must not read as "no games" (which would delete every SIHF event).
        with self.assertRaisesRegex(ValueError, "keine Spiele"):
            parse_sihf_csv("\ufeff" + HEADER + "\r\n")

    def test_missing_column_raises(self):
        text = HEADER.replace("Stadion;", "") + "\r\n"
        with self.assertRaisesRegex(ValueError, "Stadion"):
            parse_sihf_csv(text)


class FetchSihfCsvTest(unittest.TestCase):
    def _response(self, status, content_type, text="x"):
        body = text.encode("utf-8")
        # requests decodes text/* without a charset as Latin-1 - as SIHF sends it.
        return mock.Mock(status_code=status, headers={"Content-Type": content_type},
                         content=body, text=body.decode("latin-1"))

    def test_fetch_returns_text(self):
        with mock.patch("sihf_schedule.requests.get",
                        return_value=self._response(200, "text/csv", CSV)) as get:
            self.assertEqual(fetch_sihf_csv(106189, 124, 2), CSV.lstrip("\ufeff"))
        self.assertEqual(get.call_args.args[0], sihf_url(106189, 124, 2))

    def test_fetch_decodes_utf8_without_charset(self):
        with mock.patch("sihf_schedule.requests.get",
                        return_value=self._response(200, "text/csv", CSV)):
            self.assertIn("Züri-Cup", fetch_sihf_csv(106189, 124, 2))

    def test_fetch_rejects_non_csv(self):
        with mock.patch("sihf_schedule.requests.get",
                        return_value=self._response(200, "text/html")):
            with self.assertRaises(RuntimeError):
                fetch_sihf_csv(106189, 124, 2)

    def test_fetch_rejects_http_error(self):
        with mock.patch("sihf_schedule.requests.get",
                        return_value=self._response(503, "text/html")):
            with self.assertRaises(RuntimeError):
                fetch_sihf_csv(106189, 124, 2)


if __name__ == "__main__":
    unittest.main()
