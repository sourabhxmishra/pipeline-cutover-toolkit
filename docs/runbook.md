# Cutover runbook (operator checklist)

The executable version of this runbook is `cutover.yaml`; this page is the
human checklist around it.

## Before

- [ ] `python -m cutover seed` (demo) — in production: confirm v2 backfill window and source freeze, if any.
- [ ] `python -m cutover plan` — read every step; confirm no step leaves both schedules on (the planner enforces this, but read it anyway).
- [ ] Confirm the freshness webhook points at a test channel you are watching.
- [ ] Note the current state: `python -m cutover status`.

## During

- [ ] `python -m cutover run` — watch the timestamped step log. Parity must PASS before any schedule changes; the engine stops by itself if a precheck or verify fails.
- [ ] If it stops: read the failed step in the error, fix the cause, re-run (completed steps are skipped) — or roll back with the command the error prints.

## After

- [ ] `python -m cutover status` — v1 paused, v2 enabled, view pointing at v2.
- [ ] `python -m cutover freshness` — v2 data fresh within budget.
- [ ] Keep the JSONL step log with the change record.

## Rollback

```bash
python -m cutover rollback --to-step 2   # back to "parity proven, v1 still live"
python -m cutover rollback --to-step 0   # undo everything
python -m cutover status                 # verify schedules + view
```

Rollback runs each completed step's `rollback` operation in reverse order
and re-checks the both-schedules guard after each one, so v1 is only
re-enabled after v2 is paused.
