"""Command line entry point. Each slice adds its own subcommand here."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path


def _registry_logging() -> None:
    """INFO to data/registry.log (git-ignored), warnings to the console; counts are printed by the command."""
    log_path = Path("data") / "registry.log"
    log_path.parent.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(log_path, encoding="utf-8")])
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    logging.getLogger().addHandler(console)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobcopilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config", help="load and validate every file in config/")
    reg = sub.add_parser("registry", help="build data/companies.csv from the seed list and yc-oss")
    reg.add_argument("--no-yc", action="store_true", help="seed boards only")
    reg.add_argument("--yc-limit", type=int, default=None, help="probe only the first N hiring YC companies")
    cc = sub.add_parser("commoncrawl", help="discover ATS boards in the Common Crawl index, verify, add to the registry")
    cc.add_argument("--crawls", type=int, default=6, help="read the N newest crawls (default 6)")
    cc.add_argument("--crawl", action="append", default=None, help="crawl ID to read (repeatable), e.g. CC-MAIN-2026-39")
    cc.add_argument("--ats", action="append", default=None, help="limit to one ATS (repeatable)")
    cc.add_argument("--max-blocks", type=int, default=None, help="read at most N new index blocks per host and crawl")
    cc.add_argument("--verify-limit", type=int, default=None, help="verify at most N new tokens this run")
    collect = sub.add_parser("collect", help="fetch due boards from data/companies.csv and rewrite data/")
    collect.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    args = parser.parse_args(argv)

    if args.command == "check-config":
        from jobcopilot import config

        prefs = config.preferences()
        rules = config.visa_rules()
        markets = sum(len(v) for k, v in prefs["markets"].items() if k != "switched_off")
        print(f"config ok: {markets} priority markets, {len(rules)} visa rules")
    elif args.command == "registry":
        from jobcopilot.registry.build import build

        _registry_logging()
        build(use_yc=not args.no_yc, yc_limit=args.yc_limit)
    elif args.command == "commoncrawl":
        from jobcopilot.registry import commoncrawl
        from jobcopilot.registry.build import COMPANIES_PATH

        _registry_logging()
        report = commoncrawl.format_report(commoncrawl.run(
            COMPANIES_PATH, crawls=args.crawls, crawl_ids=args.crawl, ats=set(args.ats or []) or None,
            max_blocks=args.max_blocks, verify_limit=args.verify_limit))
        logging.getLogger("jobcopilot.registry").info("\n%s", report)
        print(report)
    elif args.command == "collect":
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
