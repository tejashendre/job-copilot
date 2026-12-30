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


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _print_provider_errors(router) -> None:
    """Why providers failed this run: without it a run with dead keys or retired models reports zero and no reason."""
    for name, why in sorted(router.errors.items()):
        print(f"provider {name} failed: {why}")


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
    sp = sub.add_parser("sponsors", help="flag registry companies from the UK and NL sponsor registers")
    sp.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    sp.add_argument("--discover-limit", type=int, default=300,
                    help="probe ATS boards for the first N unmatched sponsors per register (0 = flags only)")
    sp.add_argument("--registers-only", action="store_true",
                    help="only download both registers to data/sponsor_registers.json (per-job evidence); no registry")
    nm = sub.add_parser("names", help="fill company names of Ashby and Lever boards still named by token")
    nm.add_argument("--data-dir", default=None, help="folder holding companies.csv (default: data/)")
    nm.add_argument("--limit", type=int, default=None, help="read at most N boards this run")
    ms = sub.add_parser("merge-state", help="keep main's registry rows, take run state (tiers, stats) from a data-branch copy")
    ms.add_argument("--state", required=True, help="companies.csv from the data branch")
    ms.add_argument("--data-dir", default=None, help="folder holding main's companies.csv (default: data/)")
    serve = sub.add_parser("serve", help="run the website locally (Today page); needs the `site` extra")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--local-no-login", action="store_true",
                       help="no login, only on 127.0.0.1 (this machine); refused for any other host")
    serve.add_argument("--data-dir", default=None, help="folder holding site_jobs.jsonl or jobs_live.jsonl (default: data/)")
    ev = sub.add_parser("eval-triage", help="run S2 triage on the labelled jobs found in data/ and score agreement with config/eval_labels.csv")
    ev.add_argument("--data-dir", default=None, help="folder holding jobs_live.jsonl (default: data/)")
    rs = sub.add_parser("rescore-triage", help="recompute stored S2 verdicts in data/s2.jsonl with the current rules (no AI call) and score them against the labels; read-only unless --write")
    rs.add_argument("--data-dir", default=None, help="folder holding s2.jsonl (default: data/)")
    rs.add_argument("--write", action="store_true", help="save the new verdicts; the old file is first copied to s2.jsonl.before-rescore-<UTC time>")
    fm = sub.add_parser("families", help="shadow report of primary job families (config/role_families.yaml); changes nothing, writes data/families_shadow.md")
    fm.add_argument("--data-dir", default=None, help="folder holding site_jobs.jsonl, and jobs_live.jsonl on the VPS (default: data/)")
    tr = sub.add_parser("triage", help="S2 triage and Greenhouse form pre-read for the best jobs; writes data/s2.jsonl and data/forms.jsonl")
    tr.add_argument("--data-dir", default=None, help="folder holding jobs_live.jsonl (default: data/)")
    tr.add_argument("--limit", type=int, default=200, help="best N jobs by s1_score (default 200)")
    ds = sub.add_parser("dossier", help="S3 Fit-and-Reach dossiers for the best jobs S2 did not rule out; writes data/dossiers.jsonl")
    ds.add_argument("--data-dir", default=None, help="folder holding jobs_live.jsonl and s2.jsonl (default: data/)")
    ds.add_argument("--limit", type=int, default=30, help="at most N new dossiers this run (default 30)")
    da = sub.add_parser("draft-answers", help="draft long form answers from the dossier for jobs with known form questions; writes data/answer_drafts.jsonl")
    da.add_argument("--data-dir", default=None, help="folder holding jobs_live.jsonl, dossiers.jsonl and forms.jsonl (default: data/)")
    da.add_argument("--limit", type=int, default=30, help="at most N jobs this run (default 30)")
    sl = sub.add_parser("shortlist", help="daily Europe shortlist from data/site_jobs.jsonl; writes data/shortlist_europe.md")
    sl.add_argument("--data-dir", default=None, help="folder holding site_jobs.jsonl (default: data/)")
    sl.add_argument("--today", default="", help="run date shown in the file, e.g. 2026-11-15")
    sl.add_argument("--market", default="europe", choices=["europe", "india", "english", "remote", "all"],
                    help="which view to write (default: europe)")
    aq = sub.add_parser("apply-queue", help="jobs to act on, outside India first, for a chat assistant to read; writes data/apply_queue*.md and apply_queue.json")
    aq.add_argument("--data-dir", default=None, help="folder holding site_jobs.jsonl (default: data/)")
    aq.add_argument("--today", default="", help="run date shown in the file, e.g. 2026-12-08")
    aq.add_argument("--events", default="", help="decisions file (events.jsonl); applied and skipped jobs are left out")
    aq.add_argument("--labels", default="", help="labels file (eval_labels.csv); jobs labelled no are left out")
    aq.add_argument("--registers", default="", help="saved sponsor registers (default: data/sponsor_registers.json)")
    aq.add_argument("--top", type=int, default=150, help="jobs outside India in section 1 of apply_queue.md (default 150)")
    aq.add_argument("--fetch-texts", action="store_true",
                    help="read the full posting of each job that gets a data/jd/<id>.md file from its employer's job board, "
                         "kept in data/job_texts.jsonl (network; the sync runs it)")
    es = sub.add_parser("eval-shortlist", help="score the shortlist against config/eval_labels.csv (counts with sample sizes)")
    es.add_argument("--data-dir", default=None, help="folder holding jobs_live.jsonl or site_jobs.jsonl (default: data/)")
    nt = sub.add_parser("notify", help="send the owner the daily digest or a failure alert on Telegram (off unless configured)")
    nt.add_argument("--data-dir", default=None, help="folder holding site_jobs.jsonl (default: data/)")
    nt.add_argument("--failure", default="", help="send this failure text in place of the digest")
    nt.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    rv = sub.add_parser("resume", help="one-page resume tailored to one job from config/resume.yaml; writes applications/<job>/Resume.tex (+ .pdf with LaTeX)")
    rv.add_argument("--job", default="", help="job id from data/jobs_live.jsonl or site_jobs.jsonl")
    rv.add_argument("--title", default="", help="preview for a job title alone, without a posting")
    rv.add_argument("--variant", default="", help="force a portrayal from config/resume.yaml variants")
    rv.add_argument("--data-dir", default=None, help="folder holding the jobs (default: data/)")
    rv.add_argument("--out", default="applications", help="folder for the output (default: applications/)")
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
        from jobcopilot import pipeline

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        if not (data_dir / "companies.csv").exists():
            print(f"no registry: {data_dir / 'companies.csv'} is missing (slice 1.3 seeds it)")
            return 1
        report = pipeline.collect(data_dir, embed_cache=config.ROOT / ".cache" / "embeddings.npz",
                                   enrich_cache=config.ROOT / ".cache" / "enrich.json")
        for line in report.lines():
            print(line)
    elif args.command == "sponsors":
        from jobcopilot import config
        from jobcopilot.registry import sponsors

        from datetime import date

        from jobcopilot.registry.verify import make_client

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        data_dir.mkdir(parents=True, exist_ok=True)
        print("sponsors:")
        with make_client() as client:
            snap = sponsors.fetch_snapshot(client, date.today().isoformat())
            sponsors.save_snapshot(data_dir / sponsors.SNAPSHOT_NAME, snap)
            for cc, reg in snap.items():
                print(f"  {cc} register: {len(reg['rows'])} entries, published {reg['published'] or 'not stated'}")
            if args.registers_only:
                return 0 if snap else 1
            if not (data_dir / "companies.csv").exists():
                print(f"no registry: {data_dir / 'companies.csv'} is missing")
                return 1
            sponsors.build(data_dir / "companies.csv", discover_limit=args.discover_limit, client=client,
                           snapshot=snap)
    elif args.command == "names":
        from jobcopilot import config
        from jobcopilot.registry import names

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        if not (data_dir / "companies.csv").exists():
            print(f"no registry: {data_dir / 'companies.csv'} is missing")
            return 1
        _registry_logging()
        for line in names.build(data_dir / "companies.csv", limit=args.limit):
            print(line)
    elif args.command == "merge-state":
        from jobcopilot import config
        from jobcopilot.registry.store import merge_state, read_companies, write_companies

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        registry, counts = merge_state(read_companies(data_dir / "companies.csv"), read_companies(Path(args.state)))
        write_companies(data_dir / "companies.csv", registry)
        print("merge-state: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    elif args.command == "serve":
        import os

        from jobcopilot import config

        if args.local_no_login:
            if args.host not in LOOPBACK_HOSTS:
                print("--local-no-login only serves on 127.0.0.1 or localhost; use a login for any other host")
                return 1
        elif not os.environ.get("JOBCOPILOT_SITE_PASSWORD"):
            print("JOBCOPILOT_SITE_PASSWORD is not set: refusing to serve without a login "
                  "(on this machine only, --local-no-login serves without one)")
            return 1
        import uvicorn

        from jobcopilot.site.app import create_app

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        uvicorn.run(create_app(data_dir, require_login=not args.local_no_login, warm=True), host=args.host, port=args.port)
    elif args.command == "eval-triage":
        import os

        from jobcopilot import config
        from jobcopilot.ai import Router, providers
        from jobcopilot.ai.router import Ledger
        from jobcopilot.collect.runner import iter_jobs
        from jobcopilot.match import triage

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        # The same file the site writes: on the VPS that is state/eval_labels.csv (JOBCOPILOT_LABELS_PATH),
        # not the copy inside the image, which only has the labels committed to main.
        labels_file = Path(os.environ.get("JOBCOPILOT_LABELS_PATH", str(config.CONFIG_DIR / "eval_labels.csv")))
        labels, conflicted = triage.read_labels(labels_file)
        jobs = [j for j in iter_jobs(data_dir / "jobs_live.jsonl") if j.id in labels]
        provs = providers.from_env(os.environ)
        if not provs:
            print("no provider keys in the environment (GROQ_API_KEY, GEMINI_API_KEY, ...)")
            return 1
        router = Router(provs, client=providers.httpx.Client(timeout=60), ledger=Ledger(data_dir / "ai_ledger.json"),
                        cache_path=data_dir / "ai_cache.jsonl")
        profile = (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
        results = triage.triage(router, profile, jobs)
        print(triage.evaluate(labels, results, conflicted), f"| labelled jobs found in data: {len(jobs)} of {len(labels)}")
        _print_provider_errors(router)
    elif args.command == "rescore-triage":
        import json
        import os

        from jobcopilot import config
        from jobcopilot.match import s2run, triage

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        labels_file = Path(os.environ.get("JOBCOPILOT_LABELS_PATH", str(config.CONFIG_DIR / "eval_labels.csv")))
        labels, conflicted = triage.read_labels(labels_file) if labels_file.exists() else ({}, [])
        from datetime import datetime, timezone

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        print(json.dumps(s2run.rescore(data_dir, labels, conflicted, write=args.write, stamp=stamp), indent=2))
    elif args.command == "families":
        from jobcopilot import config
        from jobcopilot.match import family_shadow

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        report = family_shadow.run(data_dir)
        print(family_shadow.render(report).split("## APPLY NOW today")[0].split("## At risk")[0].split("## Recoverable")[0])
        print(f"written: {data_dir / 'families_shadow.md'}, {data_dir / 'families_shadow.json'}, {data_dir / 'family_review_sample.csv'}")
    elif args.command == "triage":
        import os

        import httpx

        from jobcopilot import config
        from jobcopilot.ai import Router, providers
        from jobcopilot.ai.router import Ledger
        from jobcopilot.match import s2run

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        provs = providers.from_env(os.environ)
        if not provs:
            print("no provider keys in the environment (GROQ_API_KEY, GEMINI_API_KEY, ...)")
            return 1
        with httpx.Client(timeout=60) as client:
            router = Router(provs, client=client, ledger=Ledger(data_dir / "ai_ledger.json"), cache_path=data_dir / "ai_cache.jsonl")
            profile = (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
            print(s2run.run(data_dir, router, profile, limit=args.limit, client=client))
            _print_provider_errors(router)
    elif args.command == "shortlist":
        from jobcopilot.config import DATA_DIR
        from jobcopilot.shortlist.build import write

        data_dir = Path(args.data_dir) if args.data_dir else DATA_DIR
        res = write(data_dir, today=args.today, market=args.market)
        counts = ", ".join(f"{k} {v}" for k, v in sorted(res["counts"].items()))
        print(f"{args.market}: {res['pool']} jobs in view ({res['published']} published); classes: {counts or 'none'}")
        print(f"shown: {len(res['shown'])}; written: {res['path']}")
    elif args.command == "apply-queue":
        from jobcopilot.config import DATA_DIR
        from jobcopilot.shortlist import queue

        data_dir = Path(args.data_dir) if args.data_dir else DATA_DIR
        q = queue.write(data_dir, today=args.today, events=Path(args.events) if args.events else None,
                        labels=Path(args.labels) if args.labels else None, top=args.top,
                        registers=Path(args.registers) if args.registers else None, fetch_texts=args.fetch_texts)
        c = q["counts"]
        print(f"outside India {c['abroad']} ({c['abroad_apply']} apply now, {c['abroad_review']} to review, "
              f"{c['abroad_refused']} posting rules sponsorship out); India apply now {c['india_apply']}, review {c['india_review']}; left out {q['hidden']}")
        t = q.get("texts")
        print(f"job files: {q['jd_files']} in data/jd/, {q['jd_cut']} with a cut posting"
              + (f"; closed on their board and left out: {q['closed']}"
                 f"; full texts: {t['cached']} kept, {t['read']} read now, {t['failed']} failed, "
                 f"{t['unsupported']} on a board not supported, {t['left']} left for the next run" if t else ""))
    elif args.command == "eval-shortlist":
        from jobcopilot.config import DATA_DIR
        from jobcopilot.shortlist import evaluate
        from jobcopilot.site import store

        print(evaluate.run(Path(args.data_dir) if args.data_dir else DATA_DIR, store.read_labels(store.labels_path())))
    elif args.command == "notify":
        from jobcopilot import notify
        from jobcopilot.apply.daily import application_day
        from jobcopilot.config import DATA_DIR
        from jobcopilot.site.store import now_iso

        today = application_day(now_iso()).isoformat()
        text = (f"Job Copilot {today}: the daily collect FAILED. {args.failure}" if args.failure
                else notify.digest(Path(args.data_dir) if args.data_dir else DATA_DIR, today))
        print(text)
        print("dry run: nothing sent" if args.dry_run else notify.send(text))
    elif args.command in ("dossier", "draft-answers"):
        import os

        import httpx

        from jobcopilot import config
        from jobcopilot.ai import Router, providers
        from jobcopilot.ai.router import Ledger
        from jobcopilot.dossier import build

        data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
        provs = providers.from_env(os.environ)
        if not provs:
            print("no provider keys in the environment (GROQ_API_KEY, GEMINI_API_KEY, ...)")
            return 1
        with httpx.Client(timeout=60) as client:
            router = Router(provs, client=client, ledger=Ledger(data_dir / "ai_ledger.json"), cache_path=data_dir / "ai_cache.jsonl")
            profile = (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
            if args.command == "dossier":
                print(build.run(data_dir, router, profile, limit=args.limit))
            else:
                from jobcopilot.apply import answers
                print(answers.run(data_dir, router, profile, limit=args.limit))
            _print_provider_errors(router)
    elif args.command == "resume":
        from jobcopilot import config
        from jobcopilot.apply import resume as rs
        from jobcopilot.shortlist.build import job_country
        from jobcopilot.shortlist.rules import Rules, assess

        if args.job:
            from jobcopilot.site import store

            data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
            found = next((j for j in store.load_jobs(data_dir) if j.id == args.job), None)
            if found is None:
                print(f"no job {args.job!r} in {data_dir}")
                return 1
            job = found.to_dict()
        elif args.title:
            job = {"id": "preview", "title": args.title, "description": ""}
        else:
            print("give --job ID or --title TEXT")
            return 1
        rules = Rules(config.target_profile(), config.portfolio())
        status = config.eligibility_status().get(job_country(job), "unknown")
        a = assess(job, rules, status)
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(job.get("id") or "preview"))
        t, _ = rs.tailor(job, a.groups, out_dir=Path(args.out) / safe, variant=args.variant or None)
        print(rs.as_text(t))
        print(f"written: {Path(args.out) / safe / 'Resume.tex'}" + (" and Resume.pdf" if t.pages else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
