"""CLI: seed / plan (dry run) / run / rollback --to-step N / status / freshness."""
from __future__ import annotations

import argparse
import os
import sys

from . import db as dbmod
from . import engine, pipelines
from . import freshness as freshness_mod
from .config import ConfigError, load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cutover",
        description="Config-driven pipeline cutover toolkit (synthetic demo).")
    parser.add_argument("--config", default="cutover.yaml",
                        help="path to cutover.yaml (default: cutover.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_seed = sub.add_parser("seed", help="create the simulated v1/v2 pipelines and data")
    p_seed.add_argument("--rows", type=int, default=50)

    sub.add_parser("plan", help="dry run: print steps, simulate guards, change nothing")
    sub.add_parser("run", help="execute the cutover steps in order")

    p_rb = sub.add_parser("rollback", help="undo completed steps after --to-step")
    p_rb.add_argument("--to-step", type=int, required=True,
                      help="step number to roll back to (0 = undo everything)")

    sub.add_parser("status", help="show schedules, view target and completed steps")

    p_fresh = sub.add_parser("freshness", help="check latest _loaded_at; alert if stale")
    p_fresh.add_argument("--webhook-url", default=None,
                         help="alert webhook (default: value of the env var named in config)")
    p_fresh.add_argument("--max-age-minutes", type=float, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)

        if args.command == "seed":
            conn = dbmod.connect(cfg.database)
            counts = pipelines.seed(conn, rows=args.rows)
            print(f"Seeded synthetic data: {counts} rows; schedules={dbmod.get_schedules(conn)}; "
                  f"view current_appointments -> {dbmod.view_target(conn, 'current_appointments')}")
            return 0

        if args.command == "plan":
            for line in engine.plan(cfg):
                print(line)
            return 0

        if args.command == "run":
            state = engine.run(cfg)
            print(f"Cutover complete. Completed: {state['completed']}")
            print(f"Step log: {state.get('log_file')}")
            return 0

        if args.command == "rollback":
            state = engine.rollback(cfg, to_step=args.to_step)
            print(f"Rolled back to step {args.to_step}. Completed: {state['completed']}")
            return 0

        if args.command == "status":
            conn = dbmod.connect(cfg.database)
            dbmod.init_db(conn)
            state = engine.load_state(cfg)
            print(f"cutover: {cfg.name}")
            print(f"schedules: {dbmod.get_schedules(conn)}")
            print(f"view current_appointments -> "
                  f"{dbmod.view_target(conn, 'current_appointments')}")
            print(f"completed steps: {state['completed']}")
            print(f"failed step: {state.get('failed_step')}")
            return 0

        if args.command == "freshness":
            conn = dbmod.connect(cfg.database)
            dbmod.init_db(conn)
            tables = cfg.freshness_tables or ["v2_appointments"]
            max_age = args.max_age_minutes or cfg.freshness_max_age_minutes
            webhook = args.webhook_url or os.environ.get(cfg.webhook_env)
            results = freshness_mod.check_and_alert(conn, tables, max_age, webhook)
            for r in results:
                print(r.summary())
            stale = [r for r in results if r.stale]
            if stale:
                print(f"ALERT: {len(stale)} stale table(s)"
                      + (" (webhook notified)" if webhook else " (no webhook configured)"))
                return 1
            print("All tables fresh.")
            return 0

    except (ConfigError, engine.CutoverError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
