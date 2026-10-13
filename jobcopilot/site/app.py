"""FastAPI app: Today page, Apply / Save / Skip(reason). Basic auth from env; no JS framework."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobcopilot.models import Event
from jobcopilot.site import store

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
security = HTTPBasic()
ACTIONS = {"apply": "applied", "save": "saved", "skip": "skipped"}


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Job Copilot", docs_url=None, redoc_url=None, openapi_url=None)

    def auth(creds: HTTPBasicCredentials = Depends(security)) -> None:
        user = os.environ.get("JOBCOPILOT_SITE_USER", "")
        password = os.environ.get("JOBCOPILOT_SITE_PASSWORD", "")
        ok = bool(user and password) and secrets.compare_digest(creds.username.encode(), user.encode()) \
            and secrets.compare_digest(creds.password.encode(), password.encode())
        if not ok:  # a missing password in env locks the site rather than opening it
            raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Basic"})

    @app.get("/")
    def index(request: Request, all: int = 0, page: int = 1, country: str = "", visa: str = "",
              remote: str = "", _: None = Depends(auth)):
        jobs = store.load_jobs(data_dir)
        path = store.events_path()
        events = store.read_events(path)
        view = store.today_page(jobs, events, include_seen=bool(all), country=country, visa=visa,
                                remote=remote, page=page)
        since = store.last_visit(events)
        query = {k: v for k, v in (("all", "1" if all else ""), ("country", country), ("visa", visa),
                                   ("remote", remote)) if v}
        response = TEMPLATES.TemplateResponse(request, "today.html", {
            **view, "since": since, "show_all": bool(all), "country": country, "visa": visa,
            "remote": remote, "query": urlencode(query)})
        # Opening the page counts as a visit: the next one shows only what arrives after this.
        # Viewing the full list, or paging past the first page, does not move the marker.
        if not all and view["page"] == 1:
            store.append_event(path, Event(ts=store.now_iso(), type="shown",
                                           payload={"count": len(view["rows"])}))
        return response

    @app.post("/jobs/{job_id}/{action}")
    async def decide(job_id: str, action: str, request: Request, _: None = Depends(auth)):
        if action not in ACTIONS:
            raise HTTPException(404)
        if job_id not in {j.id for j in store.load_jobs(data_dir)}:
            raise HTTPException(404)
        form = parse_qs((await request.body()).decode("utf-8"))
        payload: dict = {}
        if action == "skip":
            reason = (form.get("reason", [""])[0]).strip()
            if not reason:
                raise HTTPException(422, "Skip needs a reason")
            payload["reason"] = reason
        store.append_event(store.events_path(), Event(ts=store.now_iso(), type=ACTIONS[action],
                                                      job_id=job_id, payload=payload))
        return RedirectResponse("/?all=1", status_code=303)

    return app
