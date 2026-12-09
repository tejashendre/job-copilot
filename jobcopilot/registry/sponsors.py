"""Sponsor registers: the UK licensed-sponsor CSV and the Dutch IND recognised-sponsor table.

Two jobs: set `sponsor_uk` / `sponsor_nl` on registry companies by name match, and turn sponsors that
match no company into discovery candidates (resolve to an ATS board, verify, add)."""

from __future__ import annotations

import csv
import io
import json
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


# ---------------------------------------------------------------- snapshot (per-job evidence)
# The two registers as published, saved next to the data (data/sponsor_registers.json) so a job's employer can be
# looked up with the register's own entry as evidence: UK name, town and route; NL name and KVK number.

SNAPSHOT_NAME = "sponsor_registers.json"
_UK_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})\.csv$")


def uk_rows(text: str) -> list[dict]:
    """Worker-licence rows of the UK CSV: one per organisation and town, with every route it holds
    (Skilled Worker first, the owner's route)."""
    out: dict[tuple, dict] = {}
    for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        name = (row.get("Organisation Name") or "").strip()
        if not name or not (row.get("Type & Rating") or "").strip().startswith("Worker"):
            continue
        town = (row.get("Town/City") or "").strip()
        entry = out.setdefault((name.casefold(), town.casefold()), {"name": name, "town": town, "routes": []})
        route = (row.get("Route") or "").strip()
        if route and route not in entry["routes"]:
            entry["routes"].append(route)
    for entry in out.values():
        entry["route"] = "; ".join(sorted(entry.pop("routes"), key=lambda r: (r != "Skilled Worker", r)))
    return list(out.values())


class _NlRows(HTMLParser):
    """Rows of the IND table: organisation (th scope=row) and KVK number (the next td)."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []
        self._cell = ""
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "th" and dict(attrs).get("scope") == "row":
            self._cell, self._buf = "name", []
        elif tag == "td" and self.rows and "kvk" not in self.rows[-1]:
            self._cell, self._buf = "kvk", []

    def handle_data(self, data):
        if self._cell:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._cell:
            text = "".join(self._buf).strip().replace('""', '"').strip()
            if self._cell == "name" and text:
                self.rows.append({"name": text})
            elif self._cell == "kvk" and self.rows:
                self.rows[-1]["kvk"] = text
            self._cell = ""


def nl_rows(html: str) -> list[dict]:
    parser = _NlRows()
    parser.feed(html)
    return parser.rows


def fetch_snapshot(client: httpx.Client, today: str) -> dict:
    """Both registers as rows, with where and when they were read. A register that fails is left out."""
    snap: dict = {}
    try:
        page = client.get(UK_PAGE, headers={"User-Agent": USER_AGENT}, timeout=60)
        page.raise_for_status()
        link = UK_CSV_RE.search(page.text)
        if not link:
            raise ValueError("no CSV link on the GOV.UK page")
        resp = client.get(link.group(0), headers={"User-Agent": USER_AGENT}, timeout=120)
        resp.raise_for_status()
        rows = uk_rows(resp.text)
        if not rows:
            raise ValueError("CSV parsed to zero sponsors")
        dated = _UK_DATE.search(link.group(0))
        snap["GB"] = {"register": "UK register of licensed sponsors (workers)", "source": link.group(0),
                      "page": UK_PAGE, "published": dated.group(1) if dated else "", "read": today, "rows": rows}
    except (httpx.HTTPError, ValueError) as exc:
        print(f"  uk register not loaded: {exc}")
    try:
        resp = client.get(NL_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
        resp.raise_for_status()
        rows = nl_rows(resp.text)
        if not rows:
            raise ValueError("table parsed to zero sponsors")
        snap["NL"] = {"register": "IND public register of recognised sponsors (work)", "source": NL_URL,
                      "page": NL_URL, "published": "", "read": today, "rows": rows}
    except (httpx.HTTPError, ValueError) as exc:
        print(f"  nl register not loaded: {exc}")
    return snap


def save_snapshot(path: Path, snap: dict) -> None:
    if snap:
        path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")


class Registers:
    """Per-job licence lookup over a saved snapshot. `licence(company, country)` gives the register's own entry
    as evidence, or None. Strength: "exact" (the names agree once legal forms are removed), "short name" (an
    exact match on a name of one short word: often right, sometimes another company of the same name) or
    "approximate" (a fuzzy match). A miss is not proof the employer is unlicensed: names are fuzzy."""

    def __init__(self, snap: dict) -> None:
        self.meta = {cc: {k: v for k, v in reg.items() if k != "rows"} for cc, reg in snap.items()}
        self.rows = {cc: {} for cc in snap}
        self.index = {}
        for cc, reg in snap.items():
            for row in reg.get("rows") or []:
                self.rows[cc].setdefault(row["name"], row)
            self.index[cc] = NameIndex(list(self.rows[cc]))

    @classmethod
    def load(cls, path: Path | None) -> "Registers | None":
        if not path or not path.exists():
            return None
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def licence(self, company: str, country: str) -> dict | None:
        cc = (country or "").upper()
        idx = self.index.get(cc)
        if idx is None or not (company or "").strip():
            return None
        hit = idx.match(company)
        if not hit:
            return None
        norm = normalise(company)
        parts = {normalise(p) for p in _TRADING_AS.split(hit)}
        if norm not in parts:
            strength = "approximate"
        elif " " not in norm and len(norm) <= 6:
            strength = "short name"
        else:
            strength = "exact"
        row = self.rows[cc][hit]
        meta = self.meta[cc]
        detail = (f"{row.get('town')}, route {row.get('route')}" if cc == "GB"
                  else f"KVK {row.get('kvk')}" if row.get("kvk") else "")
        return {"country": cc, "entry": hit, "detail": detail, "strength": strength, "register": meta["register"],
                "source": meta["page"], "published": meta.get("published", ""), "read": meta.get("read", "")}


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
          nl_html: str | None = None, client: httpx.Client | None = None,
          snapshot: dict | None = None) -> dict[str, int]:
    """Load both registers (from `uk_text` / `nl_html` when given, else live), flag the registry, add
    discovered boards, rewrite `path`. Returns the counts that were logged."""
    from jobcopilot.registry.verify import make_client

    own = client is None
    client = client or make_client()
    try:
        snap_names = {cc: list(dict.fromkeys(r["name"] for r in reg["rows"])) for cc, reg in (snapshot or {}).items()}
        uk_names = (parse_uk_csv(uk_text) if uk_text is not None else snap_names["GB"] if "GB" in snap_names
                    else _safe(fetch_uk, client, "uk"))
        nl_names = (parse_nl_html(nl_html) if nl_html is not None else snap_names["NL"] if "NL" in snap_names
                    else _safe(fetch_nl, client, "nl"))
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
