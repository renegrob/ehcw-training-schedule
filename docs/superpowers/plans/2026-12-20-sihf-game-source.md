# SIHF Game Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Use the SIHF game-center CSV as the source of game details (home/away, opponent, stadium incl. Aussenfeld, time, cancellation) for every game it lists, with the Spielplan PDF as fallback.

**Architecture:** Two independent readers (`parse_spielplan.py`, new `sihf_schedule.py`) produce a neutral `ScheduledGame`. `game_schedule.py` picks/combines the sources per team; `game_details.py` applies SIHF details to matching Wochenplan games; `spielplan_events.py` fills days outside the Wochenplan. `team_events.py` runs that chain for one team so `sync.py` and `list_events.py` share it.

**Tech Stack:** Python 3.12, uv, unittest, `requests` (already a dependency), stdlib `csv`.

**Spec:** `docs/superpowers/specs/2026-12-20-sihf-game-source-design.md`

## Global Constraints

- Run tests with `uv run python -m unittest discover -s . -p "test_*.py"`; every task ends green.
- No network and no gitignored files in tests (CI has neither): SIHF tests use synthetic CSV text, `fetch_sihf_csv` is tested with `requests.get` mocked.
- No new dependencies; `requirements.txt` stays unchanged.
- Fail loud: any reader failure becomes an `extract_events._error_event` marker; nothing raises out of the schedule/details/supplement steps.
- Event UIDs (`sync._uid`) are unchanged; do not touch `_uid`.
- New config fields go into `sync_configs_example.py` first; never edit or commit `sync_configs.py`.
- SIHF URL: `https://www.sihf.ch/umbraco/GameCenter/Team/ExportSchedule?teamId=<id>&leagueId=<id>&regionId=<id>&format=Csv&languageCode=de`, generic `User-Agent: ehcw-trainings-sync`, timeout 30 s.
- CSV columns used (by header name): `Datum`, `Zeit`, `Home`, `Away`, `Status`, `Stadion`, `Id`, `Region`, `Phase`.
- Status map: `Abgesagt`→`CANCELLED`, `Ende`→`PLAYED`, `Abgebrochen`→`ABANDONED`, anything else (`Wie geplant`, empty, unknown)→`SCHEDULED`.
- Game type: Region `Züri-Cup`→`ZC`; Phase `Exhibition Games`→`FS`; else `MS`.
- Outdoor: stadium contains `aussenfeld` (case-insensitive) → `is_outdoor`; home place `"Aussenfeld"` (`extract_events.OUTDOOR_PLACE`).
- Cancelled presentation: summary prefix `❌ Abgesagt: `, `color_id="11"`, `myice_replaceable=False`, note `Laut SIHF abgesagt`.
- Notes: `Quelle: SIHF` / `Quelle: Spielplan`; overrides noted as `Wochenplan: <old time>`, `Wochenplan: Heimspiel`/`Wochenplan: Auswärtsspiel`, `Wochenplan: vs <old opponent>`; SIHF game in a covered week without Wochenplan game: `Nicht im Wochenplan`.

## Review Focus

1. A SIHF response that is HTTP 200 but HTML (maintenance/error page) must be a failure with a marker, not "zero games" — test in Task 2.
2. A CSV game between two Winterthur teams (both sides start with "EHC Winterthur"): our side must be the team name that appears in every row, not the club prefix — test in Task 2.
3. A SIHF row with empty `Zeit`: the game still matches by date, and the Wochenplan time is kept (never overwritten with nothing) — test in Task 5.
4. SIHF unreachable for one run: the calendar keeps Wochenplan games with today's rules plus one `⚠️ FEHLER` marker; no provisional SIHF games deleted silently beyond what the PDF fallback restores — test in Task 3 (PDF used) and Task 6 (marker reaches the event list).
5. A stadium string without a comma or postcode: `rink` = whole string, `place` = "" and nothing crashes — test in Task 2.

---

### Task 1: Neutral `ScheduledGame` record

Behaviour-preserving rename so both readers share one type.

**Files:**
- Create: `scheduled_game.py`
- Modify: `parse_spielplan.py` (remove `SpielplanGame`, build `ScheduledGame`), `spielplan_events.py`, `verify_spielplan.py`, `test_spielplan_events.py`, `test_parse_spielplan.py` (imports/constructors only)

**Interfaces:**
- Produces:
  - `scheduled_game.SCHEDULED, CANCELLED, PLAYED, ABANDONED` (str constants with those values)
  - `scheduled_game.SIHF = "SIHF"`, `scheduled_game.SPIELPLAN = "Spielplan"`
  - `@dataclass ScheduledGame`: the existing `SpielplanGame` fields unchanged (`game_id, date, time, weekday, round, group, is_home, home_team, away_team, opponent, rink, place, game_type, source_name`) plus `source: str = SPIELPLAN`, `status: str = SCHEDULED`, `status_raw: str = ""`, `is_outdoor: bool = False`.
  - `parse_spielplan.Spielplan.games: list[ScheduledGame]`

- [ ] **Step 1: Write the failing test** in `test_parse_spielplan.py`:

```python
def test_rows_are_scheduled_games_from_the_pdf_source(self):
    game = _parse_row(HOME_ROW, "EHC Winterthur", "Spielplan U14 A.pdf")
    self.assertIsInstance(game, ScheduledGame)
    self.assertEqual((game.source, game.status), (SPIELPLAN, SCHEDULED))
```
(`HOME_ROW` is the existing fixture in `test_parse_spielplan.py`.)

- [ ] **Step 2: Run it, expect ImportError on `scheduled_game`.**
- [ ] **Step 3: Create `scheduled_game.py`; make `_parse_row` return `ScheduledGame(..., is_outdoor="aussenfeld" in rink.lower())`; replace every `SpielplanGame` reference.**
- [ ] **Step 4: Run all tests — PASS, no other test changed in behaviour.**
- [ ] **Step 5: Commit** `Introduce ScheduledGame as the shared game record`.

### Task 2: SIHF reader

**Files:**
- Create: `sihf_schedule.py`, `test_sihf_schedule.py`

**Interfaces:**
- Consumes: `ScheduledGame`, constants (Task 1)
- Produces:
  - `parse_sihf_csv(text: str, club_name: str = DEFAULT_CLUB_NAME) -> list[ScheduledGame]` — raises `ValueError` naming a missing required column or when the text is not the CSV (no header line with `Datum`).
  - `fetch_sihf_csv(team_id: int, league_id: int, region_id: int, timeout: int = 30) -> str` — raises `RuntimeError` on non-200 or a `Content-Type` that is not `text/csv`.
  - `sihf_url(team_id, league_id, region_id) -> str`

Our side of each row: the name occurring in every row's Home/Away (the CSV is one team's schedule); if no single name occurs in every row, fall back to "starts with `club_name`". `is_home` = our name is `Home`; `opponent` = the other side. `rink` = stadium before the first comma; `place` = text after the comma with a leading 4-digit postcode removed (`"8750 Glarus GL"` → `"Glarus GL"`). Dates `dd.mm.yyyy` → `date`; empty `Zeit` → `None`. `source=SIHF`, `source_name="SIHF"`, `group=f"{Region} {Phase}"`, `weekday=Tag`, `round=None`.

- [ ] **Step 1: Write the failing tests** with a module-level synthetic CSV (BOM, CRLF, `;`, the real header) of these rows:
  - `So;13.12.2026;17:00;Glarner EC;EHC Winterthur;…;Wie geplant;…;GLKB Arena Glarus, 8750 Glarus GL;…;20270009263400;U14-A;Züri-Cup;Regular Season`
  - `So;15.11.2026;11:00;EHC Winterthur;EHC Schaffhausen;…;Ende;…;Eishalle Deutweg Aussenfeld, 8400 Winterthur ZH;…;OS;Regular Season`
  - `So;27.09.2026;14:45;EHC Urdorf;EHC Winterthur;…;Abgesagt;…;Sportanlage Erlen AG, 8157 Dielsdorf ZH;…;OS;Exhibition Games`
  - `Sa;03.01.2027;;EHC Winterthur;EHC Winterthur I;…;Wie geplant;…;Eishalle Deutweg;…;OS;Exhibition Games` (derby, no time, no comma)

  Tests:
  - `test_away_game_with_town_and_zc_type`: Glarus row → `is_home False`, `opponent "Glarner EC"`, `rink "GLKB Arena Glarus"`, `place "Glarus GL"`, `game_type "ZC"`, `time "17:00"`, `status SCHEDULED`, `source SIHF`.
  - `test_outdoor_home_game`: Schaffhausen → `is_home True`, `is_outdoor True`, `status PLAYED`, `game_type "MS"`.
  - `test_cancelled_exhibition`: Urdorf → `status CANCELLED`, `status_raw "Abgesagt"`, `game_type "FS"`.
  - `test_derby_uses_the_team_name_present_in_every_row`: derby row → `is_home True`, `opponent "EHC Winterthur I"`, `time None`, `rink "Eishalle Deutweg"`, `place ""`.
  - `test_html_instead_of_csv_raises`: `parse_sihf_csv("<!DOCTYPE html>…")` raises `ValueError`.
  - `test_missing_column_raises`: header without `Stadion` → `ValueError` mentioning `Stadion`.
  - `test_fetch_rejects_non_csv` / `test_fetch_returns_text`: `mock.patch("sihf_schedule.requests.get")` returning status 200 + `text/html` → `RuntimeError`; `text/csv; charset=utf-8` → returns `.text`; assert the called URL equals `sihf_url(106189, 124, 2)`.
- [ ] **Step 2: Run `uv run python -m unittest test_sihf_schedule` — FAIL (module missing).**
- [ ] **Step 3: Implement `sihf_schedule.py`** (`csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";")`).
- [ ] **Step 4: Run — PASS; full suite green.**
- [ ] **Step 5: Commit** `Add SIHF game-center CSV reader`.

### Task 3: Combining layer

Moves source selection out of `spielplan_events.py`.

**Files:**
- Create: `game_schedule.py`, `test_game_schedule.py`
- Modify: `spielplan_events.py` (move `find_spielplan`, the mode constants and mode validation to `game_schedule.py`; keep `covered_dates` and `_town` where they are)

**Interfaces:**
- Consumes: `parse_spielplan`, `parse_sihf_csv`, `fetch_sihf_csv` (Tasks 1–2)
- Produces:
  - `game_schedule.IGNORE, OPTIONAL, REQUIRE, DEFAULT_MODE`, `find_spielplan(team, config, download_dir) -> Path | None` (moved unchanged)
  - `build_schedule(config: dict, download_dir: Path = DOWNLOAD_DIR, fetch=fetch_sihf_csv) -> tuple[list[ScheduledGame], list[Event], dict]` — games, error markers, stats. Never raises.

Rules (from the spec): SIHF configured (`config["sihf"]` with `team_id`, `league_id`, `region_id`) and read OK → its games only, PDF not read into the schedule. SIHF unconfigured or failed → PDF per `spielplan_mode` exactly as today (IGNORE / OPTIONAL / REQUIRE incl. existing error texts). SIHF failure → `_error_event(f"SIHF/{team_slug}", None, f"SIHF-Spielplan nicht lesbar: {exc}")`. Same-date SIHF rows: drop a `CANCELLED` row when a non-cancelled row exists that date. Stats keys: `schedule_source` (`"SIHF"`, `"Spielplan"` or `None`), `spielplan` (PDF filename or `None`), `spielplan_mode`, `sihf_games`, `sihf_error` (only on failure), `error` (as today for PDF problems).

- [ ] **Step 1: Write failing tests** (fake `fetch` returning the Task 2 CSV text or raising; PDF via `mock.patch.object(game_schedule, "parse_spielplan")` + a touched temp file as in `test_spielplan_events._synthetic_spielplan`):
  - `test_sihf_games_only_when_sihf_succeeds`: both configured → `schedule_source "SIHF"`, no game with `source SPIELPLAN`.
  - `test_pdf_fallback_and_marker_when_sihf_fails`: fetch raises `RuntimeError("503")` → PDF games returned, exactly one error event whose summary contains `SIHF`.
  - `test_pdf_when_sihf_not_configured`: no `sihf` key → PDF games, no markers.
  - `test_cancelled_duplicate_dropped`: CSV with an `Abgesagt` and a `Ende` row on 27.09. → one game that day, status `PLAYED`.
  - `test_require_mode_missing_pdf_still_errors`: no `sihf`, `spielplan_mode "REQUIRE"`, no PDF → existing "erforderlich, aber nicht gefunden" marker.
- [ ] **Step 2: Run — FAIL.**
- [ ] **Step 3: Implement `game_schedule.py`; move the mode/finder code; update `verify_spielplan.py` imports of `find_spielplan`.**
- [ ] **Step 4: Run — PASS (existing mode tests in `test_spielplan_events.py` move to `test_game_schedule.py` with the code; say which test now covers each moved case in the commit message).**
- [ ] **Step 5: Commit** `Add game_schedule combining SIHF and Spielplan sources`.

### Task 4: Supplement works on a game list

**Files:**
- Modify: `spielplan_events.py`, `test_spielplan_events.py`

**Interfaces:**
- Consumes: `ScheduledGame` list from `build_schedule` (Task 3)
- Produces: `schedule_supplement(config: dict, games: list[ScheduledGame], wp_events: list[Event], covered: set[date], today: date) -> tuple[list[Event], dict]` replacing `spielplan_supplement`. Stats keys `spielplan_future`, `spielplan_cancelled`, `spielplan_covered`, plus `sihf_added` (SIHF games created inside covered weeks). Event `source` = `f"{g.source_name}/{team_slug}"` (unchanged for PDF games).

Rules: date has a Wochenplan game → skip (details are Task 5's job). Beyond the covered window → provisional game as today, `CANCELLED` skipped. Covered, no Wochenplan game, `date >= today`: SIHF + not cancelled → game via `_game_event` with extra note `Nicht im Wochenplan`; SIHF cancelled → nothing; PDF → existing `_cancellation_marker`. `_game_event` notes end with `Quelle: SIHF` or keep `Provisorisch (aus Spielplan)` for PDF; home SIHF game with `is_outdoor` → place `OUTDOOR_PLACE`.

- [ ] **Step 1: Adapt existing tests to call `schedule_supplement(cfg, SYNTHETIC_GAMES, …)` directly (no file patching), and add:**
  - `test_sihf_game_in_covered_week_is_created`: SIHF game on a covered date, no WP game → one game event, note `Nicht im Wochenplan`, no `⚠️` marker.
  - `test_cancelled_future_game_skipped`: SIHF `CANCELLED` beyond window → no event.
  - `test_outdoor_home_future_game_place`: SIHF home `is_outdoor` → `place == "Aussenfeld"`.
- [ ] **Step 2: Run — FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run — PASS.**
- [ ] **Step 5: Commit** `Fill days outside the Wochenplan from the combined schedule`.

### Task 5: Apply SIHF details to Wochenplan games

**Files:**
- Create: `game_details.py`, `test_game_details.py`

**Interfaces:**
- Consumes: `ScheduledGame`; `extract_events._make_event`, `OUTDOOR_PLACE`, `DEFAULT_*` labels; `spielplan_events._town`
- Produces: `apply_game_details(config: dict, wp_events: list[Event], games: list[ScheduledGame]) -> tuple[list[Event], dict]` — same length and order as `wp_events`; stats `sihf_matched`, `sihf_overrides` (events where any field differed), `sihf_cancelled`.

Rules: only `source == SIHF` games; only `is_game and not is_error` events. Match same date, nearest start time (minutes; a side without time counts as distance 0), each SIHF game used once. On match rebuild via `_make_event` with: Wochenplan `type`, `type_full`, garderobe, transport, notes (+ new notes); SIHF `is_home`, `opponent`, `time` (keep WP time when SIHF time is `None`; end = `None` so the default duration applies); place = `_town(g.place)` away, `OUTDOOR_PLACE` home+outdoor, else `""`; `game_summary_format` and labels from `config` as `extract_events` uses them. Notes: `Ort: {rink}, {place}` (omit empty parts), `Quelle: SIHF`, then the `Wochenplan: …` difference lines. `CANCELLED`: `dataclasses.replace` the rebuilt event with `summary="❌ Abgesagt: " + summary`, `color_id="11"`, `myice_replaceable=False`, note `Laut SIHF abgesagt`.

- [ ] **Step 1: Write failing tests** (WP events built with `test_helpers.build_week`/`cells` + `extract_events`, config `{**CONFIG, "game_summary_format": "{home_away} {type} vs {opponent} {place}"}`):
  - `test_glarus_becomes_away`: WP `cells(…, ("", "", ""), ("Glarus", "", ""), ("ZC 1700", "", ""))` + SIHF Glarus away game → `is_home False`, `opponent "Glarner EC"`, `place "Glarus"`, summary starts with `🚗`, notes contain `Ort: GLKB Arena Glarus, Glarus GL`, `Wochenplan: Heimspiel` and `Quelle: SIHF`.
  - `test_sihf_time_wins_and_is_noted`: WP `MS 1100`, SIHF `11:15` → `time_start "11:15"`, note `Wochenplan: 11:00`.
  - `test_missing_sihf_time_keeps_wochenplan_time`: SIHF `time None` → `time_start "11:00"`, no time note.
  - `test_cancelled_game_presentation`: SIHF `CANCELLED` → summary starts `❌ Abgesagt: `, `color_id "11"`, `myice_replaceable False`.
  - `test_outdoor_home_game_place`: SIHF home `is_outdoor` → `place "Aussenfeld"`.
  - `test_pdf_games_and_trainings_untouched`: a `SPIELPLAN` game on the same date and a training event → returned unchanged (`is`-identical).
  - `test_two_games_same_day_match_by_time`: WP games 10:00 and 17:00, SIHF 17:00 Glarus → only the 17:00 event changes.
- [ ] **Step 2: Run — FAIL.**
- [ ] **Step 3: Implement `game_details.py`.**
- [ ] **Step 4: Run — PASS.**
- [ ] **Step 5: Commit** `Apply SIHF game details to Wochenplan games`.

### Task 6: One pipeline for sync and preview

**Files:**
- Create: `team_events.py`, `test_team_events.py`
- Modify: `sync.py:364-375`, `list_events.py:55-85`, `verify_spielplan.py` (compare against `build_schedule` games; print `g.source`), `test_sync.py:386` (patch `team_events`/`build_team_events` instead of `spielplan_supplement`)

**Interfaces:**
- Consumes: `safe_extract`, `build_schedule`, `apply_game_details`, `schedule_supplement`, `covered_dates`
- Produces: `build_team_events(config: dict, pdfs: list[Path], today: date, download_dir: Path = DOWNLOAD_DIR) -> tuple[list[Event], dict]` — Wochenplan events (details applied) + schedule error markers + supplement events; merged stats.

- [ ] **Step 1: Write failing test** `test_marker_and_details_reach_the_event_list`: patch `team_events.safe_extract` to return the Glarus WP game and `team_events.build_schedule` to return `([sihf_glarus], [marker], {"schedule_source": "SIHF"})` → result contains the marker and the Glarus event with `is_home False`; stats include `schedule_source`.
- [ ] **Step 2: Run — FAIL.**
- [ ] **Step 3: Implement; replace the extract+supplement block in `sync.sync_team` and `list_events.main` with `build_team_events`; `list_events` prints `stats["schedule_source"]` instead of the Spielplan filename.**
- [ ] **Step 4: Run full suite — PASS; then `uv run python list_events.py` and check Wochenplan-50 in `events.txt`: with the real `sync_configs.py` lacking `sihf`, output equals today's (PDF path).**
- [ ] **Step 5: Commit** `Run extract, schedule, details and supplement through one pipeline`.

### Task 7: Config and docs

**Files:**
- Modify: `sync_configs_example.py` (document `sihf` next to `spielplan_mode`, example `"sihf": {"team_id": 106189, "league_id": 124, "region_id": 2}` with how to read the IDs from the team URL `…/team/<league>-<region>-<team>`), `docs/spielplan.md` (sources, PDF fallback, SIHF wins, `❌ Abgesagt`, `Nicht im Wochenplan`), `docs/architecture.md` (chain: fetch → parse → extract → schedule → details → supplement → reconcile → sync), `docs/configuration.md`, `.claude/rules/invariants.md` (replace the last bullet with: *SIHF decides the details of games it lists; the Wochenplan decides trainings and is authoritative over the Spielplan PDF.*), `CLAUDE.md` (architecture line if it names the chain)

- [ ] **Step 1: Edit the files.**
- [ ] **Step 2: Run** `uv run python -m py_compile *.py` **and the full suite — PASS.**
- [ ] **Step 3: Verify end to end locally:** add `sihf` for U14 A and U14 Top to the gitignored `sync_configs.py` (IDs `106189/124/2`, `103458/123/2`), run `uv run python list_events.py`; expect `13.12.2026 … 🚗 … Glarner EC` with note `Wochenplan: Heimspiel`, and U14 Top `13.12.2026` place `Aussenfeld`.
- [ ] **Step 4: Commit** `Document the SIHF game source`.
