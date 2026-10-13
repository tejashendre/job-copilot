"""Slice 1.15: fill company names for boards still named by their token ("ramp").

Ashby and Lever job payloads carry no organisation name, so the registry kept the board token.
The board's own public page does: Ashby titles it "<Name> Jobs", Lever titles it "<Name>". Nothing
else is read and nothing is guessed: a page without a usable title leaves the row unchanged."""

from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from jobcopilot.collect.common import BoardError, http_get
from jobcopilot.models import Company
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.registry.verify import HOST_LIMIT, make_client

log = logging.getLogger("jobcopilot.registry")

PAGES = {
    "ashby": "https://jobs.ashbyhq.com/{board}",
    "lever": "https://jobs.lever.co/{board}",
}
MAX_NAME = 80
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def name_from_page(ats: str, page: str) -> str:
    """The company name in a board page's <title>, or "" when the page names none."""
    m = _TITLE.search(page)
    if not m:
        return ""
    title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    if ats == "ashby":
        # A board the host does not know is titled just "Jobs": that is no name.
        if not title.lower().endswith(" jobs"):
            return ""
        title = title[: -len(" jobs")].strip()
    elif ats == "lever":
        if re.match(r"not found", title, re.I):
            return ""
    else:
        return ""
    title = title.replace(chr(0x2014), "-")
    if not title or len(title) > MAX_NAME or "<" in title:
        return ""
    return title


def needs_name(c: Company) -> bool:
    return c.ats in PAGES and (not c.name or c.name == c.board)


def token_named(companies: list[Company]) -> dict[str, int]:
    """Rows per ATS whose name is still the board token (or empty)."""
    out: dict[str, int] = {}
    for c in companies:
        if needs_name(c):
            out[c.ats] = out.get(c.ats, 0) + 1
    return out


def fetch_name(c: Company, client: httpx.Client) -> str | None:
    """The name, "" when the page names none, None when the page could not be read (retry later)."""
    try:
        resp = http_get(PAGES[c.ats].format(board=c.board), client=client)
    except BoardError as exc:
        if "HTTP 404" in str(exc):
            return ""
        return None
    return name_from_page(c.ats, resp.text)


def fill_names(companies: list[Company], client: httpx.Client, *, workers: int = HOST_LIMIT) -> dict[str, int]:
    """Set `name` on token-named Ashby and Lever rows from the board page. Returns counts."""
    todo = [c for c in companies if needs_name(c)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        found = list(pool.map(lambda c: fetch_name(c, client), todo))
    counts = {"tried": len(todo), "filled": 0, "no_name": 0, "unreadable": 0}
    for c, name in zip(todo, found):
        if name is None:
            counts["unreadable"] += 1
        elif not name:
            counts["no_name"] += 1
        else:
            c.name = name
            counts["filled"] += 1
    return counts


def build(path: Path, *, limit: int | None = None) -> list[str]:
    """Fill names in the registry file; returns the report lines (also logged)."""
    companies = read_companies(path)
    before = token_named(companies)
    if limit is not None:
        keep = {id(c) for c in [c for c in companies if needs_name(c)][:limit]}
        work = [c for c in companies if id(c) in keep]
    else:
        work = companies
    with make_client() as client:
        counts = fill_names(work, client)
    write_companies(path, companies)
    after = token_named(companies)
    lines = [f"names: rows still named by token before: {sum(before.values())} {dict(sorted(before.items()))}",
             f"names: tried {counts['tried']}, filled {counts['filled']}, page names none {counts['no_name']}, "
             f"unreadable {counts['unreadable']}",
             f"names: rows still named by token after: {sum(after.values())} {dict(sorted(after.items()))}"]
    for line in lines:
        log.info(line)
    return lines
