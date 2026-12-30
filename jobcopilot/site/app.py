"""FastAPI app: Today page, Apply / Save / Skip(reason). Login page with a signed session cookie
(credentials from env); HTTP Basic is still accepted for scripts. No JS framework."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobcopilot.apply import daily
from jobcopilot.models import Event
from jobcopilot.apply import resume
from jobcopilot.site import labelling, store

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _fit_filter(score: float) -> dict:
    """Jinja filter: the desired-work score as a fit percentage with a colour band (shortlist/rules.py fit)."""
    from jobcopilot import config
    from jobcopilot.shortlist.rules import Rules, fit

    global _FIT_RULES
    if _FIT_RULES is None:
        _FIT_RULES = Rules(config.target_profile(), [])
    return fit(_FIT_RULES, score)


_FIT_RULES = None
TEMPLATES.env.filters["fit"] = _fit_filter
TEMPLATES.env.globals["daily_shortlist"] = daily.SHORTLIST_PATH


def _config_data_dir():
    from jobcopilot import config
    return config.DATA_DIR


def _queue_separate() -> list[str]:
    from jobcopilot.shortlist.queue import separate_markets
    return separate_markets()


TEMPLATES.env.globals["queue_separate"] = _queue_separate()
security = HTTPBasic(auto_error=False)
COOKIE = "jc_session"
SESSION_SECONDS = 30 * 24 * 3600
ACTIONS = {"apply": "applied", "save": "saved", "skip": "skipped"}


def create_app(data_dir: Path | None = None, *, require_login: bool = True, warm: bool = False) -> FastAPI:
    """`require_login=False` is for `serve --local-no-login` only, which binds to 127.0.0.1:
    on one's own machine a login adds nothing. Any other host always needs the login."""
    app = FastAPI(title="Job Copilot", docs_url=None, redoc_url=None, openapi_url=None)
    pdf_slots = threading.BoundedSemaphore(2)

    def no_login() -> None:   # loopback-only local use; the serve command enforces 127.0.0.1
        return None

    def _key() -> bytes:   # derived from the password: changing the password signs everyone out
        return hashlib.sha256(b"jobcopilot-session:" + os.environ.get("JOBCOPILOT_SITE_PASSWORD", "").encode()).digest()

    def _sign(user: str, expires: int) -> str:
        body = base64.urlsafe_b64encode(f"{user}|{expires}".encode()).decode()
        return f"{body}.{hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()}"

    def _cookie_ok(value: str) -> bool:
        try:
            body, mac = value.rsplit(".", 1)
            if not hmac.compare_digest(mac, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()):
                return False
            user, expires = base64.urlsafe_b64decode(body.encode()).decode().rsplit("|", 1)
            return user == os.environ.get("JOBCOPILOT_SITE_USER", "") and int(expires) > time.time()
        except (ValueError, UnicodeDecodeError):
            return False

    def _creds_ok(user_in: str, pass_in: str) -> bool:
        user = os.environ.get("JOBCOPILOT_SITE_USER", "")
        password = os.environ.get("JOBCOPILOT_SITE_PASSWORD", "")
        # a missing password in env locks the site rather than opening it
        return bool(user and password) and secrets.compare_digest(user_in.encode(), user.encode()) \
            and secrets.compare_digest(pass_in.encode(), password.encode())

    def login(request: Request, creds: HTTPBasicCredentials | None = Depends(security)) -> None:
        if os.environ.get("JOBCOPILOT_SITE_PASSWORD") and _cookie_ok(request.cookies.get(COOKIE, "")):
            return
        if creds is not None and _creds_ok(creds.username, creds.password):
            return
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            raise HTTPException(303, headers={"Location": "/login?" + urlencode({"next": nxt})})
        # No WWW-Authenticate header: that header is what makes a browser show its own popup.
        raise HTTPException(401, "Unauthorized")

    auth = login if require_login else no_login

    def _safe_next(value: str) -> str:   # only redirect within this site
        return value if value.startswith("/") and not value.startswith("//") and not value.startswith("/login") else "/"

    # Pages are 200 KB and more of repeated markup: compressed, they travel as a fraction of that.
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.get("/login")
    def login_page(request: Request, next: str = "", error: int = 0):
        return TEMPLATES.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": bool(error)},
                                          status_code=401 if error else 200)

    @app.post("/login")
    async def login_submit(request: Request):
        form = parse_qs((await request.body()).decode("utf-8"))
        nxt = _safe_next((form.get("next", [""])[0]))
        if not _creds_ok((form.get("username", [""])[0]).strip(), form.get("password", [""])[0]):
            time.sleep(0.5)   # slows guessing; this is a single-user site
            return RedirectResponse("/login?" + urlencode({"next": nxt, "error": 1}), status_code=303)
        response = RedirectResponse(nxt, status_code=303)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(COOKIE, _sign(os.environ["JOBCOPILOT_SITE_USER"], int(time.time()) + SESSION_SECONDS),
                            max_age=SESSION_SECONDS, httponly=True, samesite="lax", secure=secure)
        return response

    @app.post("/logout")
    def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE)
        return response

    @app.get("/healthz")
    def healthz() -> dict:
        """Liveness for the container healthcheck; no login and no job or personal data."""
        return {"ok": True}

    # The All jobs page sorted by kind of relevance: the shortlist's own classes, over every market.
    SEGMENTS = (("apply", "Apply now"), ("review", "Review"), ("stretch", "Technical stretch"),
                ("low", "Low match"), ("outside", "Outside your markets"))

    preparing: list = []   # the one background assessment started by a page that could not wait for it

    def _segment_of(wait: bool) -> dict[str, str] | None:
        """Job id -> kind of relevance, from the every-market view. Assessing that view takes seconds on a
        cold start, so unless a kind was asked for (`wait`) the page does not wait: it starts the work in
        the background and shows the list without the kinds this once."""

        from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, STRETCH

        ready = (warm_views.get("views") or {}).get("all") if warm or warm_views.get("stamp") == _stamp() else None
        if ready is None and shortlist_cache.get("stamp") == _stamp():
            ready = shortlist_cache.get("all")
        if ready is None and not wait:
            if not any(th.is_alive() for th in preparing):
                preparing[:] = [threading.Thread(target=_warm_once, name="shortlist-prepare", daemon=True)]
                preparing[0].start()
            return None
        names = {APPLY_NOW: "apply", REVIEW: "review", STRETCH: "stretch"}
        return {j.get("id"): names.get(a.klass, "low") for j, a in (ready or _shortlist_view("all"))["assessed"]}

    @app.get("/")
    def index(request: Request, all: int = 0, page: int = 1, country: str = "", visa: str = "",
              remote: str = "", fit: str = "", _: None = Depends(auth)):
        jobs = store.load_jobs(data_dir)
        path = store.events_path()
        events = store.read_events(path)
        labels = store.read_labels(store.labels_path())
        fit = fit if fit in dict(SEGMENTS) else ""
        # A job labelled "no" has been decided: it leaves the new-jobs view, and stays under "all" so the label can be changed.
        refused = {jid for jid, row in labels.items() if row["label"] == "no"}
        kinds = _segment_of(wait=bool(fit))

        def page_of(everything: bool) -> dict:
            return store.today_page(jobs, events, include_seen=everything, country=country, visa=visa, remote=remote,
                                    page=page, hidden=refused, segment_of=kinds, segment=fit)

        view = page_of(bool(all))
        since = store.last_visit(events)
        # Nothing arrived since the last visit: the page used to be empty. It now shows every undecided job
        # and says so; the visit marker below still moves, so tomorrow's new jobs come first again.
        nothing_new = not all and bool(since) and view["jobs_in_view"] == 0
        if nothing_new:
            view = page_of(True)
        listing_all = bool(all) or nothing_new
        query = {k: v for k, v in (("all", "1" if listing_all else ""), ("country", country), ("visa", visa),
                                   ("remote", remote), ("fit", fit)) if v}
        back = "/?" + urlencode({**query, **({"page": str(view["page"])} if view["page"] > 1 else {})})

        def link(**change) -> str:   # this view with some parameters changed; an empty value removes one
            params = {k: v for k, v in {**query, **change}.items() if v}
            return "/" + ("?" + urlencode(params) if params else "")

        response = TEMPLATES.TemplateResponse(request, "today.html", {
            **view, "since": since, "show_all": listing_all, "nothing_new": nothing_new, "country": country, "visa": visa,
            "remote": remote, "fit": fit, "segment_names": SEGMENTS, "kinds": kinds, "link": link,
            "query": urlencode(query), "labels": labels, "back": back,
            "daily": daily.progress(events, daily.application_day(store.now_iso())),
            "reasons": labelling.REASONS, "s2": store.load_sidecar("s2.jsonl", data_dir),
            "dossiers": store.load_sidecar("dossiers.jsonl", data_dir)})
        # Opening the page counts as a visit: the next one shows only what arrives after this.
        # Viewing the full list, or paging past the first page, does not move the marker.
        if not all and view["page"] == 1:
            store.append_event(path, Event(ts=store.now_iso(), type="shown",
                                           payload={"count": len(view["rows"])}))
        return response

    @app.get("/label")
    def label_mode(request: Request, skip: str = "", _: None = Depends(auth)):
        jobs = store.load_jobs(data_dir)
        labels = store.read_labels(store.labels_path())
        skipped = {s for s in skip.split(",") if s}
        job, bucket = labelling.next_job(jobs, labels, skipped)
        counts = {k: sum(1 for r in labels.values() if r["label"] == k) for k in store.LABELS}
        return TEMPLATES.TemplateResponse(request, "label.html", {
            "job": job, "bucket": bucket, "labelled": len(labels), "counts": counts,
            "facts": labelling.facts(job) if job else [], "excerpt": labelling.excerpt(job) if job else "",
            "reasons": labelling.REASONS, "skip": ",".join(sorted(skipped)),
            "skip_next": ",".join(sorted(skipped | ({job.id} if job else set())))})

    @app.post("/label/{job_id}")
    async def label_fast(job_id: str, request: Request, _: None = Depends(auth)):
        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        form = parse_qs((await request.body()).decode("utf-8"))
        choice = (form.get("label", [""])[0]).strip()
        tags = [t for t in form.get("tag", []) if t in labelling.REASONS]
        note = (form.get("note", [""])[0]).strip()
        if choice not in store.LABELS:
            raise HTTPException(422, "Label must be apply, maybe or no")
        reason = labelling.reason_text(tags, note)
        if not reason:
            raise HTTPException(422, "Pick at least one reason or write a note")
        store.append_label(store.labels_path(), job, choice, reason, tags)
        skip = (form.get("skip", [""])[0]).strip()
        return RedirectResponse("/label" + (f"?skip={skip}" if skip else ""), status_code=303)

    @app.post("/jobs/{job_id}/label")
    async def label(job_id: str, request: Request, _: None = Depends(auth)):
        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        form = parse_qs((await request.body()).decode("utf-8"))
        choice = (form.get("label", [""])[0]).strip()
        reason = (form.get("reason", [""])[0]).strip()
        if choice not in store.LABELS:
            raise HTTPException(422, "Label must be apply, maybe or no")
        if not reason:
            raise HTTPException(422, "A label needs a short reason")
        store.append_label(store.labels_path(), job, choice, reason)
        back = (form.get("back", ["/?all=1"])[0]) or "/?all=1"
        if not back.startswith("/") or back.startswith("//"):   # only redirect within this site
            back = "/?all=1"
        return RedirectResponse(f"{back}#job-{job_id}", status_code=303)

    def _reach(job: dict, statement: str = ""):
        """Warm paths to one job's employer, from the owner's contacts file and config/network.yaml."""
        from jobcopilot import config
        from jobcopilot.reach import paths

        owner = str((config.answers().get("applicant") or {}).get("name") or "")
        return paths.build(job, store.contacts_by_company(), list(config.network().get("shared_backgrounds") or []),
                           statement=statement, owner_name=owner)

    @app.post("/network/contacts")
    async def save_contacts(request: Request, _: None = Depends(auth)):
        """Store the pasted connections export. Only name, company, position, profile link and connection
        date are kept (no e-mail address). An empty paste with remove=1 deletes the file."""
        from jobcopilot.reach import paths

        raw = await request.body()
        if len(raw) > 5_000_000:
            raise HTTPException(413, "The export is too large (limit 5 MB)")
        form = parse_qs(raw.decode("utf-8", errors="replace"))
        path = store.contacts_path()
        if form.get("remove", [""])[0] == "1":
            path.unlink(missing_ok=True)
            return RedirectResponse("/network?saved=removed", status_code=303)
        found = paths.parse_contacts(form.get("export", [""])[0])
        if not found:
            return RedirectResponse("/network?saved=none", status_code=303)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".csv.tmp")
        tmp.write_text(paths.to_csv(found), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return RedirectResponse(f"/network?saved={len(found)}", status_code=303)

    @app.post("/jobs/{job_id}/reached")
    async def reached(job_id: str, request: Request, _: None = Depends(auth)):
        """Record that the owner reached out about this job, and by which kind of path. No name is stored:
        events.jsonl is copied to GitHub, and another person's name does not belong there."""
        from jobcopilot.reach import paths

        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        form = parse_qs((await request.body()).decode("utf-8"))
        kind = form.get("path", [""])[0]
        if kind not in paths.KINDS:
            raise HTTPException(422, "path must be direct, background or cold")
        store.append_event(store.events_path(), Event(ts=store.now_iso(), type="contacted", job_id=job_id,
                                                      payload={"title": job.title, "company": job.company, "path": kind}))
        return RedirectResponse("/network#log", status_code=303)

    @app.post("/jobs/{job_id}/{action}")
    async def decide(job_id: str, action: str, request: Request, _: None = Depends(auth)):
        if action not in ACTIONS:
            raise HTTPException(404)
        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        form = parse_qs((await request.body()).decode("utf-8"))
        # Title and company travel with the decision, so the ranking can learn from it after the job closes.
        payload: dict = {"title": job.title, "company": job.company}
        if action == "skip":
            tags = [t for t in form.get("tag", []) if t in labelling.REASONS]
            reason = labelling.reason_text(tags, form.get("reason", [""])[0])
            if not reason:
                raise HTTPException(422, "Skip needs a reason")
            payload["reason"] = reason
            if tags:
                payload["tags"] = tags
        if action == "apply" and (form.get("via", [""])[0]) == "pack":
            # ARCH 8: which evidence went with which application
            payload["pack"] = [e for e in form.get("evidence", []) if e][:6]
        store.append_event(store.events_path(), Event(ts=store.now_iso(), type=ACTIONS[action],
                                                      job_id=job_id, payload=payload))
        back = (form.get("back", [""])[0]).strip()
        if not back.startswith("/") or back.startswith("//"):   # only redirect within this site
            back = "/?all=1"
        return RedirectResponse(back, status_code=303)

    shortlist_cache: dict = {}

    def _shortlist_view(market: str = "europe") -> dict:
        """The assessed view of one market, recomputed only when the published file changes."""
        from jobcopilot import config
        from jobcopilot.shortlist import build as sl

        stamp = _stamp()
        ready = warm_views.get("views")
        # Assessed in the background (below). With `warm` the thread keeps it current, so the previous file's
        # view is served for the seconds a new one takes; without it, only a view of the current file counts.
        if ready and market in ready and (warm or warm_views.get("stamp") == stamp):
            return ready[market]
        if shortlist_cache.get("stamp") != stamp:
            shortlist_cache.clear()
            shortlist_cache.update(stamp=stamp, jobs=_live_dicts())
        if market not in shortlist_cache:
            shortlist_cache[market] = sl.view(shortlist_cache["jobs"], market=market)
        return shortlist_cache[market]

    def _stamp() -> tuple:
        path, triage = store.jobs_file(data_dir), (data_dir or _config_data_dir()) / "s2.jsonl"
        return (str(path), path.stat().st_mtime_ns if path.exists() else 0, triage.stat().st_mtime_ns if triage.exists() else 0)

    def _live_dicts() -> list[dict]:
        triage = store.load_sidecar("s2.jsonl", data_dir)   # its verdict takes part in the class (shortlist/rules.py)
        return [{**j.to_dict(), "ai_verdict": (triage.get(j.id) or {}).get("verdict", "")} for j in store.load_jobs(data_dir)
                if j.s0_pass and j.status == "live" and j.visa != "CLOSED"]

    # Assessing one market view takes about 4 s on 5,799 jobs (16 Nov 2026), and there are four views. The
    # first page after each collect or restart used to pay that. With `warm`, a background thread assesses
    # every view at start and again whenever the published file changes, then swaps the result in whole:
    # a request always gets a finished view, at worst the previous file's for a few seconds.
    warm_views: dict = {}

    def _warm_once() -> bool:
        from jobcopilot.shortlist import build as sl

        stamp = _stamp()
        if warm_views.get("stamp") == stamp:
            return False
        jobs = _live_dicts()
        views = {m: sl.view(jobs, market=m) for m in sl.MARKETS}
        warm_views.update(stamp=stamp, views=views)
        return True

    if warm:
        import logging

        def _warm_loop() -> None:
            while True:
                try:
                    _warm_once()
                except Exception:   # a half-written file or a bad config must not end the loop
                    logging.getLogger(__name__).exception("shortlist warm-up failed; trying again")
                time.sleep(20)

        threading.Thread(target=_warm_loop, name="shortlist-warm", daemon=True).start()
    app.state.warm_once = _warm_once

    boost_cache: dict = {}

    def _hidden_and_boost(view: dict) -> tuple[set, dict, dict, dict]:
        """Decided jobs to hide, and what the owner's own decisions and labels add to each job's place in the list."""
        from jobcopilot.match import learn
        from jobcopilot.models import Job

        # About 0.26 s of a 0.35 s shortlist page went here (16 Nov 2026), on every request. The answer only
        # changes when the view, the decisions file or the labels file changes, so it is kept until then.
        def _mark(path: Path) -> tuple:
            try:
                st = path.stat()
                return (st.st_mtime_ns, st.st_size)
            except OSError:
                return ()

        key = (id(view["assessed"]), _mark(store.events_path()), str(store.events_path()),
               _mark(store.labels_path()), str(store.labels_path()))
        if key in boost_cache:
            return boost_cache[key][:4]
        events = store.read_events(store.events_path())
        decisions = store.latest_decisions(events)
        labels = store.read_labels(store.labels_path())
        # Applied and skipped jobs are decided; a job labelled "no" is decided too, and so is the same role under
        # another id. Saved jobs stay.
        hidden = store.hidden_jobs([j for j, _ in view["assessed"]], events, labels)
        learned = learn.load(store.labels_path(), store.events_path())
        boost = {}
        if learned.enabled:
            for j, a in view["assessed"]:
                if a.klass != "SKIP" and j.get("id") not in hidden:
                    d = learned.delta(Job.from_dict(j))
                    if d:
                        boost[j["id"]] = d
        if len(boost_cache) >= 8:
            boost_cache.clear()
        boost_cache[key] = (hidden, boost, decisions, labels, view["assessed"])   # the view is held so its id stays its own
        return boost_cache[key][:4]

    PAGE_SIZE = 40
    family_cache: dict = {}   # id of a view's assessed list -> (that list, job id -> Family), kept until the view changes

    def _families(view: dict) -> dict:
        from jobcopilot.shortlist import focus as fv
        key = id(view["assessed"])
        if key not in family_cache:
            family_cache.clear()
            family_cache[key] = (view["assessed"], fv.families_of(view["assessed"], family_rules()))
        return family_cache[key][1]

    family_rules_cache: list = []

    def family_rules():
        from jobcopilot.match import families as fam
        if not family_rules_cache:
            family_rules_cache.append(fam.rules())
        return family_rules_cache[0]

    @app.get("/shortlist")
    def shortlist(request: Request, show: str = "", country: str = "", market: str = "europe", q: str = "",
                  sort: str = "", page: int = 1, focus: str = "", family: str = "", _: None = Depends(auth)):
        from jobcopilot.shortlist import build as sl
        from jobcopilot.shortlist import focus as fv
        from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, STRETCH

        market = market if market in sl.MARKETS else "europe"
        view = _shortlist_view(market)
        hidden, boost, decisions, labels = _hidden_and_boost(view)
        classes = {"apply": (APPLY_NOW,), "review": (REVIEW,), "stretch": (STRETCH,)}.get(show, (APPLY_NOW, REVIEW))
        needle = q.strip().lower()[:80]

        def wanted(rows: list) -> list:   # the search box: words in the title or the employer's name
            return [r for r in rows if needle in f"{r[0].get('title', '')} {r[0].get('company', '')}".lower()] if needle else rows

        focus = focus if focus in fv.FOCUS else ""
        family = family if family in fv.PRIMARY + ("REVIEW",) else ""
        fams = _families(view) if focus else {}
        if focus:   # a family view (slice F.3): every class, eligibility as today; the class tabs do not apply
            picked = wanted(fv.rows(view["assessed"], fams, focus=focus, family=family, hidden=hidden, country=country, boost=boost))
        else:
            picked = wanted(sl.rows(view["assessed"], view["rules"], classes=classes, hidden=hidden, country=country, boost=boost))
        if sort == "new":   # newest first inside each class; the default is best match first
            picked.sort(key=lambda r: str(r[0].get("first_seen") or ""), reverse=True)
            picked.sort(key=lambda r: r[1].klass != APPLY_NOW)
        counts = {k: len(wanted(sl.rows(view["assessed"], view["rules"], classes=(c,), hidden=hidden, country=country)))
                  for k, c in (("apply", APPLY_NOW), ("review", REVIEW), ("stretch", STRETCH))}
        counts["both"] = len(wanted(sl.rows(view["assessed"], view["rules"], hidden=hidden, country=country)))
        if focus:
            counts.update({k: len(wanted(fv.rows(view["assessed"], fams, focus=k, hidden=hidden, country=country)))
                           for k in fv.FOCUS})
        from jobcopilot.reach import paths as reach_paths
        by_company = store.contacts_by_company()

        def known(company: str) -> tuple:   # your own contacts at this employer
            return reach_paths.find(company, by_company) if by_company else ([], [])

        today = store.now_iso()[:10]
        counts["new"] = sum(1 for j, _, _ in picked if str(j.get("first_seen") or "")[:10] == today)
        total = len(picked)
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(1, page), pages)
        shown = picked[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
        frules = family_rules()
        items = [{"job": j, "a": a, "extra": extra, "duties": sl.responsibilities(j.get("description") or ""),
                  "family": fv.label(fams.get(j.get("id")) or fv.classify(j, frules), frules),
                  "saved": decisions.get(j.get("id")) == "saved", "boost": boost.get(j.get("id"), 0.0),
                  "new": str(j.get("first_seen") or "")[:10] == today, "warm": len(known(j.get("company") or "")[0])}
                 for j, a, extra in shown]
        base = {k: v for k, v in (("market", market if market != "europe" else ""), ("show", show), ("country", country),
                                  ("q", q.strip()[:80]), ("sort", sort if sort == "new" else ""),
                                  ("focus", focus), ("family", family if focus else "")) if v}

        def link(**change) -> str:   # the same view with some parameters changed; an empty value removes one
            params = {**base, **change}
            params = {k: v for k, v in params.items() if v}
            return "/shortlist" + ("?" + urlencode(params) if params else "")

        back = link(page=str(page) if page > 1 else "")
        return TEMPLATES.TemplateResponse(request, "shortlist.html", {
            "cv_pdf": resume.can_compile(),
            "items": items, "counts": counts, "show": show, "country": country, "back": back, "market": market,
            "q": q.strip()[:80], "sort": "new" if sort == "new" else "", "page": page, "pages": pages, "total": total,
            "link": link, "active": "shortlist", "focus": focus, "family": family, "focus_names": fv.FOCUS,
            "family_names": [(c, (frules.families.get(c) or {}).get("name", "")) for c in fv.PRIMARY] + [("REVIEW", "family unclear")],
            "markets": [("europe", "Europe"), ("india", "India"), ("remote", "Remote"), ("english", "English-speaking"), ("all", "All markets"),
                        *([("separate", "Kept apart: " + ", ".join(sorted(_queue_separate())))] if _queue_separate() else [])],
            "countries": sorted({j.get("country") for j, _ in view["assessed"] if j.get("country")}),
            "status": view["status"], "assume": view["assume"], "pool": len(view["pool"]),
            "daily": daily.progress(store.read_events(store.events_path()), daily.application_day(store.now_iso())),
            "applied": sum(1 for d in decisions.values() if d == "applied"),
            "saved": sum(1 for d in decisions.values() if d == "saved"),
            "unknown_markets": not any(v != "unknown" for v in view["owner"].values()),
            "reasons": labelling.REASONS, "s2": store.load_sidecar("s2.jsonl", data_dir),
            "dossiers": store.load_sidecar("dossiers.jsonl", data_dir),
            "visa_warning": sl.visa_rules_status(store.now_iso())["warning"]})

    form_cache: dict[str, tuple[float, list | None]] = {}

    def _form_questions(job) -> tuple[list[dict] | None, str]:
        """The application form's questions: from the collector's sidecar, else read from the ATS now
        (Greenhouse and Recruitee publish them). Kept for an hour; a failed read is not an error."""
        import httpx

        from jobcopilot import config
        from jobcopilot.match import forms

        known = forms.load_rows((data_dir or config.DATA_DIR) / "forms.jsonl").get(job.id)
        if known is not None:
            return known, ""
        if job.ats not in forms.FORM_ATS:
            return None, "This employer's form cannot be read in advance. Open the posting to see its questions."
        hit = form_cache.get(job.id)
        if hit is None or time.time() - hit[0] > 3600:
            try:
                with httpx.Client(timeout=8, follow_redirects=True) as client:
                    hit = (time.time(), forms.read_form(job, client))
            except httpx.HTTPError:
                hit = (time.time(), None)
            if len(form_cache) > 500:
                form_cache.clear()
            form_cache[job.id] = hit
        if hit[1] is None:
            return None, "The form could not be read just now. Open the posting to see its questions."
        return hit[1], ("" if hit[1] else "The form asks no extra questions beyond the standard fields.")

    def _assessed_job(job_id: str):
        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        view = _shortlist_view("all")
        found = next(((j, a) for v in (view, _shortlist_view("separate")) for j, a in v["assessed"] if j.get("id") == job_id), None)
        if found is None:   # a job outside every market view (or dropped): assess it on its own
            from jobcopilot.shortlist.rules import assess
            d = job.to_dict()
            found = (d, assess(d, view["rules"], "unknown"))
        return job, *found, view["rules"]

    def _pack(job_id: str):
        from jobcopilot import config
        from jobcopilot.apply import pack as ap
        from jobcopilot.shortlist import build as sl

        job, j, a, rules = _assessed_job(job_id)
        country = sl.job_country(job.to_dict())
        questions, note = _form_questions(job)
        # the confirmed status only: the shortlist's cautious assumption is never written as an answer
        status = config.eligibility_status().get(country, "unknown")
        return job, ap.build(dict(j, country=country or j.get("country", "")), a, rules,
                             questions=questions, form_note=note, owner_status=status,
                             drafts=(store.load_sidecar("answer_drafts.jsonl", data_dir).get(job_id) or {}).get("answers"))

    @app.get("/jobs/{job_id}/pack")
    def pack_page(job_id: str, request: Request, back: str = "/shortlist", _: None = Depends(auth)):
        job, pack = _pack(job_id)
        if not back.startswith("/") or back.startswith("//"):
            back = "/shortlist"
        decision = store.latest_decisions(store.read_events(store.events_path())).get(job_id, "")
        reach = _reach(job.to_dict(), pack.statements[0]["text"] if pack.statements else "")
        from jobcopilot.apply import resume as rs
        try:
            cv, _ = rs.tailor(job.to_dict(), pack.matched)
        except (OSError, ValueError, KeyError):   # resume.yaml or the master layout missing: the pack still works
            cv = None
        return TEMPLATES.TemplateResponse(request, "pack.html", {"job": job, "pack": pack, "back": back, "reach": reach,
                                                                  "cv": cv, "cv_pdf": rs.can_compile(),
                                                                  "has_contacts": bool(store.contacts_by_company()),
                                                                  "decision": decision, "active": "shortlist"})

    @app.get("/jobs/{job_id}/pack.txt")
    def pack_text(job_id: str, _: None = Depends(auth)):
        from fastapi.responses import PlainTextResponse

        from jobcopilot.apply import pack as ap

        job, pack = _pack(job_id)
        return PlainTextResponse(ap.as_text(pack), headers={
            "Content-Disposition": f'attachment; filename="application-pack-{job_id}.txt"'})

    licence_cache: dict = {}

    def licence_of(company: str, country: str):
        """The official sponsor register entry for a job's employer (data/sponsor_registers.json), or None.
        Reloaded when the file changes (the collect saves it each day)."""
        from jobcopilot.registry.sponsors import SNAPSHOT_NAME, Registers

        path = store.jobs_file(data_dir).parent / SNAPSHOT_NAME
        try:
            mark = path.stat().st_mtime_ns
        except OSError:
            return None
        if licence_cache.get("mark") != mark:
            licence_cache.update(mark=mark, regs=Registers.load(path))
        regs = licence_cache.get("regs")
        return regs.licence(company or "", country or "") if regs else None

    TEMPLATES.env.globals["licence_of"] = licence_of

    queue_cache: dict = {}

    @app.get("/apply-queue/{name:path}")
    def apply_queue(name: str, _: None = Depends(auth)):
        """The apply queue (shortlist/queue.py) from the live data and decisions, as a file for a chat assistant.
        Building it reads every job (about 15 s), so it is kept until the jobs, decisions or labels change."""
        from fastapi.responses import PlainTextResponse

        from jobcopilot.shortlist import queue as aq

        names = {aq.TODAY_NAME, aq.QUEUE_NAME, aq.ABROAD_NAME, aq.REVIEW_NAME} | {aq.file_name(m) for m in aq.separate_markets()}
        if name not in names and not (name.startswith(aq.JD_DIR + "/") and name.endswith(".md")):
            raise HTTPException(status_code=404)

        def _mark(path: Path) -> tuple:
            try:
                st = path.stat()
                return (str(path), st.st_mtime_ns, st.st_size)
            except OSError:
                return (str(path),)

        jobs_path = store.jobs_file(data_dir)
        key = (_mark(jobs_path), _mark(store.events_path()), _mark(store.labels_path()),
               _mark(jobs_path.parent / "sponsor_registers.json"), _mark(jobs_path.parent / aq.TEXTS_NAME),
               _mark(jobs_path.parent / "s2.jsonl"))
        if queue_cache.get("key") != key:
            from jobcopilot.registry.sponsors import SNAPSHOT_NAME, Registers

            regs = Registers.load(jobs_path.parent / SNAPSHOT_NAME)
            jobs = aq.with_triage(aq.read_jobs(jobs_path), jobs_path.parent)
            q = aq.build(jobs, aq.hidden_ids(store.events_path(), store.labels_path(), jobs), regs,
                         aq.read_texts(jobs_path.parent / aq.TEXTS_NAME))
            queue_cache.update(key=key, files=aq.render(q, store.now_iso()[:10]))
        if name not in queue_cache["files"]:
            raise HTTPException(status_code=404)
        return PlainTextResponse(queue_cache["files"][name], media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name.rsplit("/", 1)[-1]}"'})

    @app.get("/jobs/{job_id}/resume.tex")
    def resume_tex(job_id: str, _: None = Depends(auth)):
        from fastapi.responses import PlainTextResponse

        from jobcopilot.apply import resume as rs

        job, _, assessment, _ = _assessed_job(job_id)
        _, source = rs.tailor(job.to_dict(), assessment.groups)
        return PlainTextResponse(source, headers={"Content-Disposition": f'attachment; filename="Resume-{job_id}.tex"',
                                                  "Cache-Control": "private, no-store"})

    @app.get("/jobs/{job_id}/resume.pdf")
    def resume_pdf(job_id: str, _: None = Depends(auth)):
        import tempfile

        from fastapi.responses import Response

        from jobcopilot.apply import resume as rs

        if not rs.can_compile():
            raise HTTPException(404, "LaTeX is not installed on this server: download the .tex instead")
        job, _, assessment, _ = _assessed_job(job_id)
        with pdf_slots, tempfile.TemporaryDirectory() as tmp:
            try:
                t, _ = rs.tailor(job.to_dict(), assessment.groups, out_dir=Path(tmp))
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise HTTPException(503, "PDF generation failed. Retry or download the LaTeX source from the pack.") from exc
            pdf = Path(tmp) / "Resume.pdf"
            if t.pages != 1 or not pdf.exists():
                raise HTTPException(503, "Could not verify a one-page PDF. Download the LaTeX source from the pack.")
            data = pdf.read_bytes()
        label = re.sub(r"[^A-Za-z0-9]+", "_", f"{job.company}_{job.title}")[:90].strip("_")
        filename = f"Resume_{label or job_id}.pdf"
        return Response(data, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/workday")
    def workday_directory(request: Request, view: str = "original", q: str = "", _: None = Depends(auth)):
        from jobcopilot.site.manual import directory

        selected = view if view in ("original", "latest", "all") else "original"
        context = directory(store.jobs_file(data_dir).parent, selected, q.strip()[:100])
        return TEMPLATES.TemplateResponse(request, "workday.html", context)

    @app.get("/guide")
    @app.get("/guide.txt")
    def guide(request: Request, _: None = Depends(auth)):
        from fastapi.responses import PlainTextResponse

        instructions = Path(__file__).with_name("guide.txt").read_text(encoding="utf-8")
        if request.url.path == "/guide.txt":
            return PlainTextResponse(instructions)
        return TEMPLATES.TemplateResponse(request, "guide.html", {"active": "guide", "instructions": instructions})

    @app.get("/market")
    def market_page(request: Request, _: None = Depends(auth)):
        """Where the matching work is: employers, job-title families and places, over every market."""
        from jobcopilot import config
        from jobcopilot.shortlist import build as sl
        from jobcopilot.shortlist import watchlist

        view = _shortlist_view("all")
        hidden, boost, _decisions, _labels = _hidden_and_boost(view)
        shown = sl.rows(view["assessed"], view["rules"], hidden=hidden, boost=boost)
        watch = watchlist.load(data_dir or config.DATA_DIR)
        summary = sl.market_summary(shown, watch)
        return TEMPLATES.TemplateResponse(request, "market.html", {
            **summary, "total": len(shown), "pool": len(view["pool"]), "active": "market",
            "watch_total": len(watch), "watch_open": sum(1 for r in watch.values() if r.get("matches"))})

    @app.get("/network")
    def network_page(request: Request, saved: str = "", _: None = Depends(auth)):
        """Warm paths first: employers with a job worth applying to where the owner already knows someone,
        and the record of who was reached out to (by kind of path, never by name). Nothing is sent."""
        from datetime import date

        from jobcopilot import config
        from jobcopilot.dossier.build import FOLLOW_UP_DAYS
        from jobcopilot.reach import paths
        from jobcopilot.shortlist import build as sl

        by_company = store.contacts_by_company()
        view = _shortlist_view("all")
        hidden, boost, _decisions, _labels = _hidden_and_boost(view)
        employers: dict[str, dict] = {}
        if by_company:
            for j, a, _extra in sl.rows(view["assessed"], view["rules"], hidden=hidden, boost=boost):
                key = paths.company_key(j.get("company") or "")
                row = employers.get(key)
                if row is None:
                    direct, related = paths.find(j.get("company") or "", by_company, j.get("title") or "")
                    if not direct and not related:
                        continue
                    row = employers[key] = {"company": j.get("company"), "direct": direct, "related": related, "jobs": []}
                if len(row["jobs"]) < 5:
                    row["jobs"].append({"id": j.get("id"), "title": j.get("title"), "klass": a.klass})
        ordered = sorted(employers.values(), key=lambda r: (not r["direct"], -len(r["direct"]), str(r["company"]).lower()))
        events = store.read_events(store.events_path())
        today = date.fromisoformat(store.now_iso()[:10])
        log = []
        for e in events:
            if e.get("type") != "contacted" or not e.get("job_id"):
                continue
            on = str(e.get("ts") or "")[:10]
            try:
                days = (today - date.fromisoformat(on)).days
            except ValueError:
                continue
            due = next((d for d in FOLLOW_UP_DAYS if days <= d), None)
            payload = e.get("payload") or {}
            log.append({"id": e["job_id"], "title": payload.get("title", ""), "company": payload.get("company", ""),
                        "path": payload.get("path", ""), "on": on, "days": days,
                        "next": (f"follow up on day {due} (in {due - days} days)" if due and due > days
                                 else "follow up today" if due == days else "both follow-ups are past: stop")})
        log.sort(key=lambda r: r["days"])
        return TEMPLATES.TemplateResponse(request, "network.html", {
            "active": "network", "contacts": sum(len(v) for v in by_company.values()), "companies": len(by_company),
            "employers": ordered, "log": log, "saved": saved[:12], "follow_up_days": list(FOLLOW_UP_DAYS),
            "backgrounds": list(config.network().get("shared_backgrounds") or [])})

    @app.get("/applied")
    def applied(request: Request, _: None = Depends(auth)):
        """Jobs the owner marked as applied, with the follow-up days of the reach plan. A reminder list only:
        nothing is sent."""
        from datetime import date

        from jobcopilot.apply import followup
        from jobcopilot.dossier.build import FOLLOW_UP_DAYS

        events = store.read_events(store.events_path())
        latest = store.latest_decisions(events)
        urls = {j.id: j.url for j in store.load_jobs(data_dir)}
        today = date.fromisoformat(store.now_iso()[:10])
        ordered = followup.rows(events, latest, today, urls)
        return TEMPLATES.TemplateResponse(request, "applied.html", {"rows": ordered, "follow_up_days": list(FOLLOW_UP_DAYS),
                                                                    "daily": daily.progress(events, daily.application_day(store.now_iso())),
                                                                    "active": "applied"})

    return app
