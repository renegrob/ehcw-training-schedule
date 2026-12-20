# SIHF game center as the source of game details — design

Status: draft for approval (2026-12-20)

## Intent

The Wochenplan's game rows are filled in by hand, and the layout conventions
(which row holds the code, whether a transport is noted) depend on who enters
them. Home/away and the rink derived from them are therefore unreliable: the
U14 A game vs Glarus on 13.12.2026 had no transport and was shown as a home
game, but it was away. The SIHF game center publishes every official game of a
team (league "OS", Züri-Cup, exhibition) with home and away team, the exact
stadium — including `Eishalle Deutweg Aussenfeld` for the outdoor rink — and a
status (`Wie geplant`, `Ende`, `Abgesagt`, `Abgebrochen`).

For every game that is on SIHF, SIHF decides the game's details. The Wochenplan
keeps the trainings and any game SIHF does not list.

## Goals

- For a Wochenplan game that SIHF also lists: home/away, opponent, location
  (venue town, or "Aussenfeld" at home) and start time come from SIHF.
- **SIHF wins on conflicts** (user decision): a different start time on SIHF
  moves the event; a game SIHF marks `Abgesagt` is shown as cancelled. Every
  such override is noted in the event description, e.g. `Wochenplan: 11:00`.
- Beyond the Wochenplan weeks, SIHF provides the provisional future games that
  the season Spielplan PDF provides today, now including Züri-Cup and
  exhibition games.
- The season Spielplan PDF stays as a second, independent source, used only
  when SIHF is not configured for a team or cannot be read (see Merge).
- Two **separate reader modules** (SIHF, Spielplan PDF) and one **combining
  layer** above them (user decision), following SOLID, in particular the
  Single Responsibility Principle.

## Non-goals

- No change to trainings, Förder sessions, free-skates or the myice overlap
  logic.
- No SIHF data for teams without a configured SIHF team.
- No scraping of the HTML page; only the CSV export is used.
- No results/scores on the calendar.

## Anti-goals

- A SIHF outage must never silently change the calendar: it shows a visible
  `⚠️ FEHLER` marker, and the sync carries on with the Wochenplan (and PDF)
  as today.
- No duplicate events: a game present in both readers, or in the Wochenplan
  and a reader, yields exactly one calendar event.
- Tests must not need the network or gitignored files (CI has neither).

## Constraints

- Project invariants in `.claude/rules/invariants.md` (fail loud, idempotency,
  `source=ehcw-trainings` scoping, past events untouched, tentative vs
  confirmed, like replaces like). The rule "The Wochenplan is authoritative over
  the Spielplan" is replaced by: *SIHF decides the details of games it lists;
  the Wochenplan decides trainings and is authoritative over the Spielplan
  PDF.*
- The event UID hashes source week, day, start time and type
  (`sync._uid`). It does not include place or opponent, so changing those
  updates an event in place. A changed start time gives a new UID; the old
  event is reconciled away (existing behaviour).
- Runs on Lambda (ephemeral disk, internet egress already used for the
  Wochenplan download and Google). `requests` is already a dependency.

## The SIHF export

`GET https://www.sihf.ch/umbraco/GameCenter/Team/ExportSchedule?teamId=<id>&leagueId=<id>&regionId=<id>&format=Csv&languageCode=de`

- No login or cookies; returns `text/csv`, UTF-8 with BOM, `;`-separated, CRLF.
- Header: `Tag;Datum;Zeit;Home;Away;Resultat;Drittel;OT/SO;Status;Versch.;Stadion;Zus.;TV/Online;Id;Liga;Region;Phase`
- `Datum` `dd.mm.yyyy`, `Zeit` `HH:MM`, `Stadion` e.g.
  `Eishalle Deutweg Aussenfeld, 8400 Winterthur ZH`, `Region` e.g. `OS`,
  `Züri-Cup`, `ZS`, `Phase` e.g. `Regular Season`, `Exhibition Games`.
- A rescheduled game can appear twice on the same day, once `Abgesagt` and once
  with the new state (seen: U14 A, 27.09.2026).
- Without a `season` parameter it returns the current season.
- The IDs come from the team page URL:
  `/de/game-center/team/<leagueId>-<regionId>-<teamId>`, e.g.
  `124-2-106189` → league 124, region 2, team 106189.
- Undocumented endpoint behind the site's "Export" button; may change without
  notice (hence fail loud).

## Completeness check (2026-12-20)

- The CSV export lists the same games as the SIHF team page, including
  cancelled rows.
- Every Wochenplan game on disk for U14 A (14) and U14 Top (15) is in the CSV
  with the same date and start time.
- The Spielplan PDFs contain two games per team that the CSV lacks or lists
  differently; all are later reschedules (moved date or start time), so SIHF
  is the more current source.
- Not on SIHF by nature: games that are not registered with the federation,
  e.g. club tournaments with "Diverse Teams" (seen for U9/U12). Those stay
  Wochenplan-only, which the design already handles (unmatched Wochenplan
  games keep today's rules).

## No change tracking

The export sends `Cache-Control: public,max-age=300` and no `ETag` or
`Last-Modified`, so a conditional request is not possible; detecting "no
change" would mean storing a hash of the CSV in the sync state. Not worth it:
the CSV is ~5 KB, one request per team and run (three runs a day), parsed in
milliseconds, and `reconcile` already writes only events that changed. A
stored hash would save almost nothing and add state that can go stale.

## Approaches considered

1. **Reuse the Spielplan path.** SIHF rows become the PDF's game records and
   flow through the existing supplement; one new step overrides matched
   Wochenplan games. Least new code, but source selection, PDF finding/parsing
   and classification stay tangled in `spielplan_supplement`.
2. **Separate SIHF module next to the Spielplan code.** Clean separation, but
   the "future game / probable cancellation" logic would be duplicated and the
   two sources would emit overlapping provisional games.
3. **Two readers + a combining layer (chosen by the user).** Each reader only
   turns its source into neutral game records. One module combines the sources
   into a single game schedule; separate modules apply that schedule to the
   Wochenplan games and fill the weeks beyond it. Slightly more modules, but
   each has one reason to change, and a third source later is one more reader.
4. **Subscribe to SIHF's ICS feed** — ruled out: no separate home/away or status
   fields, and a second calendar would not merge with the Wochenplan events or
   the myice handling.

## Design

### Modules (one responsibility each)

| Module | Responsibility | Changes when … |
|---|---|---|
| `scheduled_game.py` (new) | `ScheduledGame` record and status constants — the neutral shape both readers produce | the shared game data changes |
| `parse_spielplan.py` (existing reader) | Spielplan PDF → `ScheduledGame`s | the PDF layout changes |
| `sihf_schedule.py` (new reader) | SIHF CSV text → `ScheduledGame`s (`parse_sihf_csv`), and fetching that text (`fetch_sihf_csv`) | the SIHF export changes |
| `game_schedule.py` (new, combining layer) | per team: run the configured readers, merge their games into one list, turn reader failures into error markers | source selection or merge rules change |
| `game_details.py` (new) | apply schedule games to matching Wochenplan games (SIHF wins, flag differences, cancelled state) | the override rules change |
| `spielplan_events.py` (slimmed) | from a `ScheduledGame` list: provisional games beyond the Wochenplan window and probable-cancellation markers | gap-filling rules change |
| `sync.py` | orchestration only: extract → schedule → details → supplement → myice → cancellations → reconcile | the pipeline order changes |

Readers know nothing about the Wochenplan, the calendar or each other. The
combining layer knows nothing about CSV or PDF layout. `sync.py` gets one call
per step and no new logic.

### `ScheduledGame`

`SpielplanGame` is renamed to `ScheduledGame` and moved to
`scheduled_game.py`, with these fields added:

- `source: str` — `"SIHF"` or `"Spielplan"`; used for precedence and shown in
  descriptions (`Quelle: SIHF`).
- `status: str` — `SCHEDULED` (default), `CANCELLED` (`Abgesagt`), `PLAYED`
  (`Ende`), `ABANDONED` (`Abgebrochen`); unknown strings map to `SCHEDULED`
  and are kept in `status_raw`.
- `status_raw: str`
- `is_outdoor: bool` — stadium name contains "Aussenfeld" (case-insensitive).

Existing fields keep their meaning: `rink` = stadium name (before the comma),
`place` = town (after the postcode, canton kept, as the PDF does), `group`,
`game_type` (`ZC` when the SIHF region is `Züri-Cup`, `FS` for
`Exhibition Games`, else `MS`), `round` (`None` from SIHF). The PDF reader sets
`source="Spielplan"`, `status=SCHEDULED`, `is_outdoor` from its rink name.

### SIHF reader (`sihf_schedule.py`)

- `fetch_sihf_csv(team_id, league_id, region_id, timeout=30) -> str` — one
  `requests.get`, raises on a non-200 or non-CSV response. Generic
  `User-Agent` (no personal data).
- `parse_sihf_csv(text, club_name) -> list[ScheduledGame]` — pure, offline;
  strips the BOM, uses `csv` with `;`, finds columns by header name (not
  position), raises a clear error if a required column is missing. `is_home`
  = the home team name starts with `club_name` (SIHF names our teams
  "EHC Winterthur" and "EHC Winterthur I"); a row where neither side matches
  is skipped. `game_id` = SIHF `Id`.

### Combining layer (`game_schedule.py`)

`build_schedule(config, download_dir) -> (games, error_events, stats)`:

- Runs the SIHF reader if the team has an `sihf` config, and the PDF reader per
  the existing `spielplan_mode` (`IGNORE`/`OPTIONAL`/`REQUIRE`, unchanged).
- A failing reader (network, HTTP, missing column, unreadable PDF) becomes a
  `⚠️ FEHLER` error event naming the source and the reason; the other source
  still contributes. Never raises.
- **Merge:** when SIHF was read successfully, its games are the schedule and
  PDF games are not added. The PDF is a season-start snapshot: in the
  2026/27 PDFs, the games SIHF lacks are exactly games that were later moved
  (U14 A 08.11. → 11.11., U14 Top 01.03. → 28.02.), so adding them would
  create stale duplicates. When SIHF is not configured or could not be read,
  the PDF games are the schedule (= today's behaviour, plus the error marker
  on a SIHF failure).
- Duplicate SIHF rows for the same date: a non-cancelled row wins over a
  `CANCELLED` one (the 27.09. case); two non-cancelled rows on one date are
  both kept.
- Stats for the run log: `sihf_games`, `spielplan_games`, `sihf_error`, ….

### Applying details to Wochenplan games (`game_details.py`)

`apply_game_details(wp_events, games) -> (events, stats)`:

- Only games with `source == "SIHF"` override; PDF games never change a
  Wochenplan event (Wochenplan stays authoritative over the PDF).
- **Matching:** a Wochenplan game (`is_game`, not an error) matches the SIHF
  game on the same date; with several SIHF games that day, the one with the
  nearest start time. Each SIHF game matches at most one Wochenplan game.
- **On a match:**
  - `is_home`, `opponent`, start time from SIHF (end recomputed with the default
    game duration, as for any game that only lists a start).
  - `place`: away → the town (as provisional Spielplan games do today); home →
    `"Aussenfeld"` when `is_outdoor`, else empty.
  - Summary rebuilt with the team's `game_summary_format` (so 🏠/🚗/🚆 and
    `{place}` follow).
  - Garderobe, transport and the activity code stay from the Wochenplan.
  - Notes: `Ort: <stadium, town>`, `Quelle: SIHF`, and one line per field that
    differed from the Wochenplan, e.g. `Wochenplan: 11:00`,
    `Wochenplan: Heimspiel`, `Wochenplan: vs Glarus`.
  - SIHF `CANCELLED`: the event stays at its time but is shown as cancelled —
    summary prefixed `❌ Abgesagt:`, Tomato colour, confirmed, not
    myice-replaceable (a cancelled game must not be "replaced" by a myice
    entry), note `Laut SIHF abgesagt`.
- Unmatched Wochenplan games keep today's layout rules (transport/venue for
  home/away, Feld for the outdoor rink).
- Events must be rebuilt through `extract_events._make_event` (or a small public
  helper extracted from it), not by mutating summary strings, so the summary
  format stays the single source of truth for titles.

### Beyond and inside the Wochenplan window (`spielplan_events.py`)

`schedule_supplement(config, games, wp_events, covered, today) -> (events, stats)`
replaces `spielplan_supplement` and no longer finds or parses files:

- Game on a date beyond the Wochenplan window → provisional tentative game, as
  today. `CANCELLED` games are skipped. `PLAYED`/`ABANDONED` are past anyway
  (past events are left alone).
- Game in a covered week, no Wochenplan game that day:
  - from **SIHF** and not cancelled → created as a regular tentative game with
    note `Nicht im Wochenplan` (SIHF wins on whether it takes place);
  - from the **PDF** → the existing `⚠️ Spiel evtl. abgesagt` marker (unchanged).
- Description says `Quelle: SIHF` or `Quelle: Spielplan`.

### Configuration

Per team in `sync_configs_example.py` (documented there first):

```python
"sihf": {"team_id": 106189, "league_id": 124, "region_id": 2},
```

Absent → no SIHF for that team (today's behaviour). `club_name` (existing,
default "EHC Winterthur") is used for both readers.

### Other touch points

- `verify_spielplan.py`: compares Wochenplan games against the combined
  schedule and prints each game's source.
- `lambda_function.py`: no change needed beyond what `sync.py` does; the S3
  Spielplan pull stays for the PDF fallback.
- Docs: `docs/spielplan.md` (sources, merge, SIHF wins), `docs/architecture.md`
  (chain: extract → schedule → details → supplement → …),
  `docs/configuration.md`, `.claude/rules/invariants.md` (the amended rule).

## Testing

All offline (CI has no network or gitignored files):

- `parse_sihf_csv` with a synthetic CSV covering BOM, home/away for both club
  name variants, `Aussenfeld`, each status, the duplicate cancelled row, a
  missing column (error).
- `build_schedule` with fake readers: SIHF games only when SIHF succeeds (no
  PDF games added), PDF games when SIHF is unconfigured or fails, error marker
  on failure, `spielplan_mode` behaviour unchanged.
- `apply_game_details`: home/away and opponent override (the Glarus case),
  time conflict moves the event and notes it, cancelled presentation, outdoor
  home game place, unmatched games untouched, PDF games never override.
- `schedule_supplement`: future games, SIHF-only covered game created, PDF
  marker unchanged, cancelled future game skipped.
- Existing `test_spielplan_events.py` / `test_parse_spielplan.py` adapted to the
  rename, coverage kept.

## Left to the builder

- Exact names of helpers and stats keys.
- Whether `_make_event` is made public or wrapped.
- Request timeout/retry (one try is enough; failure is loud anyway).

## Revision 2026-12-20 (after implementation, user decision)

- **SIHF is the primary source for games.** A Wochenplan game SIHF lists becomes
  the SIHF game: its calendar identity is the SIHF game id
  (`Event.identity = "SIHF/<team>/<game id>"`, used by `sync._uid`), and type,
  home/away, opponent, place and start time come from SIHF. The Wochenplan adds
  only garderobe and transport. So a game is one calendar event from its
  provisional appearance until the myice entry replaces it after the call-up.
  This replaces "Garderobe, transport and the activity code stay from the
  Wochenplan" and the Wochenplan-based identity.
- **No opponent difference note:** SIHF's full name ("Glarner EC") is the
  precise one; only start-time and home/away contradictions are noted.
- **SIHF outage:** the last good SIHF CSV is kept in the sync state
  (`sihf_cache`) and used when SIHF fails (marker shown); the PDF steps in only
  without a saved copy. A CSV without games is a failure.
