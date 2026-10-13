"""Sponsor registers: the UK licensed-sponsor CSV and the Dutch IND recognised-sponsor table.

Two jobs: set `sponsor_uk` / `sponsor_nl` on registry companies by name match, and turn sponsors that
match no company into discovery candidates (resolve to an ATS board, verify, add)."""

from __future__ import annotations

import csv
import io
import logging
import re
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path

import httpx

from jobcopilot.collect.common import USER_AGENT
from jobcopilot.models import Company
from jobcopilot.registry import yc as yc_mod
from jobcopilot.registry.store import read_companies, write_companies

log = logging.getLogger("jobcopilot.registry")

UK_PAGE = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"
NL_URL = "https://ind.nl/en/public-register-recognised-sponsors/public-register-work"
UK_CSV_RE = re.compile(r'https://assets\.publishing\.service\.gov\.uk/[^"\s]+\.csv')

# Legal-form and filler words that carry no identity. Dropped from the end of a name only.
_SUFFIXES = {
    "ltd", "limited", "plc", "llp", "llc", "lp", "inc", "incorporated", "corp", "corporation", "co",
    "company", "uk", "gb", "bv", "nv", "vof", "cv", "gmbh", "ag", "sa", "sas", "sarl", "ab", "oy",
    "as", "aps", "holding", "holdings", "group", "international", "europe", "netherlands", "nederland",
    "the", "and",
}
_TRADING_AS = re.compile(r"\bt/a\b|\btrading as\b", re.IGNORECASE)
FUZZY_MIN = 0.92       # SequenceMatcher ratio on normalised names
FUZZY_MIN_LEN = 6      # shorter normalised names must match exactly: too easy to collide


def normalise(name: str) -> str:
    """Lower-case, accent-free, punctuation-free name with trailing legal forms removed."""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"\b([a-z])\.(?=[a-z]\.)", r"\1", text)      # b.v. -> bv, n.v. -> nv
    text = re.sub(r"\b([a-z])\.([a-z])\.?", r"\1\2", text)
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    while words and words[-1] in _SUFFIXES:
        words.pop()
    while words and words[0] == "the":
        words.pop(0)
    return " ".join(words)


# ---------------------------------------------------------------- parsing

def parse_uk_csv(text: str) -> list[str]:
    """Organisation names with a Worker licence (Skilled Worker and the other worker routes)."""
    names, seen = [], set()
    for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        name = (row.get("Organisation Name") or "").strip()
        if not name or not (row.get("Type & Rating") or "").strip().startswith("Worker"):
            continue
        if name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names


class _NlTable(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []
        self._in_th = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "th" and dict(attrs).get("scope") == "row":
            self._in_th, self._buf = True, []

    def handle_data(self, data):
        if self._in_th:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "th" and self._in_th:
            self._in_th = False
            name = "".join(self._buf).strip().replace('""', '"').strip()
            if name:
                self.names.append(name)


def parse_nl_html(html: str) -> list[str]:
    parser = _NlTable()
    parser.feed(html)
    return list(dict.fromkeys(parser.names))


def fetch_uk(client: httpx.Client) -> list[str]:
    page = client.get(UK_PAGE, headers={"User-Agent": USER_AGENT}, timeout=60)
    page.raise_for_status()
    link = UK_CSV_RE.search(page.text)
    if not link:
        raise ValueError("uk register: no CSV link on the GOV.UK page")
    resp = client.get(link.group(0), headers={"User-Agent": USER_AGENT}, timeout=120)
    resp.raise_for_status()
    names = parse_uk_csv(resp.text)
    if not names:
        raise ValueError("uk register: CSV parsed to zero sponsors")
    return names


def fetch_nl(client: httpx.Client) -> list[str]:
    resp = client.get(NL_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    names = parse_nl_html(resp.text)
    if not names:
        raise ValueError("nl register: table parsed to zero sponsors")
    return names


# ---------------------------------------------------------------- matching

class NameIndex:
    """Register names indexed for exact and fuzzy lookup. Blocked on the first word so a fuzzy
    comparison never runs against the whole register."""

    def __init__(self, names: list[str]) -> None:
        self.exact: dict[str, str] = {}
        self.by_first: dict[str, list[str]] = defaultdict(list)
        for original in names:
            # "Roofoods Ltd t/a Deliveroo" is findable under both names
            for part in _TRADING_AS.split(original):
                norm = normalise(part)
                if not norm or norm in self.exact:
                    continue
                self.exact[norm] = original
                self.by_first[norm.split()[0]].append(norm)

    def match(self, name: str) -> str | None:
        """The register's spelling of `name`, or None. Fuzzy only for names of 6+ characters."""
        norm = normalise(name)
        if not norm:
            return None
        if norm in self.exact:
            return self.exact[norm]
        if len(norm) < FUZZY_MIN_LEN:
            return None
        best, best_ratio = None, FUZZY_MIN
        for cand in self.by_first.get(norm.split()[0], ()):
            ratio = SequenceMatcher(None, norm, cand).ratio()
            if ratio >= best_ratio:
                best, best_ratio = cand, ratio
        return self.exact[best] if best else None

    def matched_norms(self, names: list[str]) -> set[str]:
        out = set()
        for n in names:
            hit = self.match(n)
            if hit:
                out.add(hit)
        return out


def apply_flags(companies: list[Company], uk: NameIndex | None, nl: NameIndex | None) -> dict[str, int]:
    """Set sponsor flags from the registers that were loaded (a register that failed to load leaves
    its flag untouched). Returns match counts."""
    n_uk = n_nl = 0
    for c in companies:
        if uk is not None:
            c.sponsor_uk = uk.match(c.name) is not None
            n_uk += c.sponsor_uk
        if nl is not None:
            c.sponsor_nl = nl.match(c.name) is not None
            n_nl += c.sponsor_nl
    return {"uk": n_uk, "nl": n_nl}


def unmatched(register: list[str], companies: list[Company]) -> list[str]:
    """Register names that match no registry company, in a stable order."""
    index = NameIndex([c.name for c in companies])
    return sorted(n for n in register if index.match(n) is None)


# ---------------------------------------------------------------- discovery

def discover(names: list[str], found_via: str, country: str, client: httpx.Client,
             known: set[str], limit: int) -> list[Company]:
    """Probe the 8 ATS APIs for each unmatched sponsor name (first `limit` only: every name costs up
    to 8 requests per candidate token). A guessed token may match an unrelated company, as with yc.
    Names are probed in parallel; a stalled batch is abandoned, as in yc discovery."""
    flag = "sponsor_uk" if found_via == "uk_register" else "sponsor_nl"
    found: dict[str, Company] = {}
    todo = names[:limit]
    for i in range(0, len(todo), yc_mod.BATCH):
        chunk = todo[i:i + yc_mod.BATCH]
        pool = ThreadPoolExecutor(max_workers=yc_mod.WORKERS)
        futures = {pool.submit(yc_mod.resolve, {"name": _label(n), "slug": "", "website": ""}, client): n
                   for n in chunk}
        try:
            for fut in as_completed(futures, timeout=yc_mod.BATCH_DEADLINE):
                c = fut.result()
                if c and c.slug not in known and c.slug not in found:
                    c.name, c.found_via, c.country_hq = futures[fut], found_via, country
                    setattr(c, flag, True)
                    found[c.slug] = c
        except TimeoutError:
            log.warning("%s batch %d stalled past %ds: abandoned", found_via, i // yc_mod.BATCH,
                        yc_mod.BATCH_DEADLINE)
        pool.shutdown(wait=False, cancel_futures=True)
        log.info("%s: %d/%d probed, %d boards found", found_via, min(i + yc_mod.BATCH, len(todo)),
                 len(todo), len(found))
    return list(found.values())


def _label(name: str) -> str:
    return " ".join(w.capitalize() for w in normalise(name).split())


def build(path: Path, *, discover_limit: int = 300, uk_text: str | None = None,
          nl_html: str | None = None, client: httpx.Client | None = None) -> dict[str, int]:
    """Load both registers (from `uk_text` / `nl_html` when given, else live), flag the registry, add
    discovered boards, rewrite `path`. Returns the counts that were logged."""
    from jobcopilot.registry.verify import make_client

    own = client is None
    client = client or make_client()
    try:
        uk_names = parse_uk_csv(uk_text) if uk_text is not None else _safe(fetch_uk, client, "uk")
        nl_names = parse_nl_html(nl_html) if nl_html is not None else _safe(fetch_nl, client, "nl")
        companies = read_companies(path)
        uk_idx = NameIndex(uk_names) if uk_names else None
        nl_idx = NameIndex(nl_names) if nl_names else None
        counts = apply_flags(companies, uk_idx, nl_idx)
        known = {c.slug for c in companies}
        added = {"uk": 0, "nl": 0}
        for key, names, via, country in (("uk", uk_names, "uk_register", "GB"),
                                         ("nl", nl_names, "nl_register", "NL")):
            if not names or not discover_limit:
                continue
            new = discover(unmatched(names, companies), via, country, client, known, discover_limit)
            added[key] = len(new)
            known |= {c.slug for c in new}
            companies.extend(new)
        write_companies(path, companies)
    finally:
        if own:
            client.close()
    result = {"uk_register_names": len(uk_names or []), "nl_register_names": len(nl_names or []),
              "registry_size": len(companies), "matched_uk": counts["uk"], "matched_nl": counts["nl"],
              "discovered_uk": added["uk"], "discovered_nl": added["nl"]}
    log.info("sponsors: %s", result)
    for k, v in result.items():
        print(f"  {k}: {v}")
    return result


def _safe(fn, client: httpx.Client, label: str) -> list[str]:
    """A register that cannot be fetched is skipped and logged, never fatal."""
    try:
        return fn(client)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("%s register not loaded: %s", label, exc)
        print(f"  {label} register not loaded: {exc}")
        return []
