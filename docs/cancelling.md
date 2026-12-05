# Cancelling events

Two ways, both survive re-runs:

- **Delete it in Google Calendar.** The sync records what it created in a gitignored
  `sync-state.json`. On the next `--apply` it notices that an event it previously
  synced — still in the plan — has vanished from the calendar, concludes you
  cancelled it, and tombstones it so it is never re-added. This is the no-list way:
  Google Calendar is the control surface. (Deletion is detected by *absence*, so it
  does not depend on Google keeping deleted-event tombstones. To un-cancel, remove
  the uid from `sync-state.json`'s `tombstones`.) Detection needs a real `--apply`
  run to persist state.
- **List them up front** via a team's `cancellations` in `sync_configs.py` — handy
  for a whole week away (`{"from": ..., "to": ...}`). Cancellations are applied
  *before* reconciliation, so the event is deleted if still on the calendar and never
  re-created. See `sync_configs_example.py` / `cancellations.py`.

Error markers are never cancellable — a fail-loud marker must always survive.

## A myice booking replaces the plan event for good

With `mih_overlap: "REMOVE"`, a plan event overlapping a myice booking is dropped
and its uid recorded in `sync-state.json`'s `superseded` bucket. When that myice
booking later **disappears** the plan event is *not* re-created: the myice feed has
no gaps, so a vanished booking means the player was reported absent — not that
myice is behind the plan. (It also stops the event flapping delete/create on every
feed change, and keeps a briefly-empty feed from resurrecting a week of events.)

To get such an event back, remove its uid from `superseded`. Entries are pruned
once the event day has passed, and the bucket is ignored for teams on
`KEEP`/`SHADOW` (there the event stays on the calendar anyway).

Only a myice entry of the **same kind** takes a slot over (game ↔ game,
training ↔ training). Before that rule existed, a plan game under an all-U14 ice
training was wrongly recorded here, so those entries must be removed by hand.

### Editing the `superseded` bucket

**Deploy the kind-aware sync first** (`./deploy.sh`), or the next scheduled run
records the same entries again. Do this away from the Lambda's scheduled run
time (`SCHEDULE_EXPRESSION` in `deploy.sh`: 05:00, 12:00 and 18:00): download → edit → upload is a read-modify-write, and a run in between would
have its new `synced`/`tombstones` records overwritten.

The state is shared with the deployed Lambda through S3, so back it up first.
Every entry stores the plan event's `date` and `summary` — listing them shows
exactly what will come back. Run these in one shell (bucket name from
[deploy.md](deploy.md)):

```bash
source ./aws-login.sh
STATE=s3://ehcw-trainings-<account-id>/ehcw-trainings/sync-state.json
aws s3 cp "$STATE" "${STATE%.json}.backup-$(date +%F).json"
WORK=$(mktemp -d)/sync-state.json
aws s3 cp "$STATE" "$WORK"

# List: date, summary, uid
uv run python -c 'import json,sys; s=json.load(open(sys.argv[1])); [print(v.get("date"), v.get("summary"), k) for k,v in sorted(s.get("superseded",{}).items(), key=lambda kv: kv[1].get("date",""))]' "$WORK"
```

Then either delete individual entries from `"$WORK"` in an editor, or clear the
whole bucket — any slot myice genuinely owns is re-detected and re-recorded on
the next run; only plan events whose myice entry has *already* vanished come back
(remove those again with a manual delete or a `cancellations` entry):

```bash
uv run python -c 'import json,sys; p=sys.argv[1]; s=json.load(open(p)); s["superseded"]={}; json.dump(s,open(p,"w"),ensure_ascii=False,indent=2)' "$WORK"
aws s3 cp "$WORK" "$STATE"
./run-local.sh            # dry run: check the create list before --apply
```

In the dry run, the games should now be in the create list, and the run output
should show `kept (cross-kind): <date> <summary>` lines and a non-zero
`kept_cross_kind`. A line `cross-kind, but held by superseded` means that uid is
still in the bucket.

Undo: `aws s3 cp "${STATE%.json}.backup-<date>.json" "$STATE"`.

## Sync state storage

State lives at `SYNC_STATE_URI` — a local path by default, or an `s3://bucket/key`
on Lambda (where the local filesystem is ephemeral, so S3 is the only place it
survives between invocations; the Lambda role then needs `s3:GetObject` /
`s3:PutObject` on that key). See [deploy.md](deploy.md).
