# Game schedule: SIHF and the season Spielplan

The Wochenplan only covers a few weeks out, and its game rows are filled in by
hand, so home/away and the rink read from its layout are guesses. Each team's
**game schedule** fills both gaps. It comes from one of two sources:

- **SIHF game center** (preferred): set the team's `sihf` config
  (`team_id`, `league_id`, `region_id`, from the team page URL
  `www.sihf.ch/de/game-center/team/<league>-<region>-<team>`). The sync downloads
  the page's CSV export on every run. It lists league, Züri-Cup and exhibition
  games with home/away team, stadium (`Eishalle Deutweg` vs `Eishalle Deutweg
  Aussenfeld`) and status (`Wie geplant`, `Ende`, `Abgesagt`, `Abgebrochen`).
- **Spielplan PDF** (fallback): `Spielplan <team>.pdf` in `downloads/` (or the
  `spielplan` config key), used per `spielplan_mode` — `IGNORE`, `OPTIONAL`
  (default, use it if present) or `REQUIRE` (missing → loud error marker) — when
  the team has no `sihf` config or SIHF can't be read. It is a season-start
  snapshot: games moved later in the season still show their old date there, so
  it is never mixed into a working SIHF schedule.

Every good SIHF read is kept in the sync state (`sihf_cache`). If SIHF can't be
read (network, an HTML page instead of the CSV, a changed format, a CSV without
games), the run shows a `⚠️ FEHLER` marker and uses that last good copy, so an
outage changes nothing else on the calendar. Only without a saved copy (e.g.
`list_events.py`, or the very first run) does the PDF step in.

**SIHF is the primary source for games.** A SIHF game's calendar event is keyed
by its SIHF game id (`Event.identity`), so it is the same event from its first
appearance as a provisional game, through the week its Wochenplan arrives,
until the myice entry replaces it after the call-up. A moved start time or a
corrected detail updates it in place, and tombstones and `superseded` records
keep working.

## What the schedule does

For each team (`team_events.py`, run by `sync.py` and `list_events.py`):

- **Wochenplan games SIHF lists** (same day, nearest start time): the event is
  the SIHF game — type, home/away, opponent (SIHF's full name), place (the venue
  town for away games, `Aussenfeld` for a home game on the outdoor rink) and
  start time come from SIHF; the Wochenplan adds only garderobe and transport
  (which picks the 🚗/🚌/🚆 icon). A contradiction in the plan is noted in the
  description: `Wochenplan: 11:00`, `Wochenplan: Heimspiel`. A game SIHF lists as `Abgesagt` stays on the calendar
  as `❌ Abgesagt: …` in red (confirmed, never replaced by myice). Spielplan-PDF
  games never change a Wochenplan game.
- **Games on dates beyond the Wochenplan window** become tentative,
  **provisional** game entries (using `game_summary_format`). When that week's
  Wochenplan appears, its game takes over and the provisional one is reconciled
  away. Cancelled SIHF games are skipped.
- **Games in a week the Wochenplan covers, but without a Wochenplan game that
  day** (upcoming only):
  - from SIHF: created as a game with the note `Nicht im Wochenplan` — SIHF
    decides whether a game takes place;
  - from the PDF: a loud all-day `⚠️ Spiel evtl. abgesagt` marker — probably
    cancelled or moved, never silently dropped.

Preview the whole classification (match / missing / future / wp-only) without
writing anything with `verify_spielplan.py` (see [running.md](running.md)).

## Readers

- `sihf_schedule.py` reads the CSV by column name; the endpoint is the site's
  undocumented "Export" button, so any unexpected response raises and becomes a
  marker. Our side of each row is the team name present on every row (so a
  derby between two Winterthur teams is read correctly).
- `parse_spielplan.py` recovers the PDF's columns from the header word positions
  (the PDF is a fixed-column report, not a vector table).
