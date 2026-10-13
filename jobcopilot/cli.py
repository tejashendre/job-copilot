"""Command line entry point. Each slice adds its own subcommand here."""

from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobcopilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config", help="load and validate every file in config/")
    reg = sub.add_parser("registry", help="build data/companies.csv from the seed list and yc-oss")
    reg.add_argument("--no-yc", action="store_true", help="seed boards only")
    reg.add_argument("--yc-limit", type=int, default=None, help="probe only the first N hiring YC companies")
    collect = sub.add_parser("collect", help="fetch due boards from data/companies.csv and rewrite data/")
    collect.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    sp = sub.add_parser("sponsors", help="flag registry companies from the UK and NL sponsor registers")
    sp.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    sp.add_argument("--discover-limit", type=int, default=300,
                    help="probe ATS boards for the first N unmatched sponsors per register (0 = flags only)")
    args = parser.parse_args(argv)

    if args.command == "check-config":
        from jobcopilot import config

        prefs = config.preferences()
        rules = config.visa_rules()
        markets = sum(len(v) for k, v in prefs["markets"].items() if k != "switched_off")
        print(f"config ok: {markets} priority markets, {len(rules)} visa rules")
    elif args.command == "registry":
        import logging

        from jobcopilot.registry.build import build

        from pathlib import Path

        log_path = Path("data") / "registry.log"
        log_path.parent.mkdir(exist_ok=True)
        # INFO to data/registry.log (git-ignored), warnings to the console; the counts are printed by build().
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                            handlers=[logging.FileHandler(log_path, encoding="utf-8")])
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        logging.getLogger().addHandler(console)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        build(use_yc=not args.no_yc, yc_limit=args.yc_limit)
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
    elif args.command == "sponsors":
        from pathlib import Path

        from jobcopilot import config
        from jobcopilot.registry import sponsors

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        if not (data_dir / "companies.csv").exists():
            print(f"no registry: {data_dir / 'companies.csv'} is missing")
            return 1
        print("sponsors:")
        sponsors.build(data_dir / "companies.csv", discover_limit=args.discover_limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
