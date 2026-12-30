"""Referral and warm-path finder. Rules only: no AI call, no network, nothing sent.

Referred applicants reach interviews far more often than cold ones (ARCHITECTURE section 7: warm paths
first), so before applying the owner should know who could open the door. Two sources, both his own:

  contacts file      his own export of his connections (LinkedIn: Settings, Data privacy, Get a copy of your
                     data, Connections), pasted on the Network page. It stays on the server next to
                     events.jsonl: never in git, never sent to an AI provider, never copied to GitHub.
  config/network.yaml  the schools and employers he shares with other people (shared backgrounds).

What it produces for one employer:
  - direct paths: contacts whose company in the export is this employer;
  - search links: people searches the owner opens himself (this employer + a shared background, this
    employer + recruiters). The system never reads the results and never stores another person's data
    beyond what the owner's own export holds;
  - a short draft of a referral ask, built from his own evidence statement, with a marked line he writes.

Rules that hold whatever the input:
  - no person is invented: a name appears only when it is in the owner's own contacts file;
  - a company in an export is what the contact wrote when the export was made, so a direct path says so;
  - nothing is sent; the decision log records that a path was used and of which kind, never a name.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

OWN = "[Write this yourself: how you know this person, or what you share with them. The system does not invent it.]"
PEOPLE_SEARCH = "https://www.linkedin.com/search/results/people/?"
# Legal forms and filler at the end of a company name: "Northwind SE" and "Northwind" are one employer.
SUFFIXES = {"gmbh", "ag", "se", "sa", "sas", "sarl", "bv", "nv", "ab", "as", "oy", "aps", "spa", "srl", "sl", "kg",
            "inc", "llc", "ltd", "limited", "plc", "corp", "corporation", "co", "company", "group", "holding",
            "holdings", "the", "ug", "ev", "mbh", "pty", "pte", "oyj", "asa"}
HIRING_WORDS = ("recruit", "talent", "people partner", "hiring", "human resources", "hr ")
KINDS = ("direct", "background", "cold")


@dataclass(frozen=True)
class Contact:
    name: str
    company: str
    position: str = ""
    url: str = ""
    connected_on: str = ""

    @property
    def first_name(self) -> str:
        return self.name.split()[0] if self.name.split() else ""


@dataclass
class Paths:
    company: str
    direct: list[Contact] = field(default_factory=list)      # contacts at this employer, most useful first
    related: list[Contact] = field(default_factory=list)     # company name starts the same: check before relying on it
    searches: list[dict] = field(default_factory=list)       # {"label", "url", "kind"}: opened by the owner
    ask: str = ""                                            # draft to edit; nothing is sent

    @property
    def warm(self) -> bool:
        return bool(self.direct or self.related)


def company_key(name: str) -> str:
    """A company name reduced for matching: lower case, no punctuation, no legal form at the end."""
    words = re.sub(r"[^a-z0-9]+", " ", (name or "").lower().replace("&", " and ")).split()
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def parse_contacts(text: str) -> list[Contact]:
    """Contacts from the text of a connections export. LinkedIn puts a few note lines above the header;
    they are skipped. Any CSV with a company column and a name works. Rows without a company are dropped,
    and e-mail addresses are not kept: they are not needed to find a path."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if "company" in line.lower() and "name" in line.lower()), None)
    if start is None:
        return []
    out, seen = [], set()
    for row in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if isinstance(v, str)}
        name = " ".join(p for p in (r.get("first name", ""), r.get("last name", "")) if p) or r.get("name", "")
        company = r.get("company", "")
        if not name or not company_key(company):
            continue
        c = Contact(name=name[:120], company=company[:160], position=r.get("position", r.get("title", ""))[:160],
                    url=r.get("url", r.get("profile url", ""))[:300], connected_on=r.get("connected on", "")[:40])
        if (c.name.lower(), company_key(c.company)) not in seen:
            seen.add((c.name.lower(), company_key(c.company)))
            out.append(c)
    return out


def to_csv(contacts: list[Contact]) -> str:
    """The stored form of the contacts file: only the five columns the finder uses."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Name", "Company", "Position", "URL", "Connected On"])
    for c in contacts:
        w.writerow([c.name, c.company, c.position, c.url, c.connected_on])
    return buf.getvalue()


def load_contacts(path: Path) -> list[Contact]:
    return parse_contacts(path.read_text(encoding="utf-8-sig")) if path.exists() else []


def index(contacts: list[Contact]) -> dict[str, list[Contact]]:
    """Contacts by company key, for looking many employers up at once."""
    out: dict[str, list[Contact]] = {}
    for c in contacts:
        out.setdefault(company_key(c.company), []).append(c)
    return out


def _useful_first(found: list[Contact], title: str) -> list[Contact]:
    """Order: people whose position shares a word with the job's title (likely the same team), then people
    who hire, then the rest by name. Stable, so the page does not reshuffle between visits."""
    words = {w for w in re.findall(r"[a-z]{4,}", (title or "").lower())}

    def rank(c: Contact) -> tuple:
        pos = c.position.lower()
        same_team = bool(words & set(re.findall(r"[a-z]{4,}", pos)))
        hires = any(h in pos + " " for h in HIRING_WORDS)
        return (not same_team, not hires, c.name.lower())

    return sorted(found, key=rank)


def find(company: str, by_company: dict[str, list[Contact]], title: str = "") -> tuple[list[Contact], list[Contact]]:
    """(direct, related) contacts for an employer. Direct: the same name once legal forms are removed.
    Related: one name starts with the other, whole words, first word of four letters or more ("Amazon" and
    "Amazon Web Services"). A related match may be another company: the page says to check."""
    key = company_key(company)
    if not key:
        return [], []
    direct = list(by_company.get(key, []))
    related: list[Contact] = []
    if len(key.split()[0]) >= 4:
        for other, people in by_company.items():
            if other != key and (other.startswith(key + " ") or key.startswith(other + " ")) and len(other.split()[0]) >= 4:
                related += people
    return _useful_first(direct, title), _useful_first(related, title)


def searches(company: str, backgrounds: list[dict]) -> list[dict]:
    """People searches for the owner to open: this employer with each shared background, then its recruiters.
    Only links: the system does not open them."""
    company = (company or "").strip()
    if not company:
        return []
    out = []
    for b in backgrounds:
        name = str(b.get("name") or "").strip()
        if name and company_key(name) != company_key(company):
            what = "studied at" if b.get("kind") == "school" else "worked at"
            out.append({"kind": "background", "label": f"People at {company} who {what} {name}",
                        "url": PEOPLE_SEARCH + urlencode({"keywords": f'"{company}" "{name}"'})})
    out.append({"kind": "cold", "label": f"Recruiters and talent partners at {company}",
                "url": PEOPLE_SEARCH + urlencode({"keywords": f'"{company}" recruiter OR "talent acquisition"'})})
    return out


def ask_draft(job: dict, contact: Contact | None, statement: str, owner_name: str) -> str:
    """A short referral ask to edit. It asks for a conversation or a pointer, not for a favour the person
    cannot judge. The one line about the relationship is left to the owner; the evidence line is his own
    statement from config/portfolio.yaml, unchanged."""
    title = (job.get("title") or "").strip()
    company = (job.get("company") or "").strip()
    lines = [f"Hi {contact.first_name}," if contact and contact.first_name else "Hi [first name],", "", OWN, ""]
    role = f"I am looking at the {title} role at {company}" if title and company else "I am looking at a role at your company"
    lines += [role + (f" ({job['url']})." if str(job.get("url") or "").startswith(("http://", "https://")) else "."), ""]
    if statement.strip():
        lines += [statement.strip(), ""]
    lines += ["Would you be open to a short call about the team and what it needs? If someone else is the right "
              "person to talk to, a pointer would help just as much. No problem at all if now is a bad time.", "",
              "Thank you,", owner_name.strip() or "[Your name]"]
    return "\n".join(lines).replace(chr(0x2014), "-")


def build(job: dict, contacts_by_company: dict[str, list[Contact]], backgrounds: list[dict], *,
          statement: str = "", owner_name: str = "") -> Paths:
    company = (job.get("company") or "").strip()
    direct, related = find(company, contacts_by_company, job.get("title") or "")
    first = direct[0] if direct else None
    return Paths(company=company, direct=direct, related=related, searches=searches(company, backgrounds),
                 ask=ask_draft(job, first, statement, owner_name))
