"""Teamtailor public RSS feed (https://{board}.teamtailor.com/jobs.rss)."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx

from jobcopilot.collect.common import BoardError, country_iso, html_to_text, http_get, iso_date
from jobcopilot.models import Ats, Job, job_id

URL = "https://{board}.teamtailor.com/jobs.rss"
NS = "{https://teamtailor.com/locations}"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    resp = http_get(URL.format(board=board), client=client)
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        raise BoardError(f"teamtailor: invalid XML: {exc}") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise BoardError("teamtailor: unexpected feed shape")
    company = (channel.findtext("title") or "").strip() or board
    jobs = []
    for it in channel.findall("item"):
        try:
            ext = it.findtext("guid", "").strip()
            title = it.findtext("title", "").strip()
            url = it.findtext("link", "").strip()
            if not (ext and title and url):
                raise KeyError("guid, title or link")
            locs = it.findall(f"{NS}locations/{NS}location")
            places = [", ".join(x for x in (l.findtext(f"{NS}city", ""), l.findtext(f"{NS}country", "")) if x) for l in locs]
            countries = {country_iso(l.findtext(f"{NS}country", "")) for l in locs}
            country = countries.pop() if len(countries) == 1 else ""
            jobs.append(Job(
                id=job_id(Ats.TEAMTAILOR.value, board, ext), ats=Ats.TEAMTAILOR.value, board=board,
                external_id=ext, company=company, title=title, url=url,
                location_raw="; ".join(p for p in places if p), country=country,
                remote={"remote": "remote", "hybrid": "hybrid", "none": "onsite"}.get(it.findtext("remoteStatus", "").strip().lower(), ""),
                department=(it.findtext(f"{NS}department") or "").strip(),
                posted_at=iso_date(it.findtext("pubDate", "")),
                description=html_to_text(it.findtext("description", "")),
            ))
        except KeyError as exc:
            raise BoardError(f"teamtailor: malformed item: {exc!r}") from exc
    return jobs
