# Kind-aware myice overlap resolution

**Date:** 2026-12-05
**Repos touched:** `ehcw-trainings` (primary), `myice-to-calendar-sync`
**Status:** design approved 2026-12-05 — not yet planned or built

## Intent and why

`ehcw-trainings` treats the myice.hockey feed as authoritative: when a
Wochenplan- or Spielplan-derived event overlaps a myice event in time, the PDF
event is a redundant predecessor and `mih_overlap: REMOVE` drops it.

The overlap check reduces every myice event to a bare `(start, end)` tuple
(`google_calendar.list_event_intervals` → `overlap.resolve_mih_overlap`), so it
cannot tell a myice *Eistraining* from a myice *game*. EHC Winterthur regularly
books one ice training covering all U14 teams (A, Top, Elite) in the same hour as
a U14-A game. Those are two different commitments and both belong on the
calendar — but today the game silently vanishes, because the ET's interval
swallows it.

The case that works today must keep working: a Wochenplan ET that myice later
carries as its own training *is* the same commitment, and the PDF copy should
still go.

So the rule the user settled on is symmetric: **like replaces like, cross-kind
keeps both.**

A second, latent instance of the same bug: `mih_uid_prefix` is `myice-ehc-`,
which also matches the Garderobe (`…-prep-…`) and duty (`…-duty-…`) entries
`myice-to-calendar-sync` derives. A 45-minute Garderobe block before a game is
currently a myice busy interval in its own right and can delete a Wochenplan
training on contact.

## Goals

- A myice **training** supersedes only a plan **training**; a myice **game**
  supersedes only a plan **game**.
- Cross-kind overlaps keep both entries intact (no removal under `REMOVE`, no
  recolour under `SHADOW`).
- Derived myice entries — Garderobe/prep and duty — supersede nothing.
- Works against myice events **already on the calendar**, with no purge and no
  re-sync.
- `myice-to-calendar-sync` stamps an explicit `kind` on every event it writes, so
  the cross-repo contract stops being an inference from the UID.
- Games already wrongly suppressed reappear on the calendar.
- The first run can be *seen* to work: cross-kind keeps are counted in the sync
  stats, not silent.

## Non-goals

- No change to the time-overlap predicate itself (`overlap._overlaps`, half-open
  interval intersection).
- No change to `mih_overlap: KEEP` behaviour.
- No per-kind policy matrix (e.g. `REMOVE` for trainings but `SHADOW` for games).
  One policy per team, as today.
- No team/squad matching. "U14 A" vs "U14 A+Top+Elite" is *not* consulted; kind
  alone resolves the reported case, and squad names in the two sources do not
  share a vocabulary.
- No backfill of the new `kind` label onto past events (the past-event guard
  forbids touching them, and the UID fallback covers them).
- No change to tentative/confirmed status. A cross-kind-kept plan event stays
  `tentative` exactly as `event_to_body` writes it today (from
  `myice_replaceable` alone). The invariants-file update is a rewording only.

## Anti-goals

Things that would make this a failure even if the U14-A game survives:

- Error markers (`⚠️ FEHLER`) or Förder trainings / free-skates becoming
  droppable. They are `myice_replaceable=False` / `is_error=True` and must keep
  short-circuiting ahead of any kind logic.
- `ehcw-trainings` gaining any ability to write or delete a myice event.
- A classification miss that *removes* something. Unknown must mean "keep", never
  "drop" — fail loud, in line with the project's stated invariants.
- A one-time mass rewrite of every future event on the calendar just to install
  the new label.

## Constraints

- **Two repos, one calendar.** `myice-to-calendar-sync` owns `myice-ehc-*` events;
  `ehcw-trainings` owns `ehc-wp-*` and may only *read* the rest. Reconciliation on
  both sides is scoped by a `source` extendedProperty.
- **`_COMPARE_FIELDS` is deliberately narrow** (`calendar_sync.py:70` —
  `summary`, `location`, `description`, `colorId`, `start`, `end`). It excludes
  `extendedProperties`, so adding a property does not by itself cause existing
  future events to be rewritten. See the note in `myice-to-calendar-sync`'s
  `AGENTS.md`.
- **Past events are never created, updated or deleted** (invariant in both repos).
  Past myice events therefore never gain the `kind` label.
- **Sync state lives in S3**, shared between the deployed Lambda and local runs,
  so a state edit affects both.
- Python 3.12, stdlib only (`zoneinfo`, no `pytz`), PEP 604 unions, `unittest`,
  no new dependencies. Double-quoted strings, trailing commas in multi-line
  literals.

## Approaches

The question each approach answers is narrow: **where does overlap resolution
learn whether a myice entry is a game or a training?** All three produce
identical calendar output.

### A — classify from the `iCalUID`

`list_event_intervals` already reads `iCalUID` to do its prefix filter, then
discards it. Keep it, and derive the kind from the segment after the matched
prefix (`training-…`, `game-…`, with `prep-`/`duty-` infixes).

*For:* one function in one repo; no extra API calls; works on every myice event
already on the calendar, including past ones.
*Against:* couples `ehcw-trainings` to `myice-to-calendar-sync`'s UID naming —
though `mih_uid_prefix` already couples them.

### B — stamp the kind as an extendedProperty on the myice side

Add `kind` to the three `extendedProperties.private` writes in
`myice-to-calendar-sync/lambda_function.py`, and read it here.

*For:* explicit contract, no string surgery, survives a UID rename.
*Against:* two repos change, and existing events do not gain the property until
they next change — `_COMPARE_FIELDS` would see them as unchanged forever. On its
own, B needs either a `_COMPARE_FIELDS` widening (and the resulting one-time
rewrite of every future event) or a purge and re-sync.

### C — declare the mapping in `ehcw-trainings` config

Replace `mih_uid_prefix` with a prefix→kind map:
`{"myice-ehc-training-": "training", "myice-ehc-game-": "game"}`.

*For:* explicit, per-team tunable, survives a UID rename.
*Against:* hand-maintained in step with the other repo; still needs A's parsing
to recognise `prep-`/`duty-` sitting under a game prefix.

### Rejected outright

- **Tighten the time match to exact start/end instead of classifying.** Does not
  address the reported case — the ET block and the game genuinely overlap, they
  are simply different things — and it would break the case that works today
  whenever myice shifts a training by 15 minutes.
- **Match on summary text.** Too fragile across two independently formatted
  sources.

### Decision

**A and B together.** A is the mechanism that works now and covers history; B
installs the explicit label so future events carry it and the contract is
readable. B's migration problem disappears when A is the fallback: no
`_COMPARE_FIELDS` change, no purge, no mass rewrite. C is dropped — its only
advantage over A+B is surviving a UID rename, which cannot happen without the
user changing both repos anyway.

## Design

### 1. The kind vocabulary

Four values, shared across both repos as a documented contract:

| value | what it is |
| :--- | :--- |
| `game` | a myice game record |
| `training` | a myice training record |
| `prep` | a derived Garderobe entry |
| `duty` | a derived duty entry |

Plus `unknown` — never written, only produced by classification failure in
`ehcw-trainings`.

`prep` and `duty` are *derived*: they exist only because a parent game or
training exists, and they supersede nothing.

### 2. `myice-to-calendar-sync` writes the label

Three sites, all already writing `extendedProperties.private.source`:

- `record_to_google_body` (`lambda_function.py:303`) — `kind` from the feed's
  `myice_event_type`: `"g"` → `game`, `"p"` → `training`. The value is already
  validated to be one of those two in `validate_configs` (`lambda_function.py:499`).
- `prep_body` (`lambda_function.py:392`) — `kind: "prep"`.
- `duty_bodies` (`lambda_function.py:446`) — `kind: "duty"`.

The base kind comes from the feed's config, not from the record's shape
(`id_game` vs `id_practice`) — my call. The config is what already decides the
UID prefix and summary format, so label and UID can never disagree; and nothing
in the code or data suggests a practices feed ever returns a game-shaped record
(`record_id`'s two-way `or` is a keying fallback, not evidence of mixing).
Revisit only if such a record is ever seen.

**`_COMPARE_FIELDS` is NOT widened** — my call, and it needs a comment saying so,
because it looks like an oversight. Widening it would mark every future event as
changed on the next run and rewrite the whole calendar once, to install a label
that `ehcw-trainings` can already infer from the UID. Existing events gain the
label organically whenever myice next changes their time, title or colour; until
then the fallback covers them. This belongs in `AGENTS.md`'s "things that look
redundant but aren't" section.

### 3. `ehcw-trainings` reads the label, falls back to the UID

Split responsibilities along the existing seam — `google_calendar.py` does I/O,
`overlap.py` is pure and testable:

- `google_calendar.list_event_intervals` returns a list of small records carrying
  `start`, `end`, the raw `iCalUID`, and the `extendedProperties.private` dict,
  instead of bare 2-tuples. It keeps doing the prefix include and
  `exclude_prefix` exclude exactly as now.
- `overlap.py` gains a pure `classify_mih_kind(uid, props, uid_prefix) -> str`:
  1. `props["kind"]` if present and in the vocabulary.
  2. Otherwise split the **whole** `iCalUID` on `-` and find the first `game` or
     `training` token; that is the base kind. If the token right after it is
     `prep` or `duty`, that overrides it.
     `myice-ehc-game-prep-48977` → `prep`; `myice-ehc-training-48213` → `training`.
  3. Otherwise `unknown`.

  So the signature is `classify_mih_kind(uid, props) -> str` — **it does not take
  the configured prefix.** That keeps classification independent of how
  `mih_uid_prefix` is set: narrowing it to `"myice-ehc-game-"` still classifies
  correctly, and the parser works for the `myice-sihf-*` feeds too. The prefix
  remains purely a *selection* filter in `list_event_intervals`.

  `DEFAULT_MIH_UID_PREFIX` stays `"mih-ehc-"` (my call — the live config
  overrides it, and changing an inherited default is out of scope). A prefix
  whose events carry no kind token classifies as `unknown`, which §5 makes loud.

`resolve_mih_overlap` takes the enriched intervals and consults the table below.

### 4. The decision table

Plan-event kind comes from `Event.is_game`.

| plan event ↓ / myice → | `game` | `training` | `prep` | `duty` | `unknown` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| game | **supersede** | keep both | keep both | keep both | keep both |
| training | keep both | **supersede** | keep both | keep both | keep both |

"Supersede" means the configured policy applies (drop under `REMOVE`, recolour +
note under `SHADOW`). "Keep both" means the event passes through untouched — no
removal, no recolour, no note, and no `superseded` record.

Short-circuits that run **before** this table, unchanged: `event.is_error` and
`not event.myice_replaceable` always pass through.

**Aggregation: a plan event is superseded if *any* overlapping myice entry is
its own kind.** Other overlapping entries do not veto it. This is the load-bearing
rule, because mixed overlap sets are the normal case, not the edge case: a duty
entry copies its parent game's `start`/`end` verbatim, and `prep_minutes` puts a
Garderobe block in the hour before every game. A "veto on any cross-kind overlap"
reading would stop `REMOVE` working for every game that has a duty entry.

To make that unambiguous in code, `prep` and `duty` entries are dropped from the
busy set entirely before the overlap test — they are not overlaps at all, rather
than overlaps that happen to be ignored.

The table is unchanged by this rule; it describes each myice entry's effect,
and the any-match rule combines them.

`unknown` keeping both is the fail-loud choice: an unrecognised myice entry type
produces a visible duplicate the user can report, never a silent deletion.

### 5. Visibility

`sync_team`'s stats dict (printed wholesale as JSON, so no plumbing) gains two
counts:

- `kept_cross_kind` — plan events that overlapped at least one myice game or
  training and *none* of their own kind. Because prep/duty are out of the busy
  set (§4), this counts only the real cases — the U14-A-game-under-an-ET kind —
  not trainings that brushed a Garderobe block.
- `kept_unknown` — plan events kept because the only overlapping myice entries
  were unclassifiable. Any non-zero value also prints one `WARN` line naming the
  offending UIDs. This is what makes `unknown` fail loud, rather than relying on
  a duplicate being noticed on the calendar.

Each cross-kind keep also logs one line (plan summary + date + the myice kind it
overlapped), so the first run after the fix shows the reported case directly.

Without these the first run after the fix is indistinguishable from the overlap
lookup having failed (which `sync.py:382` swallows with a `WARN` by design).

### 6. Clearing the stuck `superseded` entries

Every U14-A game dropped so far is recorded in `sync_state`'s `superseded`
bucket, and `_drop_superseded` keeps it out of the pipeline on every subsequent
run. Only past-dated entries are pruned (`sync_state.prune_past`), so the code
fix alone will not bring those games back.

**Decision: clear the whole `superseded` bucket once, as a documented one-off
step — not code in the sync path.**

Wholesale rather than selective because it is self-healing: on the next run, any
entry that *is* genuinely superseded gets re-detected and re-recorded. The only
thing lost is the "player was reported absent" protection for entries whose myice
counterpart has *already* vanished — those plan events reappear once, which is
visible and correctable through the existing `cancellations` config.

The alternative, filtering the bucket by stored `summary` to find game-shaped
entries, was rejected: it depends on summary formatting, and the self-healing
property makes the precision pointless.

This is consistent with the `sync_state` invariant rather than an exception to
it: a cross-kind overlap was never a slot myice took over, so those entries
should not have been there.

The cost is not visible from here: the repo's local `sync-state.json` predates
the bucket, so only the S3 copy holds it. Every entry stores the plan event's
`date` and `summary`, though, so the bucket lists exactly what would come back.
That makes the procedure inspect-then-clear, with an undo:

1. Deploy the fix first — otherwise the next run re-records the same games.
2. Copy the S3 state object to a dated backup key.
3. Download it and print the future-dated `superseded` entries (date + summary).
   Anything that reappears and should not, needs a manual calendar delete
   (→ tombstone) or a `cancellations` entry, so this list is the bill.
4. If the list is short, clear the bucket. If it is long, drop only the game
   entries by eye — the list is right there, so no summary-matching code is
   needed.
5. Upload, dry-run, check `kept_cross_kind` and that the games are in the create
   list, then `--apply`.

The user runs steps 2–5 themselves (live S3 state); the plan hands over the
exact commands.

### 7. Config

No new config keys. `mih_overlap` and `mih_uid_prefix` keep their current
meaning; the kind refinement is unconditional under `REMOVE` and `SHADOW`.

## What's left to the builder

- Naming and exact shape of the interval record (a `NamedTuple`, a frozen
  dataclass, or a dict) and of `classify_mih_kind`'s signature. The seam —
  I/O in `google_calendar.py`, classification and policy in `overlap.py` — is
  fixed; the spelling is not.
- Whether the kind vocabulary lives as module constants in both repos or as
  literal strings with a comment. There is no shared package between the repos.
- Test coverage. At minimum: each cell of the decision table; the any-match
  aggregation (plan game overlapping a myice game *and* its duty entry *and* an
  ET → superseded); `prep`/`duty` classified from a UID under a game prefix;
  classification under a narrowed prefix (`myice-ehc-game-`); the
  `props["kind"]` path preferred over the UID path; a disagreeing pair (label
  says training, UID says game) — label wins; `unknown` keeping both and
  counted; error markers and `myice_replaceable=False` still short-circuiting;
  `kept_cross_kind` counted and *not* incremented by prep/duty overlaps.
- Docs to update: `ehcw-trainings` — `docs/architecture.md` (reconcile step),
  `.claude/rules/invariants.md` (the tentative-vs-confirmed bullet now has a kind
  dimension), `sync_configs_example.py`'s `mih_overlap` comment, and the one-off
  state-clearing step in `docs/cancelling.md` or `docs/running.md`.
  `myice-to-calendar-sync` — `AGENTS.md` (the `kind` property, and why
  `_COMPARE_FIELDS` stays narrow), `docs/configuration.md`.
- Whether to land this as one change or two (myice label first, then the
  ehcw-trainings reader). A+B is designed so the reader works without the label,
  so either order is safe.

## Residual risk

A myice **all-day** entry spans midnight to midnight and would still swallow a
whole day's same-kind plan events. Kind-matching narrows this but does not remove
it. No all-day myice entries are expected in practice; not addressed here, and
worth a look if a whole day ever disappears.
