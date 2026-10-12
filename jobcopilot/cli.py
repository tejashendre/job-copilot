"""Command line entry point. Each slice adds its own subcommand here."""

from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobcopilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config", help="load and validate every file in config/")
    args = parser.parse_args(argv)

    if args.command == "check-config":
        from jobcopilot import config

        prefs = config.preferences()
        rules = config.visa_rules()
        markets = sum(len(v) for k, v in prefs["markets"].items() if k != "switched_off")
        print(f"config ok: {markets} priority markets, {len(rules)} visa rules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
