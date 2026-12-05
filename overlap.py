"""
Reconcile PDF-derived events against events already on the calendar from the
myice.hockey feed (aws-ical-sync, uid_prefix "mih-ehc-").

When a PDF event overlaps a myice event in time, the myice one is the
authoritative entry, so the PDF one is redundant. What to do about the PDF
event is configurable per team via the "mih_overlap" config key:

  REMOVE  drop the PDF event (myice covers it)
  KEEP    keep both (no change)
  SHADOW  keep the PDF event but recolour it (Graphite, colorId 8) so it reads
          as a secondary/shadow copy

Only a myice entry of the *same kind* counts: a myice game replaces a plan
game, a myice training a plan training. An all-U14 ice training booked in the
same hour as a U14-A game is not the game, so both stay. The kind comes from the
myice event's "kind" label (written by myice-to-calendar-sync) or, for events
without one, from the game/training token in its iCalUID. Derived myice
entries - Garderobe (prep) and duty - replace nothing.

Error events are never touched - a fail-loud marker must always survive. Nor
are events myice never carries (Förder trainings, free-skates): those have
Event.myice_replaceable=False and pass through regardless of the policy.
"""

from datetime import datetime
from typing import NamedTuple

from extract_events import Event

REMOVE = "REMOVE"
KEEP = "KEEP"
SHADOW = "SHADOW"
VALID_POLICIES = (REMOVE, KEEP, SHADOW)

# SHADOW recolours the kept PDF event to Graphite.
SHADOW_COLOR_ID = "8"

# Default myice uid prefix (matches aws-ical-sync's EHC feeds).
DEFAULT_MIH_UID_PREFIX = "mih-ehc-"

# Kinds of myice entry. The first four are the labels myice-to-calendar-sync
# writes to extendedProperties.private.kind - a contract, keep them in step.
GAME = "game"
TRAINING = "training"
PREP = "prep"
DUTY = "duty"
UNKNOWN = "unknown"  # never written; classification found nothing
LABELLED_KINDS = frozenset({GAME, TRAINING, PREP, DUTY})
# Derived entries exist only because a parent game/training does; they are
# never an overlap in their own right.
DERIVED_KINDS = frozenset({PREP, DUTY})


class MihInterval(NamedTuple):
    """One myice event on the calendar, as the overlap check needs it."""
    start: datetime
    end: datetime
    uid: str
    props: dict  # extendedProperties.private, {} if absent


def classify_mih_kind(uid: str, props: dict) -> str:
    """The kind of a myice event: its "kind" label if it has a known one,
    else read from the iCalUID (myice-ehc-game-48977 -> game,
    myice-ehc-game-prep-48977 -> prep), else UNKNOWN.

    Deliberately ignores the configured mih_uid_prefix, so narrowing that
    prefix (e.g. to "myice-ehc-game-") cannot break classification."""
    label = props.get("kind")
    if label in LABELLED_KINDS:
        return label
    tokens = uid.split("-")
    for i, token in enumerate(tokens):
        if token in (GAME, TRAINING):
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            return following if following in DERIVED_KINDS else token
    return UNKNOWN


def validate_policy(policy: str) -> str:
    if policy not in VALID_POLICIES:
        raise ValueError(
            f"mih_overlap must be one of {VALID_POLICIES}, got {policy!r}"
        )
    return policy


def _overlaps(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> bool:
    return a_start < b_end and b_start < a_end


def _own_kinds(event: Event) -> set[str]:
    """The myice kinds that replace `event`. An all-day non-game event is the
    Wochenplan's placeholder for a cell with no coded/timed session (e.g. a
    joint game whose time lives in another team's row): its kind is unknown,
    so either real kind replaces it, as before kinds were compared."""
    if event.is_game:
        return {GAME}
    if event.all_day:
        return {GAME, TRAINING}
    return {TRAINING}


def resolve_mih_overlap(
    events: list[Event],
    mih_intervals: list[MihInterval],
    policy: str,
    shadow_color_id: str = SHADOW_COLOR_ID,
    removed: list[Event] | None = None,
    kept_cross_kind: list[Event] | None = None,
    kept_unknown: list[tuple[Event, list[str]]] | None = None,
) -> list[Event]:
    """Apply the overlap policy to `events` given the myice events already on
    the same calendar.

    The policy applies only when at least one overlapping myice entry is the
    event's own kind (game for a plan game, training for a plan training);
    any other overlapping entries do not veto it. Prep/duty entries are not
    overlaps at all. An event overlapped only by the other kind is kept
    untouched and appended to `kept_cross_kind`; one overlapped only by
    unclassifiable entries is kept and appended to `kept_unknown` with those
    entries' uids - unknown means keep, never drop.

    Pass a list as `removed` to collect the events REMOVE dropped. The caller
    must remember them (sync_state's "superseded" bucket): once myice owns a
    slot it owns it for good, so when that myice entry later disappears - which
    is what happens when the player is reported absent - the plan event must
    not be resurrected."""
    validate_policy(policy)
    if policy == KEEP or not mih_intervals:
        return events

    busy = [
        (iv, kind)
        for iv in mih_intervals
        if (kind := classify_mih_kind(iv.uid, iv.props)) not in DERIVED_KINDS
    ]

    resolved: list[Event] = []
    for event in events:
        # Error markers must always survive, and Förder trainings / free-skates
        # (myice_replaceable=False) are never on the myice feed, so a time
        # collision there is a coincidence, not a duplicate - leave them be.
        if event.is_error or not event.myice_replaceable:
            resolved.append(event)
            continue

        start, end = event.start_datetime(), event.end_datetime()
        hits = [(iv, kind) for iv, kind in busy if _overlaps(start, end, iv.start, iv.end)]
        if not hits:
            resolved.append(event)
            continue

        kinds = {kind for _, kind in hits}
        if not (_own_kinds(event) & kinds):
            # Not a duplicate: a different commitment (or one we cannot
            # identify) happens to share the slot. Keep it as it is.
            if kinds - {UNKNOWN}:
                if kept_cross_kind is not None:
                    kept_cross_kind.append(event)
            elif kept_unknown is not None:
                kept_unknown.append((event, sorted(iv.uid for iv, _ in hits)))
            resolved.append(event)
            continue

        if policy == REMOVE:
            if removed is not None:
                removed.append(event)
            continue  # drop - myice already has it
        # SHADOW: keep but recolour and annotate.
        event.color_id = shadow_color_id
        event.notes.append("Überschneidung mit myice-Eintrag (Shadow)")
        resolved.append(event)

    return resolved
