"""Adzuna search API, one request series per country. Auth: app_id and app_key query parameters.
Adzuna marks estimated salaries (`salary_is_predicted`); those are not real figures and stay empty."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, number, pause
from jobcopilot.collect.feeds.keyed import json_body, request, require
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "adzuna"
URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
COUNTRIES = ["GB", "DE", "FR", "NL", "AT", "BE", "ES", "IT", "PL", "CH", "CA", "AU", "NZ", "SG", "US"]
PAGE_SIZE = 50
ENV = ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"]
CURRENCY = {"GB": "GBP", "CH": "CHF", "PL": "PLN", "CA": "CAD", "AU": "AUD", "NZ": "NZD", "SG": "SGD", "US": "USD"}


def fetch(client: httpx.Client | None = None, *, env=None, countries: list[str] | None = None,
          max_pages: int = 1, pause_s: float = PAGE_PAUSE) -> list[Job]:
    keys = require(SOURCE, ENV, env)
    jobs: list[Job] = []
    first = True
    for country in countries or COUNTRIES:
        cc = country.upper()
        for page in range(1, max_pages + 1):
            if not first:
                pause(pause_s)
            first = False
            resp = request("GET", URL.format(country=cc.lower(), page=page), client=client,
                           params={"app_id": keys["ADZUNA_APP_ID"], "app_key": keys["ADZUNA_APP_KEY"],
                                   "results_per_page": PAGE_SIZE, "content-type": "application/json"})
            data = json_body(resp, SOURCE)
            items = data.get("results") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise BoardError("adzuna: unexpected payload shape")
            for j in items:
                try:
                    ext = str(j["id"])
                    real = str(j.get("salary_is_predicted") or "0") != "1"
                    lo, hi = (number(j.get("salary_min")), number(j.get("salary_max"))) if real else (None, None)
                    jobs.append(Job(
                        id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                        company=(j.get("company") or {}).get("display_name") or "",
                        title=j["title"].strip(), url=j["redirect_url"],
                        location_raw=(j.get("location") or {}).get("display_name") or "", country=cc,
                        department=(j.get("category") or {}).get("label") or "",
                        employment_type=j.get("contract_time") or j.get("contract_type") or "",
                        posted_at=iso_date(j.get("created")),
                        salary_min=lo, salary_max=hi, salary_source="posting" if (lo or hi) else "",
                        salary_currency=CURRENCY.get(cc, "EUR") if (lo or hi) else "",
                        salary_period="year" if (lo or hi) else "",
                        description=html_to_text(j.get("description") or "")[:DESCRIPTION_LIMIT],
                    ))
                except (KeyError, TypeError, AttributeError) as exc:
                    raise BoardError(f"adzuna: malformed job: {exc!r}") from exc
            if len(items) < PAGE_SIZE:
                break
    return jobs
