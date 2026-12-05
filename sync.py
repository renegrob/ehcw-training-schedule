"""
Sync the PDF-derived events into Google Calendar.

Same idempotent approach as aws-ical-sync: every event is pushed via
events.import() keyed on a namespaced iCalUID, so Google creates it if new or
updates it in place if the UID already exists - no database needed. Our events
are tagged with a private extendedProperty ("source=ehcw-trainings") so the
reconciliation only ever touches events *we* created and never the myice
("mih-ehc-") ones. Events that disappear from the plans are deleted.

Dry-run is the default: it reads the calendar and reports exactly what it
would create/update/delete, but writes nothing. Pass --apply to actually
write. (list_events.py remains the offline, no-credentials preview.)
"""

import argparse
import hashlib
import json
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from cancellations import apply_cancellations
from extract_events import Event, safe_extract
from fetch_plans import latest_local_pdfs, week_key_from_name
from google_calendar import get_calendar_service, list_event_intervals
from overlap import (
    DEFAULT_MIH_UID_PREFIX,
    KEEP,
    REMOVE,
    resolve_mih_overlap,
    validate_policy,
)
from spielplan_events import covered_dates, spielplan_supplement
import sync_state

try:
    from sync_configs import CONFIGS
except ImportError:
    from sync_configs_example import CONFIGS

SOURCE_TAG = "ehcw-trainings"
DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "Europe/Zurich")
# Where the "what we synced / what you deleted" state is kept (see sync_state):
# a local path by default, or an s3://bucket/key on Lambda (SYNC_STATE_URI).
STATE_FILE = sync_state.DEFAULT_STATE_URI
# Events already ended are neither created nor deleted - just left alone.
SKIP_PAST_EVENTS = os.environ.get("SKIP_PAST_EVENTS", "true").lower() != "false"
ERROR_COLOR_ID = "11"  # Tomato - loud, for fail-loud markers

_COMPARE_FIELDS = ("summary", "location", "description", "colorId", "start", "end", "status")


# ---------------------------------------------------------------------------
# Building Google event bodies
# ---------------------------------------------------------------------------

def _uid(event: Event, uid_prefix: str) -> str:
    """Stable, namespaced iCalUID. Encodes the event's identity (source, day,
    time, type) so a re-run upserts the same event; a changed time yields a new
    UID (old one is then reconciled away, never duplicated).

    event.source is "<pdf filename>/<team-slug>" - the club republishes a
    corrected week under a new filename rather than overwriting it
    (Wochenplan-39.pdf -> Wochenplan-39_Neu.pdf), so the filename is
    normalised to its week number first. Otherwise every event of a reissued
    week would get a new UID even though day/time/type didn't change, which
    breaks tombstones for that week (see docs/architecture.md).

    WARNING: any change to the fields hashed here re-keys every event ever
    synced. sync_state.py's "synced"/"tombstones" entries are keyed by the
    *old* UID and do not follow automatically - a tombstoned (hand-deleted)
    event silently reappears because its tombstone no longer matches. Before
    shipping such a change, migrate `sync-state.json` first (match old
    entries to their new UID by date+summary, e.g. via a throwaway script
    using this function) - don't just deploy and let --apply re-create
    everything."""
    filename, sep, rest = event.source.partition("/")
    stable_source = week_key_from_name(filename) + sep + rest
    identity = "|".join(
        [
            stable_source,
            event.day_date.isoformat(),
            event.time_start or "allday",
            event.type,
            "ERR" if event.is_error else "",
        ]
    )
    digest = hashlib.sha1(identity.encode("utf-8")).hexdigest()[:20]
    return f"{uid_prefix}{digest}"


def _description(event: Event) -> str:
    lines = []
    if event.type_full and event.type_full != event.type:
        lines.append(f"Art: {event.type_full}")
    if event.garderobe:
        lines.append(f"Garderobe: {event.garderobe}")
    if event.transport:
        lines.append(f"Transport: {event.transport}")
    lines.extend(event.notes)
    lines.append(f"Quelle: {event.source}")
    return "\n".join(lines)


def event_to_body(event: Event, config: dict, uid_prefix: str) -> dict:
    tzname = config.get("timezone", DEFAULT_TIMEZONE)
    color_id = (
        ERROR_COLOR_ID if event.is_error else (event.color_id or config.get("color_id"))
    )

    body = {
        "iCalUID": _uid(event, uid_prefix),
        "summary": event.summary,
        # Events a myice booking may still replace (regular team trainings and
        # games) are a heads-up, not a confirmed call-up - the myice feed lags
        # the plan but has no gaps, so it will supersede them. Förder trainings
        # and free-skates are not on myice and stay confirmed.
        "status": "tentative" if event.myice_replaceable else "confirmed",
        "extendedProperties": {"private": {"source": SOURCE_TAG}},
        "reminders": {"useDefault": True},
    }
    if event.place:
        body["location"] = event.place
    description = _description(event)
    if description:
        body["description"] = description
    if color_id:
        body["colorId"] = str(color_id)

    if event.all_day:
        start = event.day_date
        body["start"] = {"date": start.isoformat()}
        body["end"] = {"date": (start + timedelta(days=1)).isoformat()}
    else:
        body["start"] = {"dateTime": event.start_datetime().isoformat(), "timeZone": tzname}
        body["end"] = {"dateTime": event.end_datetime().isoformat(), "timeZone": tzname}

    return body


def _is_past(event: Event, tzname: str) -> bool:
    now = datetime.now(ZoneInfo(tzname)).replace(tzinfo=None)
    return event.end_datetime() < now


def _existing_is_past(existing_event: dict, tzname: str) -> bool:
    """Whether an event already on the calendar has already ended."""
    end = existing_event.get("end", {})
    if "dateTime" in end:
        ended = datetime.fromisoformat(end["dateTime"]).replace(tzinfo=None)
    elif "date" in end:
        ended = datetime.combine(date.fromisoformat(end["date"]), datetime.min.time())
    else:
        return False
    return ended < datetime.now(ZoneInfo(tzname)).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Reconciliation (create / update / delete)
# ---------------------------------------------------------------------------

def list_existing(service, calendar_id: str, uid_prefix: str) -> dict:
    """{iCalUID: event} for events we previously synced under this prefix."""
    existing = {}
    page_token = None
    while True:
        resp = (
            service.events()
            .list(
                calendarId=calendar_id,
                privateExtendedProperty=f"source={SOURCE_TAG}",
                pageToken=page_token,
                maxResults=250,
                showDeleted=False,
            )
            .execute()
        )
        for ev in resp.get("items", []):
            uid = ev.get("iCalUID")
            if uid and uid.startswith(uid_prefix):
                existing[uid] = ev
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return existing


def _canonical_edge(edge: dict | None):
    """A comparison-stable form of a Google start/end edge. Google returns timed
    events with a UTC offset ("...+02:00") while our body emits the naive local
    time plus a timeZone; compared as raw dicts these never match, so every
    timed event would look 'changed' and be rewritten each run. Reduce both to
    the same instant (all-day edges to their date) so unchanged events are left
    alone."""
    if not edge:
        return edge
    if "date" in edge:
        return ("date", edge["date"])
    dt = datetime.fromisoformat(edge["dateTime"])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(edge.get("timeZone", DEFAULT_TIMEZONE)))
    return ("dt", dt.astimezone(ZoneInfo("UTC")).isoformat())


def _unchanged(existing_event: dict, body: dict) -> bool:
    for f in _COMPARE_FIELDS:
        if f in ("start", "end"):
            if _canonical_edge(existing_event.get(f)) != _canonical_edge(body.get(f)):
                return False
        elif existing_event.get(f) != body.get(f):
            return False
    return True


def _body_date(body: dict) -> str | None:
    """The event day as ISO date, for the (human-readable) state record."""
    start = body.get("start", {})
    if "date" in start:
        return start["date"]
    if "dateTime" in start:
        return start["dateTime"][:10]
    return None


def _state_entry(body: dict) -> dict:
    return {"date": _body_date(body), "summary": body.get("summary")}


def reconcile(
    service, calendar_id, uid_prefix, pairs, tzname, dry_run: bool, state=None
) -> dict:
    """pairs: list of (uid, body|None). None body = skipped-past event that
    should still count as 'current' so it isn't deleted.

    `state` (see sync_state) makes manual deletions stick: an event we synced
    before, still in the plan, but now missing from the calendar was deleted by
    the user, so we tombstone it and never re-create it."""
    existing = list_existing(service, calendar_id, uid_prefix)
    if state is None:
        state = {"synced": {}, "tombstones": {}}
    synced, tombstones = state["synced"], state["tombstones"]
    prior_synced = set(synced)  # what we had created as of the previous run
    current_uids = set()
    new_synced: dict[str, dict] = {}  # this prefix's events we still manage
    created = updated = unchanged = skipped_past = deleted = kept_past = 0
    honored_deletions = 0

    for uid, body in pairs:
        current_uids.add(uid)
        if body is None:
            skipped_past += 1
            continue
        if uid in tombstones:
            honored_deletions += 1  # you cancelled this earlier - stay away
            continue
        existing_event = existing.get(uid)
        if existing_event is None:
            if uid in prior_synced:
                # We created this before and it is still in the plan, yet it is
                # gone from the calendar -> you deleted it. Respect that.
                tombstones[uid] = _state_entry(body)
                honored_deletions += 1
                continue
            if not dry_run:
                service.events().import_(calendarId=calendar_id, body=body).execute(num_retries=3)
            created += 1
            new_synced[uid] = _state_entry(body)
        elif _unchanged(existing_event, body):
            unchanged += 1
            new_synced[uid] = _state_entry(body)
        else:
            # events.import() rejects an update whose sequence is below the
            # event's current one ("Invalid sequence value"). Carry the existing
            # sequence forward so the update is accepted (Google bumps it).
            body["sequence"] = existing_event.get("sequence", 0)
            if not dry_run:
                service.events().import_(calendarId=calendar_id, body=body).execute(num_retries=3)
            updated += 1
            new_synced[uid] = _state_entry(body)

    for uid, existing_event in existing.items():
        if uid not in current_uids:
            # Past events are historical - never delete them, even if their
            # plan has aged out of the download set.
            if _existing_is_past(existing_event, tzname):
                kept_past += 1
                continue
            if not dry_run:
                service.events().delete(calendarId=calendar_id, eventId=existing_event["id"]).execute(num_retries=3)
            deleted += 1

    # Replace only this prefix's synced entries (leave other teams' alone).
    for uid in [u for u in synced if u.startswith(uid_prefix)]:
        del synced[uid]
    synced.update(new_synced)

    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "deleted": deleted,
        "honored_deletions": honored_deletions,
        "skipped_past": skipped_past,
        "kept_past": kept_past,
        "total": len(current_uids),
    }


# ---------------------------------------------------------------------------
# Per-team sync
# ---------------------------------------------------------------------------

def _mih_intervals(service, config, events):
    """Busy intervals of existing myice events overlapping the plan window."""
    prefix = config.get("mih_uid_prefix", DEFAULT_MIH_UID_PREFIX)
    # If our own prefix sits under the myice prefix (e.g. myice "ehc-" vs our
    # "ehc-wp-"), exclude our own events so we don't treat them as myice.
    own_prefix = config.get("uid_prefix", "ehc-")
    exclude = own_prefix if own_prefix != prefix and own_prefix.startswith(prefix) else None
    starts = [e.start_datetime() for e in events]
    ends = [e.end_datetime() for e in events]
    if not starts:
        return []
    return list_event_intervals(
        service, config["calendar_id"], prefix, min(starts), max(ends),
        exclude_prefix=exclude,
    )


def _record_superseded(state: dict, removed: list[Event], uid_prefix: str) -> None:
    """Remember the events the myice feed took over (mih_overlap=REMOVE), so a
    later run cannot re-create them. See sync_state's "superseded" bucket."""
    store = state.setdefault("superseded", {})
    for event in removed:
        store[_uid(event, uid_prefix)] = {
            "date": event.day_date.isoformat(),
            "summary": event.summary,
        }


def _drop_superseded(events: list[Event], state: dict, uid_prefix: str):
    """Drop the events myice took over in an earlier run. They are gone from
    the calendar already; keeping them out means that when the myice entry
    disappears - the player was reported absent - the plan event stays away
    instead of reappearing (and stops flapping on every myice feed change).

    Returns (kept, dropped_count)."""
    superseded = state.get("superseded") or {}
    if not superseded:
        return events, 0
    kept = [e for e in events if _uid(e, uid_prefix) not in superseded]
    return kept, len(events) - len(kept)


def sync_team(service, config: dict, pdfs, dry_run: bool, state=None) -> dict:
    tzname = config.get("timezone", DEFAULT_TIMEZONE)
    uid_prefix = config.get("uid_prefix", "ehc-")
    if state is None:
        state = {"synced": {}, "tombstones": {}, "superseded": {}}

    events: list[Event] = []
    for pdf in pdfs:
        events.extend(safe_extract(pdf, config))

    # Fill the gaps around the Wochenplan from the team's season Spielplan:
    # future games it doesn't cover yet, and markers for games missing from a
    # week it does cover (probable cancellations). The Wochenplan wins wherever
    # it has a game, so this only adds, never overrides.
    today = datetime.now(ZoneInfo(tzname)).date()
    extra, spielplan_stats = spielplan_supplement(
        config, events, covered_dates(pdfs), today
    )
    events.extend(extra)

    # Resolve overlaps with the authoritative myice feed.
    policy = validate_policy(config.get("mih_overlap", KEEP))
    superseded = 0
    kept_cross_kind: list[Event] = []
    kept_unknown: list[tuple[Event, list[str]]] = []
    if policy != KEEP:
        removed: list[Event] = []
        try:
            intervals = _mih_intervals(service, config, events)
            events = resolve_mih_overlap(
                events, intervals, policy, removed=removed,
                kept_cross_kind=kept_cross_kind, kept_unknown=kept_unknown,
            )
        except Exception as exc:  # never abort a sync over overlap lookup
            print(f"  WARN: myice overlap check failed: {exc}")
        if policy == REMOVE:
            # Once myice owns a slot it keeps it: record what it just took over
            # and keep out what it took over before. Otherwise the myice entry
            # being removed (the player was reported absent) would resurrect
            # the plan event on the next run. Only REMOVE does this - under
            # SHADOW/KEEP the event stays on the calendar anyway, so the bucket
            # is deliberately ignored.
            _record_superseded(state, removed, uid_prefix)
            events, superseded = _drop_superseded(events, state, uid_prefix)

        # Only a myice entry of the same kind replaces a plan event, so e.g. a
        # U14-A game under an all-U14 ice training stays. Say so, so the run
        # shows it rather than leaving it to be inferred from the calendar -
        # but never claim "kept" for an event the superseded bucket still
        # holds back (one recorded before kinds were compared).
        held = (state.get("superseded") or {}) if policy == REMOVE else {}
        for event in list(kept_cross_kind):
            if _uid(event, uid_prefix) in held:
                kept_cross_kind.remove(event)
                print(f"  cross-kind, but held by superseded (see docs/cancelling.md): "
                      f"{event.day_date} {event.summary}")
            else:
                print(f"  kept (cross-kind): {event.day_date} {event.summary}")
        for event, uids in kept_unknown:
            print(f"  WARN: kept, unclassifiable myice entries: "
                  f"{event.day_date} {event.summary} <- {', '.join(uids)}")

    # Manually cancelled events: drop them here so reconcile deletes any that
    # are still on the calendar and never re-creates them.
    before_cancel = len(events)
    events = apply_cancellations(events, config.get("cancellations", []))
    cancelled = before_cancel - len(events)

    pairs = []
    for event in events:
        # Never skip a fail-loud error marker.
        if SKIP_PAST_EVENTS and not event.is_error and _is_past(event, tzname):
            pairs.append((_uid(event, uid_prefix), None))
        else:
            pairs.append((_uid(event, uid_prefix), event_to_body(event, config, uid_prefix)))

    result = reconcile(
        service, config["calendar_id"], uid_prefix, pairs, tzname, dry_run, state
    )
    result["team"] = config["team"]
    result["errors"] = sum(1 for e in events if e.is_error)
    result["cancelled"] = cancelled
    result["superseded"] = superseded
    result["kept_cross_kind"] = len(kept_cross_kind)
    result["kept_unknown"] = len(kept_unknown)
    result.update(spielplan_stats)
    return result


def main():
    parser = argparse.ArgumentParser(description="Sync Wochenplan events to Google Calendar.")
    parser.add_argument(
        "--apply", action="store_true",
        help="actually write to the calendar (default: dry-run, writes nothing)",
    )
    args = parser.parse_args()
    dry_run = not args.apply

    pdfs = latest_local_pdfs()
    print(f"{'DRY-RUN' if dry_run else 'APPLY'}: {len(pdfs)} weeks, {len(CONFIGS)} team(s)\n")

    service = get_calendar_service()
    state = sync_state.load(STATE_FILE)
    for config in CONFIGS:
        try:
            result = sync_team(service, config, pdfs, dry_run, state)
            print(json.dumps(result, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"team": config.get("team"), "error": str(exc)}))

    # Persist state only on a real run; a dry-run must write nothing.
    if not dry_run:
        sync_state.save(STATE_FILE, state)

    if dry_run:
        print("\nDry-run only - nothing was written. Re-run with --apply to sync.")


if __name__ == "__main__":
    main()
