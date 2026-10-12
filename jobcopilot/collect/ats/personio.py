"""Personio XML feed. The feed has no country or posting URL: country stays empty and the
URL follows the public pattern https://{board}.jobs.personio.de/job/{id}."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, http_get, iso_date
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://{board}.jobs.personio.de/xml"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    resp = http_get(URL.format(board=board), client=client)
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        raise BoardError(f"personio: invalid XML: {exc}") from exc
    if root.tag != "workzag-jobs":
        raise BoardError("personio: unexpected root element")
    jobs = []
    for p in root.findall("position"):
        try:
            ext = p.findtext("id", "").strip()
            title = p.findtext("name", "").strip()
            if not ext or not title:
                raise KeyError("id or name")
            sections = []
            for d in p.findall("./jobDescriptions/jobDescription"):
                body = html_to_text(d.findtext("value", ""))
                head = d.findtext("name", "").strip()
                sections.append(f"{head}\n{body}".strip())
            offices = [p.findtext("office", "").strip()] + [o.text.strip() for o in p.findall("./additionalOffices/office") if o.text]
            jobs.append(Job(
                id=job_id(Ats.PERSONIO.value, board, ext), ats=Ats.PERSONIO.value, board=board,
                external_id=ext, company=p.findtext("subcompany", "").strip() or board, title=title,
                url=f"https://{board}.jobs.personio.de/job/{ext}", location_raw="; ".join(o for o in offices if o),
                department=p.findtext("department", "").strip(),
                employment_type=" ".join(x for x in (p.findtext("employmentType", ""), p.findtext("schedule", "")) if x),
                posted_at=iso_date(p.findtext("createdAt", "")),
                description="\n\n".join(sections)[:DESCRIPTION_LIMIT],
            ))
        except KeyError as exc:
            raise BoardError(f"personio: malformed position: {exc!r}") from exc
    return jobs
