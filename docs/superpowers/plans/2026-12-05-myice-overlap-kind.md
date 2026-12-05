# Kind-aware myice overlap resolution — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A myice entry supersedes a plan event only when both are the same kind (game↔game, training↔training); cross-kind overlaps keep both, and Garderobe/duty entries supersede nothing.

**Architecture:** `myice-to-calendar-sync` stamps `extendedProperties.private.kind` on every event it writes. In `ehcw-trainings`, `google_calendar.list_event_intervals` returns each myice event's uid and private properties alongside its interval; `overlap.py` classifies each interval (label first, UID token fallback) and applies the policy only to same-kind overlaps. `sync.py` reports cross-kind and unclassifiable keeps.

**Tech Stack:** Python 3.12, stdlib only, `unittest`, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-05-myice-overlap-kind-design.md` (this repo). Read it before starting; §-references below point into it.

## Global Constraints

- Two repos: `/home/rg/code/python/myice-to-calendar-sync` (Task 1) and `/home/rg/code/python/ehcw-trainings` (Tasks 2–5). Tasks 1 and 2–5 are independent; within ehcw-trainings, do 2 → 3 → 4 → 5 in order.
- Run tests with `uv run python -m unittest discover -s . -p "test_*.py"` from the repo root. Baseline: ehcw-trainings 116 OK, myice-to-calendar-sync 305 OK. Never a bare `python3`.
- Kind vocabulary, exact strings: `"game"`, `"training"`, `"prep"`, `"duty"`; `"unknown"` exists only in ehcw-trainings, never written to the calendar.
- `_COMPARE_FIELDS` in `myice-to-calendar-sync/calendar_sync.py` is **not** widened (§2).
- `DEFAULT_MIH_UID_PREFIX` stays `"mih-ehc-"` (§3).
- No change to tentative/confirmed status, the `_overlaps` predicate, `KEEP` behaviour, or the `is_error` / `myice_replaceable=False` short-circuits.
- Style: PEP 604 unions, double quotes, trailing commas in multi-line literals, no new dependencies.
- **Do not commit.** The user's global instructions forbid commits unless they ask. Leave changes in the working tree.
- Do not run anything against live AWS or Google. The rollout at the end is the user's to run.

## Review Focus

1. **A plan game overlapped by its myice game *and* that game's duty entry *and* an all-U14 ET** — must be superseded (any-match rule, §4). Pinned in Task 4.
2. **Narrowed `mih_uid_prefix`** (`"myice-ehc-game-"`) — classification must still work, since `classify_mih_kind` never sees the prefix. Pinned in Task 2.
3. **A myice event with a `kind` label that disagrees with its UID token** — the label wins. Pinned in Task 2.
4. **A Garderobe block overlapping only a plan training** — not superseded and *not* counted in `kept_cross_kind`. Pinned in Task 4.
5. **Existing myice events on the calendar with no `kind` label at all** (every event today, every past event forever) — must classify from the UID. Pinned in Task 2 and Task 3.

---

### Task 1: myice-to-calendar-sync stamps the `kind` label

Repo: `/home/rg/code/python/myice-to-calendar-sync`

**Files:**
- Modify: `lambda_function.py` — constants near `SOURCE_TAG` import/use; `record_to_google_body` (line ~303), `prep_body` (~392), `duty_bodies` (~446)
- Modify: `calendar_sync.py:67-70` — comment on `_COMPARE_FIELDS`
- Modify: `AGENTS.md` — "Things that look redundant but aren't"; `docs/migration.md:7-8` where `source` is documented
- Test: `test_myice.py`, `test_prep_entries.py`, `test_duty_entries.py`

**Interfaces:**
- Produces (calendar contract consumed by Tasks 2–5): every body's `extendedProperties.private` holds `"source": "myice-calendar-sync"` and, when known, `"kind"` ∈ {`"game"`, `"training"`, `"prep"`, `"duty"`}.
- `KIND_BY_EVENT_TYPE = {"g": "game", "p": "training"}` module constant in `lambda_function.py`.

- [ ] **Step 1: Write the failing tests**

In `test_myice.py`, next to `test_source_tag_is_set`:

```python
def test_game_feed_is_labelled_game(self):
    body = lf.record_to_google_body(record(), config(myice_event_type="g"), "sync", "confirmed")
    self.assertEqual(body["extendedProperties"]["private"]["kind"], "game")

def test_training_feed_is_labelled_training(self):
    body = lf.record_to_google_body(record(), config(myice_event_type="p"), "sync", "confirmed")
    self.assertEqual(body["extendedProperties"]["private"]["kind"], "training")

def test_no_event_type_means_no_kind_label(self):
    body = lf.record_to_google_body(record(), config(), "sync", "confirmed")
    self.assertNotIn("kind", body["extendedProperties"]["private"])
    self.assertEqual(body["extendedProperties"]["private"]["source"], "myice-calendar-sync")
```

In `test_prep_entries.py`: `test_prep_is_labelled_prep` — a prep body built from a config with `myice_event_type="g"` and prep enabled has `kind == "prep"` and `source == "myice-calendar-sync"`.

In `test_duty_entries.py`: `test_duty_is_labelled_duty` — using `parent(duty_names=["John Doe"], myice_event_type="g")` (as the existing duty tests do) so the parent is labelled `"game"`, every duty body has `kind == "duty"`, and the parent body's `kind` is still `"game"` afterwards (the duty dict must not alias the parent's).

- [ ] **Step 2: Run to verify they fail**

Run: `uv run python -m unittest test_myice test_prep_entries test_duty_entries`
Expected: FAIL with `KeyError: 'kind'` (the no-event-type test passes already).

- [ ] **Step 3: Implement**

`record_to_google_body`: private dict is `{"source": SOURCE_TAG}` plus `"kind": KIND_BY_EVENT_TYPE[...]` only when `config.get("myice_event_type")` is in the map. `.get`, not `[...]`, because many existing tests build configs without an event type; production configs always have one (`validate_configs` enforces it). `prep_body` writes `"kind": "prep"`, `duty_bodies` writes `"kind": "duty"` unconditionally.

Extend the `_COMPARE_FIELDS` comment: `extendedProperties` is deliberately excluded even though this code writes `kind` there — including it would rewrite every future event once just to install a label `ehcw-trainings` can already infer from the UID; existing events gain it when they next change.

Docs: in `AGENTS.md` add a "looks redundant but isn't" bullet saying exactly that and naming `ehcw-trainings` as the consumer of `kind`; in `docs/migration.md` next to the `source` paragraph, one sentence documenting `kind` and its four values.

- [ ] **Step 4: Run the full suite**

Run: `uv run python -m unittest discover -s . -p "test_*.py"` and `python3 -m py_compile lambda_function.py calendar_sync.py`
Expected: OK, 310 tests (305 + 5 new), nothing previously passing failing.

---

### Task 2: `MihInterval` and `classify_mih_kind` in `overlap.py`

Repo: `/home/rg/code/python/ehcw-trainings`

**Files:**
- Modify: `overlap.py`
- Test: `test_overlap.py` (new class `ClassifyMihKindTest`)

**Interfaces:**
- Produces:
  ```python
  class MihInterval(NamedTuple):
      start: datetime
      end: datetime
      uid: str
      props: dict          # extendedProperties.private, {} if absent

  GAME = "game"; TRAINING = "training"; PREP = "prep"; DUTY = "duty"; UNKNOWN = "unknown"
  DERIVED_KINDS = frozenset({PREP, DUTY})

  def classify_mih_kind(uid: str, props: dict) -> str
  ```
- `MihInterval` lives in `overlap.py` (pure, no Google imports) so tests and `google_calendar.py` can both import it without a cycle.

- [ ] **Step 1: Write the failing tests**

```python
class ClassifyMihKindTest(unittest.TestCase):
    def test_uid_game(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-48977", {}), "game")

    def test_uid_training(self):
        self.assertEqual(classify_mih_kind("myice-ehc-training-48213", {}), "training")

    def test_uid_prep_under_game(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-prep-48977", {}), "prep")

    def test_uid_duty_under_game(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-duty-48977-a1b2c3", {}), "duty")

    def test_sihf_prefix_classifies_too(self):
        self.assertEqual(classify_mih_kind("myice-sihf-training-7", {}), "training")

    def test_no_kind_token_is_unknown(self):
        self.assertEqual(classify_mih_kind("mih-ehc-PP818426", {}), "unknown")

    def test_label_is_used(self):
        self.assertEqual(classify_mih_kind("anything-1", {"kind": "training"}), "training")

    def test_label_wins_over_disagreeing_uid(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-1", {"kind": "training"}), "training")

    def test_unrecognised_label_falls_back_to_uid(self):
        self.assertEqual(classify_mih_kind("myice-ehc-game-1", {"kind": "scrimmage"}), "game")
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run python -m unittest test_overlap`
Expected: ImportError on `classify_mih_kind`.

- [ ] **Step 3: Implement `classify_mih_kind(uid: str, props: dict) -> str`**

Label if it is one of the four written kinds; otherwise split the whole uid on `"-"`, take the first `game`/`training` token as base, and override with the next token if it is `prep`/`duty`; otherwise `UNKNOWN`. No prefix parameter (§3). Update the module docstring to describe kind matching.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run python -m unittest test_overlap`
Expected: OK.

---

### Task 3: `list_event_intervals` returns `MihInterval`

**Files:**
- Modify: `google_calendar.py:52-95`
- Test: `test_google_calendar.py`

**Interfaces:**
- Consumes: `MihInterval` from Task 2.
- Produces: `list_event_intervals(...) -> list[MihInterval]` — same parameters as today, same prefix include / `exclude_prefix` exclude.

- [ ] **Step 1: Update and add tests**

Give `_ev` an optional `props: dict | None = None` that, when set, becomes `{"extendedProperties": {"private": props}}`. Update `test_exclude_prefix_drops_own_events` to assert
`iv[0] == MihInterval(datetime(2026, 9, 2, 16, 30), datetime(2026, 9, 2, 17, 30), "ehc-PP818426", {})`.
Add `test_private_props_are_carried`: an item `_ev("myice-ehc-game-1", "16:30", "17:30", props={"source": "myice-calendar-sync", "kind": "game"})` listed with prefix `"myice-ehc-"` yields one `MihInterval` whose `uid == "myice-ehc-game-1"` and `props["kind"] == "game"`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run python -m unittest test_google_calendar`
Expected: FAIL (tuple ≠ `MihInterval`, missing props).

- [ ] **Step 3: Implement** — build `MihInterval(start, end, uid, event.get("extendedProperties", {}).get("private", {}))`. Update the return annotation and docstring.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run python -m unittest test_google_calendar`
Expected: OK. (`test_overlap` / `test_sync` may fail until Task 4 — expected.)

---

### Task 4: Kind-aware `resolve_mih_overlap`

**Files:**
- Modify: `overlap.py` — `resolve_mih_overlap`
- Test: `test_overlap.py`

**Interfaces:**
- Consumes: `MihInterval`, `classify_mih_kind`, kind constants (Task 2).
- Produces:
  ```python
  def resolve_mih_overlap(
      events: list[Event],
      mih_intervals: list[MihInterval],
      policy: str,
      shadow_color_id: str = SHADOW_COLOR_ID,
      removed: list[Event] | None = None,
      kept_cross_kind: list[Event] | None = None,
      kept_unknown: list[tuple[Event, list[str]]] | None = None,
  ) -> list[Event]
  ```
  `kept_unknown` pairs the event with the sorted uids of the unclassifiable myice entries it overlapped.

- [ ] **Step 1: Rework fixtures and write the failing tests**

Replace the tuple fixtures with `MihInterval`s. Add a helper `iv(uid, start="14:30", end="16:00")` building a `MihInterval` on 2026-09-26 with `props={}`. `make_event` gains `is_game: bool = True` (its existing fixture is a Züri-Cup game). Then:

```python
GAME_IV = iv("myice-ehc-game-1")
ET_IV = iv("myice-ehc-training-2")
OVERLAP = [GAME_IV]                                   # existing tests keep their meaning
NO_OVERLAP = [iv("myice-ehc-game-3", "09:00", "10:00")]
```

New class `KindMatchingTest`:

- `test_myice_training_does_not_remove_plan_game` — `[make_event()]`, `[ET_IV]`, REMOVE → event kept, `removed == []`, `kept_cross_kind == [event]`.
- `test_myice_training_removes_plan_training` — `make_event(is_game=False)`, `[ET_IV]`, REMOVE → `[]`, `removed == [event]`.
- `test_myice_game_does_not_remove_plan_training` — `make_event(is_game=False)`, `[GAME_IV]`, REMOVE → kept, in `kept_cross_kind`.
- `test_any_same_kind_overlap_supersedes` — plan game vs `[GAME_IV, iv("myice-ehc-game-duty-1-ab"), ET_IV]`, REMOVE → `[]`, `kept_cross_kind == []`. *(Review Focus 1)*
- `test_prep_and_duty_are_not_overlaps` — plan training vs `[iv("myice-ehc-game-prep-1"), iv("myice-ehc-game-duty-1-ab")]`, REMOVE → kept, `kept_cross_kind == []`, `kept_unknown == []`. *(Review Focus 4)*
- `test_unknown_keeps_and_is_reported` — plan game vs `[iv("mih-ehc-PP1")]`, REMOVE → kept, `kept_unknown == [(event, ["mih-ehc-PP1"])]`, `kept_cross_kind == []`.
- `test_cross_kind_plus_unknown_counts_as_cross_kind` — plan game vs `[ET_IV, iv("mih-ehc-PP1")]` → kept, in `kept_cross_kind`, `kept_unknown == []`.
- `test_shadow_cross_kind_is_untouched` — plan game vs `[ET_IV]`, SHADOW → `color_id is None`, `notes == []`.
- `test_shadow_same_kind_still_recolours` — plan game vs `[GAME_IV]`, SHADOW → `color_id == "8"`.
- `test_label_drives_matching` — plan game vs `[MihInterval(..., uid="opaque-1", props={"kind": "game"})]`, REMOVE → `[]`.

Existing tests (error markers, non-replaceable, KEEP, no-intervals, `removed` reporting) must pass unchanged apart from the fixture type.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run python -m unittest test_overlap`
Expected: FAIL — cross-kind events are removed today.

- [ ] **Step 3: Implement**

Classify every interval once up front and drop `DERIVED_KINDS` from the busy set (§4: they are not overlaps at all). Per replaceable, non-error event: plan kind is `GAME` if `event.is_game` else `TRAINING`; collect the kinds of overlapping intervals. None → pass through. Own kind present → apply the policy exactly as today. Otherwise keep the event untouched; append to `kept_cross_kind` if any overlapping kind is the other real kind, else to `kept_unknown` with those uids. Out-lists are optional, like `removed`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run python -m unittest test_overlap test_google_calendar`
Expected: OK.

---

### Task 5: Wire into `sync_team`, report, and document

**Files:**
- Modify: `sync.py:376-417` (overlap block and result dict)
- Test: `test_sync.py` (`SupersededByMyiceTest` fixtures + new tests)
- Modify docs: `docs/architecture.md:19-23`, `docs/cancelling.md:20-31`, `.claude/rules/invariants.md:15-18`, `sync_configs_example.py:46-67`

**Interfaces:**
- Consumes: `resolve_mih_overlap` with `kept_cross_kind` / `kept_unknown` (Task 4).
- Produces: `sync_team` result gains `"kept_cross_kind": int` and `"kept_unknown": int`, present for every policy (0 under KEEP and when the lookup fails).

- [ ] **Step 1: Update fixtures and write the failing tests**

In `SupersededByMyiceTest.setUp`, `self.mih` becomes `[MihInterval(datetime(2099, 1, 1, 9, 0), datetime(2099, 1, 1, 10, 0), "myice-ehc-training-1", {})]` (the fixture event is an ET, so a training interval keeps every existing test's meaning). Add:

- `test_cross_kind_keep_is_counted_and_created` — `_sync_team` with a game interval over the training slot (`"myice-ehc-game-1"`) and nothing on the calendar → `res["created"] == 1`, `res["kept_cross_kind"] == 1`, `self.uid not in self.state["superseded"]`.
- `test_unknown_keep_is_counted` — interval uid `"mih-ehc-PP1"` → `res["kept_unknown"] == 1`, `res["created"] == 1`.
- `test_counts_are_zero_when_nothing_overlaps` — `_sync_team([], [])` → both counts `0`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run python -m unittest test_sync`
Expected: FAIL with `KeyError: 'kept_cross_kind'` (and the game-over-training case removes the event today).

- [ ] **Step 3: Implement**

Pass two lists into `resolve_mih_overlap`; set both counts on `result` next to `"superseded"`. Print one line per cross-kind keep and one `WARN` line per unknown keep, in the existing `print(f"  WARN: ...")` style. Exact text:

```
  kept (cross-kind): {date} {summary}
  WARN: kept, unclassifiable myice entries: {date} {summary} <- {uid, uid}
```

Docs, each brief and in the file's own voice:
- `architecture.md` step 5: replacement is like-for-like; prep/duty never count; prefix is now `myice-ehc-`, not `mih-ehc-` from aws-ical-sync.
- `invariants.md` tentative-vs-confirmed bullet: a myice entry supersedes only an event of its own kind. Wording only — no status change.
- `sync_configs_example.py` `mih_overlap` comment: same rule in one line; mention the two counts.
- `cancelling.md`, after "To get such an event back, remove its uid from `superseded`": the inspect-then-clear procedure from §6 as a general how-to — back up the S3 object, list future entries (date + summary), edit, upload, dry-run — with the commands from the Rollout section below.

- [ ] **Step 4: Run the full suite**

Run: `uv run python -m unittest discover -s . -p "test_*.py"` and `uv run python -m py_compile overlap.py google_calendar.py sync.py`
Expected: OK, 116 + the new tests, nothing previously passing failing.

- [ ] **Step 5: Offline check**

Run: `uv run python list_events.py`
Expected: runs clean (it does not call the overlap path; this guards against an import break).

---

## Rollout — the user runs this, not the implementer

1. Deploy both: `./deploy.sh` in each repo (either order — the ehcw-trainings reader works without the label).
2. Back up and fetch the shared state (bucket name from `docs/deploy.md`; steps 2–4 in one shell, they share `$STATE` and `$WORK`):

   ```bash
   source ./aws-login.sh
   STATE=s3://ehcw-trainings-<account-id>/ehcw-trainings/sync-state.json
   aws s3 cp "$STATE" "${STATE%.json}.backup-$(date +%F).json"
   WORK=$(mktemp -d)/sync-state.json
   aws s3 cp "$STATE" "$WORK"
   ```

3. List what would come back:

   ```bash
   uv run python -c 'import json,sys; s=json.load(open(sys.argv[1])); [print(v.get("date"), v.get("summary"), k) for k,v in sorted(s.get("superseded",{}).items(), key=lambda kv: kv[1].get("date",""))]' "$WORK"
   ```

4. Clear all (or delete entries by hand in the file, if the list is long):

   ```bash
   uv run python -c 'import json,sys; p=sys.argv[1]; s=json.load(open(p)); s["superseded"]={}; json.dump(s,open(p,"w"),ensure_ascii=False,indent=2)' "$WORK"
   aws s3 cp "$WORK" "$STATE"
   ```

5. `./run-local.sh` (dry run) — expect the U14-A games in the create list and `kept_cross_kind` > 0 on game days with a shared ET. Then `./run-local.sh --apply`.

Undo: `aws s3 cp "${STATE%.json}.backup-<date>.json" "$STATE"`.
