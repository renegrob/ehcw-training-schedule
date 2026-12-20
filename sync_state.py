"""
Local sync state, so manual deletions stick.

The sync records every event it creates/keeps on the calendar in a small JSON
blob. If you then delete one of those events *in Google Calendar*, the next
`--apply` notices that an event it previously synced - one that is still in the
plan - has disappeared from the calendar, concludes you cancelled it, and writes
a permanent "tombstone" so it is never re-created.

That means you can cancel an event straight from Google Calendar (just delete
it) without it coming back on the next run, and without hand-maintaining a list.
Deletion is detected by *absence* (the event is gone from the calendar), so it
does not rely on Google retaining deleted-event tombstones.

Storage is a URI (see `location()`):
  * a plain path locally (default "sync-state.json", gitignored), or
  * "s3://bucket/key" on Lambda, where the local filesystem is ephemeral - the
    only place the state can survive between invocations. boto3 is already a
    dependency (same as the SSM secret fallback in google_calendar.py); the
    Lambda role needs s3:GetObject and s3:PutObject on that key.

The same "never re-create it" record is used for events the myice feed took
over (see the "superseded" bucket below and overlap.py).

The blob is machine-maintained. Past entries are pruned each save so it stays
small. To un-cancel an event, delete its uid from "tombstones" (or, if the
myice feed had taken it over, from "superseded").
"""

import json
import os
from datetime import date
from pathlib import Path

# Where the state lives. Local path by default; set to "s3://bucket/key" on
# Lambda (via the SYNC_STATE_URI env var) so it persists between invocations.
DEFAULT_STATE_URI = os.environ.get("SYNC_STATE_URI", "sync-state.json")

_EMPTY = {"synced": {}, "tombstones": {}, "superseded": {}}

# The buckets kept in the state file, all {uid: {"date", "summary"}}:
#   synced      - what we created/kept on the calendar last run.
#   tombstones  - what you deleted by hand; never re-created.
#   superseded  - what the myice feed took over under mih_overlap=REMOVE. Also
#                 never re-created: when such a myice entry later disappears it
#                 is because the player was reported absent, not because myice
#                 is behind the plan, so resurrecting the plan event would be
#                 wrong (and would make the event flap on every feed change).
#   sihf_cache  - {team: last good SIHF schedule CSV}, not a uid bucket: used when
#                 SIHF can't be reached so an outage changes nothing (see
#                 game_schedule.build_schedule).
_BUCKETS = ("synced", "tombstones", "superseded")


def _is_s3(uri: str) -> bool:
    return str(uri).startswith("s3://")


def _split_s3(uri: str) -> tuple[str, str]:
    bucket, _, key = uri[len("s3://"):].partition("/")
    if not bucket or not key:
        raise ValueError(f"malformed S3 URI (need s3://bucket/key): {uri!r}")
    return bucket, key


def _normalise(data: dict) -> dict:
    """Add any bucket a state file written by an older version lacks."""
    for bucket in _BUCKETS:
        data.setdefault(bucket, {})
    return data


def load(uri: str | Path = DEFAULT_STATE_URI) -> dict:
    uri = str(uri)
    if _is_s3(uri):
        import boto3
        from botocore.exceptions import ClientError

        bucket, key = _split_s3(uri)
        try:
            body = boto3.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return _normalise({})  # first run: no state yet
            raise
        return _normalise(json.loads(body))

    p = Path(uri)
    if not p.is_file():
        return _normalise({})
    return _normalise(json.loads(p.read_text()))


def prune_past(state: dict, today: date) -> dict:
    """Drop entries whose event day is in the past - past events are never
    (re-)created or deleted, so their state no longer matters."""
    for bucket in _BUCKETS:
        entries = state.get(bucket, {})
        for uid in list(entries):
            day = entries[uid].get("date")
            if day and date.fromisoformat(day) < today:
                del entries[uid]
    return state


def save(uri: str | Path = DEFAULT_STATE_URI, state=None, today: date | None = None) -> None:
    state = _EMPTY if state is None else state
    prune_past(state, today or date.today())
    payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
    uri = str(uri)
    if _is_s3(uri):
        import boto3

        bucket, key = _split_s3(uri)
        boto3.client("s3").put_object(
            Bucket=bucket, Key=key, Body=payload.encode("utf-8"),
            ContentType="application/json",
        )
        return
    Path(uri).write_text(payload)
