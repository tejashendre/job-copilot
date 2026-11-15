"""FastAPI app: Today page, Apply / Save / Skip(reason). Login page with a signed session cookie
(credentials from env); HTTP Basic is still accepted for scripts. No JS framework."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobcopilot.models import Event
from jobcopilot.site import labelling, store

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
security = HTTPBasic(auto_error=False)
COOKIE = "jc_session"
SESSION_SECONDS = 30 * 24 * 3600
ACTIONS = {"apply": "applied", "save": "saved", "skip": "skipped"}


def create_app(data_dir: Path | None = None, *, require_login: bool = True) -> FastAPI:
    """`require_login=False` is for `serve --local-no-login` only, which binds to 127.0.0.1:
    on one's own machine a login adds nothing. Any other host always needs the login."""
    app = FastAPI(title="Job Copilot", docs_url=None, redoc_url=None, openapi_url=None)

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

    @app.get("/")
    def index(request: Request, all: int = 0, page: int = 1, country: str = "", visa: str = "",
              remote: str = "", _: None = Depends(auth)):
        jobs = store.load_jobs(data_dir)
        path = store.events_path()
        events = store.read_events(path)
        labels = store.read_labels(store.labels_path())
        # A job labelled "no" has been decided: it leaves the new-jobs view, and stays under "all" so the label can be changed.
        refused = {jid for jid, row in labels.items() if row["label"] == "no"}
        view = store.today_page(jobs, events, include_seen=bool(all), country=country, visa=visa,
                                remote=remote, page=page, hidden=refused)
        since = store.last_visit(events)
        query = {k: v for k, v in (("all", "1" if all else ""), ("country", country), ("visa", visa),
                                   ("remote", remote)) if v}
        back = "/?" + urlencode({**query, **({"page": str(view["page"])} if view["page"] > 1 else {})})
        response = TEMPLATES.TemplateResponse(request, "today.html", {
            **view, "since": since, "show_all": bool(all), "country": country, "visa": visa,
            "remote": remote, "query": urlencode(query), "labels": labels, "back": back,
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

        folder = data_dir or config.DATA_DIR
        path = folder / "site_jobs.jsonl"
        if not path.exists():
            path = folder / "jobs_live.jsonl"
        stamp = (str(path), path.stat().st_mtime_ns if path.exists() else 0)
        if shortlist_cache.get("stamp") != stamp:
            shortlist_cache.clear()
            shortlist_cache.update(stamp=stamp, jobs=[j.to_dict() for j in store.load_jobs(data_dir)
                                                      if j.s0_pass and j.status == "live" and j.visa != "CLOSED"])
        if market not in shortlist_cache:
            shortlist_cache[market] = sl.view(shortlist_cache["jobs"], market=market)
        return shortlist_cache[market]

    def _hidden_and_boost(view: dict) -> tuple[set, dict, dict, dict]:
        """Decided jobs to hide, and what Tejas's own decisions and labels add to each job's place in the list."""
        from jobcopilot.match import learn
        from jobcopilot.models import Job

        decisions = store.latest_decisions(store.read_events(store.events_path()))
        labels = store.read_labels(store.labels_path())
        # Applied and skipped jobs are decided; a job labelled "no" is decided too. Saved jobs stay.
        hidden = {jid for jid, d in decisions.items() if d in ("applied", "skipped")}
        hidden |= {jid for jid, row in labels.items() if row["label"] == "no"}
        learned = learn.load(store.labels_path(), store.events_path())
        boost = {}
        if learned.enabled:
            for j, a in view["assessed"]:
                if a.klass != "SKIP" and j.get("id") not in hidden:
                    d = learned.delta(Job.from_dict(j))
                    if d:
                        boost[j["id"]] = d
        return hidden, boost, decisions, labels

    PAGE_SIZE = 40

    @app.get("/shortlist")
    def shortlist(request: Request, show: str = "", country: str = "", market: str = "europe", q: str = "",
                  sort: str = "", page: int = 1, _: None = Depends(auth)):
        from jobcopilot.shortlist import build as sl
        from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, STRETCH

        market = market if market in sl.MARKETS else "europe"
        view = _shortlist_view(market)
        hidden, boost, decisions, labels = _hidden_and_boost(view)
        classes = {"apply": (APPLY_NOW,), "review": (REVIEW,), "stretch": (STRETCH,)}.get(show, (APPLY_NOW, REVIEW))
        needle = q.strip().lower()[:80]

        def wanted(rows: list) -> list:   # the search box: words in the title or the employer's name
            return [r for r in rows if needle in f"{r[0].get('title', '')} {r[0].get('company', '')}".lower()] if needle else rows

        picked = wanted(sl.rows(view["assessed"], view["rules"], classes=classes, hidden=hidden, country=country, boost=boost))
        if sort == "new":   # newest first inside each class; the default is best match first
            picked.sort(key=lambda r: str(r[0].get("first_seen") or ""), reverse=True)
            picked.sort(key=lambda r: r[1].klass != APPLY_NOW)
        counts = {k: len(wanted(sl.rows(view["assessed"], view["rules"], classes=(c,), hidden=hidden, country=country)))
                  for k, c in (("apply", APPLY_NOW), ("review", REVIEW), ("stretch", STRETCH))}
        counts["both"] = len(wanted(sl.rows(view["assessed"], view["rules"], hidden=hidden, country=country)))
        today = store.now_iso()[:10]
        counts["new"] = sum(1 for j, _, _ in picked if str(j.get("first_seen") or "")[:10] == today)
        total = len(picked)
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(1, page), pages)
        shown = picked[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
        items = [{"job": j, "a": a, "extra": extra, "duties": sl.responsibilities(j.get("description") or ""),
                  "saved": decisions.get(j.get("id")) == "saved", "boost": boost.get(j.get("id"), 0.0),
                  "new": str(j.get("first_seen") or "")[:10] == today}
                 for j, a, extra in shown]
        base = {k: v for k, v in (("market", market if market != "europe" else ""), ("show", show), ("country", country),
                                  ("q", q.strip()[:80]), ("sort", sort if sort == "new" else "")) if v}

        def link(**change) -> str:   # the same view with some parameters changed; an empty value removes one
            params = {**base, **change}
            params = {k: v for k, v in params.items() if v}
            return "/shortlist" + ("?" + urlencode(params) if params else "")

        back = link(page=str(page) if page > 1 else "")
        return TEMPLATES.TemplateResponse(request, "shortlist.html", {
            "items": items, "counts": counts, "show": show, "country": country, "back": back, "market": market,
            "q": q.strip()[:80], "sort": "new" if sort == "new" else "", "page": page, "pages": pages, "total": total,
            "link": link, "active": "shortlist",
            "markets": [("europe", "Europe"), ("remote", "Remote"), ("english", "English-speaking"), ("all", "All markets")],
            "countries": sorted({j.get("country") for j, _ in view["assessed"] if j.get("country")}),
            "status": view["status"], "assume": view["assume"], "pool": len(view["pool"]),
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

    def _pack(job_id: str):
        from jobcopilot import config
        from jobcopilot.apply import pack as ap
        from jobcopilot.shortlist import build as sl

        job = next((j for j in store.load_jobs(data_dir) if j.id == job_id), None)
        if job is None:
            raise HTTPException(404)
        view = _shortlist_view("all")
        found = next(((j, a) for j, a in view["assessed"] if j.get("id") == job_id), None)
        if found is None:   # a job outside every market view (or dropped): assess it on its own
            from jobcopilot.shortlist.rules import assess
            d = job.to_dict()
            found = (d, assess(d, view["rules"], "unknown"))
        j, a = found
        country = sl.job_country(job.to_dict())
        questions, note = _form_questions(job)
        # the confirmed status only: the shortlist's cautious assumption is never written as an answer
        status = config.eligibility_status().get(country, "unknown")
        return job, ap.build(dict(j, country=country or j.get("country", "")), a, view["rules"],
                             questions=questions, form_note=note, owner_status=status)

    @app.get("/jobs/{job_id}/pack")
    def pack_page(job_id: str, request: Request, back: str = "/shortlist", _: None = Depends(auth)):
        job, pack = _pack(job_id)
        if not back.startswith("/") or back.startswith("//"):
            back = "/shortlist"
        decision = store.latest_decisions(store.read_events(store.events_path())).get(job_id, "")
        return TEMPLATES.TemplateResponse(request, "pack.html", {"job": job, "pack": pack, "back": back,
                                                                  "decision": decision, "active": "shortlist"})

    @app.get("/jobs/{job_id}/pack.txt")
    def pack_text(job_id: str, _: None = Depends(auth)):
        from fastapi.responses import PlainTextResponse

        from jobcopilot.apply import pack as ap

        job, pack = _pack(job_id)
        return PlainTextResponse(ap.as_text(pack), headers={
            "Content-Disposition": f'attachment; filename="application-pack-{job_id}.txt"'})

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

    @app.get("/applied")
    def applied(request: Request, _: None = Depends(auth)):
        """Jobs Tejas marked as applied, with the follow-up days of the reach plan. A reminder list only:
        nothing is sent."""
        from datetime import date

        from jobcopilot.dossier.build import FOLLOW_UP_DAYS

        events = store.read_events(store.events_path())
        latest = store.latest_decisions(events)
        urls = {j.id: j.url for j in store.load_jobs(data_dir)}
        today = date.fromisoformat(store.now_iso()[:10])
        rows: dict[str, dict] = {}
        for e in events:
            jid = e.get("job_id")
            if e.get("type") == "applied" and jid and latest.get(jid) == "applied":
                on = str(e.get("ts") or "")[:10]
                try:
                    days = (today - date.fromisoformat(on)).days
                except ValueError:
                    continue
                due = next((d for d in FOLLOW_UP_DAYS if days <= d), None)
                rows[jid] = {"title": (e.get("payload") or {}).get("title", ""), "company": (e.get("payload") or {}).get("company", ""),
                             "on": on, "days": days, "url": urls.get(jid, ""), "open": jid in urls,
                             "next": (f"follow up on day {due} (in {due - days} days)" if due and due > days
                                      else "follow up today" if due == days else "both follow-ups are past: stop")}
        ordered = sorted(rows.values(), key=lambda r: r["days"])
        return TEMPLATES.TemplateResponse(request, "applied.html", {"rows": ordered, "follow_up_days": list(FOLLOW_UP_DAYS),
                                                                    "active": "applied"})

    return app
