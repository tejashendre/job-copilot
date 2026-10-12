"""Shared helpers for the ATS adapters: HTTP, HTML to text, country and date mapping."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

import httpx

from jobcopilot.models import DESCRIPTION_LIMIT

USER_AGENT = "jobcopilot/4.0 (personal job search; reads public job boards only; +https://github.com/tejashendre/job-copilot)"
TIMEOUT = 20.0


class BoardError(Exception):
    """A board could not be read. Callers must not treat this as 'no jobs'.

    `retryable` marks transient failures (network errors, HTTP 429 and 5xx) that a retry may fix.
    """

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def http_get(url: str, *, client: httpx.Client | None = None, params: dict | None = None) -> httpx.Response:
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        resp = client.get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    except httpx.HTTPError as exc:
        raise BoardError(f"request failed: {type(exc).__name__}: {exc}", retryable=True) from exc
    finally:
        if own:
            client.close()
    if resp.status_code != 200:
        raise BoardError(f"HTTP {resp.status_code} from {url}",
                         retryable=resp.status_code == 429 or resp.status_code >= 500)
    return resp


def get_json(url: str, *, client: httpx.Client | None = None, params: dict | None = None):
    resp = http_get(url, client=client, params=params)
    try:
        return resp.json()
    except ValueError as exc:
        raise BoardError(f"invalid JSON from {url}") from exc


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr", "section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK and tag != "li":
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str, *, unescape_first: bool = False, limit: int = DESCRIPTION_LIMIT) -> str:
    """HTML to plain text, trimmed to `limit` characters. Greenhouse ships entity-escaped HTML."""
    if not raw:
        return ""
    if unescape_first:
        raw = html.unescape(raw)
    parser = _Text()
    parser.feed(raw)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


# Names the ATS APIs return for the countries in scope (ARCHITECTURE section 4). A name not
# listed here maps to "": unknown stays empty.
_COUNTRIES = {
    "austria": "AT", "belgium": "BE", "bulgaria": "BG", "croatia": "HR", "cyprus": "CY",
    "czechia": "CZ", "czech republic": "CZ", "denmark": "DK", "estonia": "EE", "finland": "FI",
    "france": "FR", "germany": "DE", "greece": "GR", "hungary": "HU", "iceland": "IS",
    "ireland": "IE", "italy": "IT", "latvia": "LV", "lithuania": "LT", "luxembourg": "LU",
    "malta": "MT", "netherlands": "NL", "the netherlands": "NL", "norway": "NO", "poland": "PL",
    "portugal": "PT", "romania": "RO", "slovakia": "SK", "slovenia": "SI", "spain": "ES",
    "sweden": "SE", "switzerland": "CH", "united kingdom": "GB", "uk": "GB", "great britain": "GB",
    "england": "GB", "scotland": "GB", "wales": "GB", "united states": "US", "usa": "US",
    "united states of america": "US", "canada": "CA", "australia": "AU", "new zealand": "NZ",
    "singapore": "SG", "india": "IN",
}


def country_iso(value: str) -> str:
    """ISO 3166-1 alpha-2 from a country name or code; "" when not clear."""
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) == 2 and v.isalpha():
        return v.upper()
    return _COUNTRIES.get(v.lower(), "")


def country_from_location(location: str) -> str:
    """Only when the last comma-separated part is a known country name ("Berlin, Germany")."""
    parts = [p.strip() for p in (location or "").split(",") if p.strip()]
    if len(parts) > 1 or (parts and len(parts[0]) > 2):
        return _COUNTRIES.get(parts[-1].lower(), "")
    return ""


def iso_date(value) -> str:
    """ISO date (YYYY-MM-DD) from an ISO string, an RFC 2822 string or epoch milliseconds."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()
        s = str(value).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}", s):
            return s[:10]
        return parsedate_to_datetime(s).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return ""


def remote_kind(value: str) -> str:
    """Normalise to remote | hybrid | onsite | ''."""
    v = (value or "").strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    return {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}.get(v, "")
