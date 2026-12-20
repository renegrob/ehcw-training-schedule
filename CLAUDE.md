# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Fetches EHC Winterthur "Wochenplan" PDFs plus each team's game schedule (SIHF game
center, season "Spielplan" PDF as fallback) and syncs
the derived training/game events into Google Calendar (idempotent upsert, same
approach as the sibling `../aws-ical-sync`, shared service-account secret).

## Commands

```bash
uv sync                                                   # install deps (Python 3.12, uv)
uv run python -m unittest discover -s . -p "test_*.py"    # run all tests
uv run python -m unittest test_sync                       # one module
uv run python -m unittest test_sync.TestName.test_x       # one test

uv run python main.py            # fetch Wochenplan PDFs -> markdown/ (inspection only)
uv run python list_events.py     # offline event preview -> events.txt (no Google calls, no key)
uv run python verify_spielplan.py ["U14 A"]   # cross-check Wochenplan games vs SIHF/Spielplan
uv run python sync.py [--apply]  # dry-run by default; --apply writes to the calendar
./run-local.sh [--apply|--list]  # fetch then sync/list using the LOCAL Google key
SKIP_FETCH=1 ./run-local.sh      # skip download, use PDFs already on disk
source ./aws-login.sh            # needed before ./run-local.sh --apply (shared S3 state)
```

The sync state (tombstones + what we created) is shared with the deployed Lambda
via S3, so local runs cannot diverge from it: `--apply` requires AWS credentials,
a dry-run falls back to the local file with a loud warning. See
[docs/running.md](docs/running.md#the-sync-state-is-shared-with-the-deployed-lambda).

## Where things are

- **Architecture / data flow:** [docs/architecture.md](docs/architecture.md) — the
  fetch → parse → extract → supplement → reconcile → sync chain.
- **Running:** [docs/running.md](docs/running.md). **Config & secrets:**
  [docs/configuration.md](docs/configuration.md). **Spielplan:**
  [docs/spielplan.md](docs/spielplan.md). **Cancelling:**
  [docs/cancelling.md](docs/cancelling.md). **Deploy:** [docs/deploy.md](docs/deploy.md).
- **Rules you must follow** live in [`.claude/rules/`](.claude/rules/):
  - [invariants.md](.claude/rules/invariants.md) — fail-loud markers, idempotency,
    `source=ehcw-trainings` scoping, past-events-untouched, tentative-vs-confirmed.
  - [pdf-parsing.md](.claude/rules/pdf-parsing.md) — pdfplumber, not docling; why.
  - [secrets-and-config.md](.claude/rules/secrets-and-config.md) — gitignored keys and
    `sync_configs.py`; edit `sync_configs_example.py` instead.

## Conventions

- `team` labels must be **exact** ("U14 A" ≠ "U14 Elit" ≠ "U14 Top").
- Every module has a `test_*.py` (unittest). Keep them green; prefer testing
  extracted-event behavior over parser internals.
- Team config is `sync_configs.py` (gitignored); scripts fall back to
  `sync_configs_example.py` so they still run without it.
- **CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every
  push and PR: `uv sync --locked`, `py_compile`, the tests, a check that
  `requirements.txt` matches `uv export --no-dev --no-hashes`, and `bash -n` over
  the shell scripts, on Python 3.12. It has no secrets and no gitignored files
  (`sync_configs.py`, `downloads/`): if a test needs them, fix the test (synthetic
  data, as in `test_spielplan_events.py`), never add the files or a secret. The
  only expected skip is the local-only real-Spielplan smoke test. After a
  dependency change, regenerate `requirements.txt` with that `uv export` command.
