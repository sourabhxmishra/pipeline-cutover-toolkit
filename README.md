# Pipeline Cutover Toolkit

Config-driven cutover from an old data pipeline to a new one — with prechecks, step verification, hard safety guards, freshness alerts and one-command rollback.

## Why

Migrating a production pipeline is mostly not about the new code; it is about the switch. The risky moments are well known: both schedules running at once and double-loading, consumers pointed at a half-verified table, a failed check halfway through with no written-down way back. This toolkit turns the cutover runbook into executable config: every step declares `precheck` / `action` / `verify` / `rollback`, the engine enforces the guards, and rollback is a command, not a memory exercise.

All data here is synthetic (invented residents at a made-up community). The whole demo runs locally on SQLite — no Docker, no server, no accounts.

## Architecture

```mermaid
flowchart LR
    YAML[cutover.yaml<br/>steps: precheck/action/verify/rollback] --> ENGINE[Cutover engine<br/>plan / run / rollback]
    ENGINE --> GUARDS[Guards<br/>never both schedules on<br/>stop on verify failure]
    ENGINE --> LOG[Timestamped JSONL<br/>step log]
    ENGINE --> V1[(v1_appointments)]
    ENGINE --> V2[(v2_appointments)]
    V1 --> VIEW{{current_appointments view}}
    V2 --> VIEW
    ENGINE --> PARITY[Parity precheck<br/>row counts + key sets + value diffs]
    FRESH[Freshness monitor<br/>latest _loaded_at] --> WEBHOOK[Test webhook alert]
    V2 --> FRESH
```

- **Simulated pipelines** (`src/cutover/pipelines.py`): v1 and v2 jobs writing the same synthetic appointments to separate tables — the local stand-in for separate schemas. `docker-compose.yml` shows the equivalent Postgres layout as code; it is optional and not needed to run or test anything.
- **Engine** (`src/cutover/engine.py`): executes typed operations from YAML (`run_pipeline`, `parity_check`, `schedule`, `repoint_view`, `freshness_check`, assertions…). Config is validated up front — a step missing any of the four phases, or naming an unknown operation, is rejected before anything runs.
- **Parity precheck** (`src/cutover/parity.py`): built in, no external dependency. Compares row counts, key sets (only-in-left / only-in-right) and per-row values, ignoring `_loaded_at`.
- **Freshness monitor** (`src/cutover/freshness.py`): checks `MAX(_loaded_at)` per table against an age budget and POSTs one alert to a webhook if anything is stale. The poster is injectable, so tests mock it and never touch the network.

### Guards (enforced by the engine, not the operator)

1. **Never both schedules on** — checked before a run, after every action and rollback, and simulated during `plan`, so a plan that would enable v2 before pausing v1 fails as a dry run.
2. **Stop on verify failure** — if any precheck or verify fails, no later step runs; the error names the failed step and the exact rollback command.
3. **Timestamped step log** — every phase of every step is appended to `logs/cutover-<run|rollback>-<timestamp>.jsonl` and echoed to the console.
4. **Resumable state** — completed steps are recorded in a state file; re-running skips them, and `rollback --to-step N` undoes completed steps after N in reverse order.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # optional: your own test webhook for freshness alerts

export PYTHONPATH=src       # Windows PowerShell: $env:PYTHONPATH="src"
python -m cutover seed                    # simulated v1 (live) + v2 (backfilled)
python -m cutover plan                    # dry run: prints steps, simulates guards
python -m cutover run                     # execute the cutover
python -m cutover status
python -m cutover freshness               # stale check + webhook alert if needed
python -m cutover rollback --to-step 2    # undo everything after step 2
```

Or install it properly: `pip install .` gives you the `cutover` command.

## Example output

Real output from the commands above (timestamps trimmed):

```text
$ python -m cutover seed
Seeded synthetic data: {'v1': 50, 'v2': 50} rows; schedules={'v1': True, 'v2': False}; view current_appointments -> v1_appointments

$ python -m cutover plan
Cutover plan: appointments-v1-to-v2 (6 steps, dry run -- nothing will change)
  starting schedules: {'v1': True, 'v2': False}
Step 1: backfill-v2 - Run the v2 pipeline once so it holds a full copy of the data
    precheck  tables_exist(tables=['v1_appointments', 'v2_appointments'])
    action    run_pipeline(version=v2, rows=50)
    verify    assert_row_count(table=v2_appointments, min_rows=50)
    rollback  noop(message=backfill is harmless to keep; nothing to undo)
Step 2: parity-precheck - Prove v2 produced the same records as v1 before switching anything
    ...
Step 3: pause-v1 - Pause the v1 schedule (guard: never both schedules on)
    ...
    -> schedules after step: {'v1': False, 'v2': False}
Step 4: enable-v2 - Enable the v2 schedule
    ...
    -> schedules after step: {'v1': False, 'v2': True}
...
Plan OK: no step leaves both schedules on.

$ python -m cutover run
[...] parity-precheck action: ok - parity PASS: v1_appointments=50 rows, v2_appointments=50 rows, only_in_left=0, only_in_right=0, differing_rows=0
[...] pause-v1 action: ok - schedule v1 paused
[...] enable-v2 action: ok - schedule v2 enabled
[...] repoint-view action: ok - view current_appointments -> v2_appointments
[...] freshness-verify verify: ok - v2_appointments: fresh, age=0.0 min (limit 60 min)
Cutover complete. Completed: ['backfill-v2', 'parity-precheck', 'pause-v1', 'enable-v2', 'repoint-view', 'freshness-verify']

$ python -m cutover rollback --to-step 2
[...] repoint-view rollback: ok - view current_appointments -> v1_appointments
[...] enable-v2 rollback: ok - schedule v2 paused
[...] pause-v1 rollback: ok - schedule v1 enabled
Rolled back to step 2. Completed: ['backfill-v2', 'parity-precheck']
```

## The cutover config

`cutover.yaml` is the runbook. The example migrates an appointments pipeline in six steps: backfill v2 → parity precheck → pause v1 → enable v2 → repoint the serving view → freshness verify. Every step carries its own rollback, and validation refuses a config where any phase is missing — you cannot write a step you cannot undo.

Supported operations: `noop`, `tables_exist`, `parity_check`, `run_pipeline`, `schedule`, `assert_schedule`, `repoint_view`, `assert_view_target`, `assert_row_count`, `freshness_check`.

## Freshness alerts

```bash
export ALERT_WEBHOOK_URL="https://hooks.example.com/services/your-test-webhook"
python -m cutover freshness        # exit 1 + webhook POST if a table is stale
```

Tables and the age budget come from the `freshness:` block in `cutover.yaml`. Point the webhook at your own test Slack/Teams channel. Exit code 1 on stale makes it usable from cron or a scheduler health check.

## Tests

```bash
pip install pytest ruff
ruff check src tests
PYTHONPATH=src pytest -q
```

23 tests cover: config validation (missing phase, unknown op, duplicate ids), plan being a true dry run, plan/run rejecting both-schedules-on, the happy-path cutover, idempotent re-runs, verify failure stopping later steps, rollback to a step and to zero, parity detecting missing/extra/changed rows, and freshness alerting through a mocked webhook (fresh = no call, stale = one call, empty table = stale). No Docker or network needed.

## Design decisions

- **SQLite locally, Postgres in Compose.** The mechanics being demonstrated — schedule registry, separate v1/v2 tables, a repointable view, `_loaded_at` freshness — are identical; SQLite keeps the demo zero-setup and the tests fast and hermetic.
- **Typed operations instead of shell commands in YAML.** A runbook that can run arbitrary shell is a footgun; a fixed operation vocabulary can be validated, dry-run simulated (the schedule guard in `plan`) and unit-tested.
- **Parity is built in, simply.** Row-count/key/value comparison is enough to gate this cutover and keeps the repo self-contained. A deeper checker (schema diffs, explained differences, HTML reports) is a separate tool's job.
- **State file + JSONL log over a database table for run state.** The operator can read both with `cat` mid-incident; nothing about recovery depends on the system being migrated.

## What I'd do next

- Postgres backend so the Compose topology runs the real engine against schemas `v1.*` / `v2.*`.
- A `--approve` gate per step for human-in-the-loop cutovers, with the approver recorded in the step log.
- Scheduled freshness checks with alert de-duplication (alert once per stale episode, plus a recovery message).

## License

MIT — see [LICENSE](LICENSE).
