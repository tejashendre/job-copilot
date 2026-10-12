"""Command line entry point. Each slice adds its own subcommand here."""

from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobcopilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config", help="load and validate every file in config/")
    collect = sub.add_parser("collect", help="fetch due boards from data/companies.csv and rewrite data/")
    collect.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    args = parser.parse_args(argv)

    if args.command == "check-config":
        from jobcopilot import config

        prefs = config.preferences()
        rules = config.visa_rules()
        markets = sum(len(v) for k, v in prefs["markets"].items() if k != "switched_off")
        print(f"config ok: {markets} priority markets, {len(rules)} visa rules")
    elif args.command == "collect":
        from pathlib import Path

        from jobcopilot import config
        from jobcopilot.collect import runner

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        if not (data_dir / "companies.csv").exists():
            print(f"no registry: {data_dir / 'companies.csv'} is missing (slice 1.3 seeds it)")
            return 1
        h = runner.run(data_dir)
        print(f"collect: {h.boards_ok} boards ok, {len(h.boards_failed)} failed, "
              f"{h.jobs_seen} jobs seen, {h.jobs_live} live, {h.jobs_closed} closed")
        for line in h.boards_failed:
            print(f"  failed {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
