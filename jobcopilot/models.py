"""The data contracts every module exchanges. Change a field here, change ARCHITECTURE.md section 5 too.

Plain dataclasses, no ORM: the stores are flat files (CSV, JSONL) committed to git.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field, fields
from enum import Enum


class Ats(str, Enum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKABLE = "workable"
    SMARTRECRUITERS = "smartrecruiters"
    RECRUITEE = "recruitee"
    PERSONIO = "personio"
    TEAMTAILOR = "teamtailor"
    PINPOINT = "pinpoint"
    BAMBOOHR = "bamboohr"
    BREEZY = "breezy"
    RIPPLING = "rippling"
    WORKDAY = "workday"
    FEED = "feed"  # layer B: national and remote feeds, no employer board


class Visa(str, Enum):
    OPEN = "OPEN"      # legal route exists and salary/licence fit
    CHECK = "CHECK"    # route exists, but salary unknown or a knockout question is present
    CLOSED = "CLOSED"  # no legal route


class Status(str, Enum):
    LIVE = "live"
    CLOSED = "closed"  # absent from a successful fetch, or a feed job unseen for 7 days


def job_id(ats: str, board: str, external_id: str) -> str:
    """Stable across runs, so decisions and AI results attach to the same job forever."""
    raw = f"{ats}:{board.lower()}:{external_id}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class Company:
    slug: str                      # unique key, e.g. "greenhouse:datadog"
    name: str
    ats: str                       # Ats value
    board: str                     # token the ATS API needs, e.g. "datadog"
    domain: str = ""
    country_hq: str = ""           # ISO 3166-1 alpha-2
    tier: int = 2                  # 1 = read every run, 2 = weekly rotation
    found_via: str = ""            # commoncrawl | yc | uk_register | nl_register | manual | ...
    sponsor_uk: bool = False
    sponsor_nl: bool = False
    last_ok: str = ""              # ISO timestamp of the last successful fetch
    last_job_count: int = 0
    last_pass_count: int = 0       # jobs that passed S0 in the last fetch
    days_without_pass: int = 0
    consecutive_failures: int = 0


_GENDER_MARK = re.compile(r"\(?\b(?:[mwfdxih]\s*[/|]\s*){1,3}[mwfdxih]\b\)?|\(?\ball genders\b\)?", re.I)
_LEGAL_FORM = re.compile(r"[\s,]+(?:gmbh|ag|se|inc|llc|ltd|limited|plc|bv|b\.v\.|sas|s\.a\.s\.|uab|oy|ab|corp|corporation|"
                         r"pvt|private)\.?$", re.I)


def role_key(company: str, title: str) -> tuple[str, str]:
    """One key for the same role at the same employer, wherever it was read: a job board's "examplerobotics" and a
    feed's "Example Robotics SE", with or without "(f/m/d)". Place is left out on purpose."""
    name, before = (company or "").strip(), None
    while name != before:
        before, name = name, _LEGAL_FORM.sub("", name).strip()
    return (re.sub(r"\W|_", "", name.lower()),
            " ".join(re.findall(r"\w+", _GENDER_MARK.sub(" ", (title or "").lower()))))


@dataclass
class Job:
    id: str
    ats: str
    board: str
    external_id: str
    company: str
    title: str
    url: str
    location_raw: str = ""
    country: str = ""              # ISO 3166-1 alpha-2, "" when unknown
    remote: str = ""               # "remote" | "hybrid" | "onsite" | ""
    department: str = ""
    employment_type: str = ""
    posted_at: str = ""            # ISO date when the source gives one
    first_seen: str = ""
    last_seen: str = ""
    status: str = Status.LIVE.value
    description: str = ""          # plain text, DESCRIPTION_LIMIT when fetched, STORED_DESCRIPTION_LIMIT in data/
    # M3 enrichment
    language: str = ""             # ISO 639-1 of the posting text
    seniority: str = ""            # intern | junior | mid | senior | executive | ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str = ""
    salary_period: str = ""        # year | month | day | hour
    salary_eur_year: float | None = None
    salary_source: str = ""         # "posting" = the source's own salary fields; "text" = parsed from the description
    # figure with "up to", commission, OTE, bonus or variable wording: never used for a visa verdict
    salary_variable_eur_year: float | None = None
    salary_variable_raw: str = ""
    years_asked: int | None = None
    coding_asked: int = 0          # how many kinds of hands-on coding demand the full posting names, 0 to 5
    languages_required: list[str] = field(default_factory=list)  # e.g. ["fr:fluent"]
    skills: list[str] = field(default_factory=list)              # ESCO skill URIs or labels
    repost_count: int = 0
    # M4 visa
    visa: str = ""                 # Visa value
    visa_reason: str = ""
    knockout_question: str = ""
    # M5 matching
    s0_pass: bool = False
    s0_reason: str = ""            # why it was dropped, when it was
    s1_score: float = 0.0
    # M14 shortlist: share of the desired work (config/target_profile.yaml) found in the title and
    # description, 0 to 1; 0 for a title the shortlist skips. Set for every live S0-pass job in every market.
    fit_score: float = 0.0

    def __post_init__(self) -> None:
        # Text fields are never None. Sources send explicit nulls ({"location": null}), and
        # dict.get(key, "") returns None for them; one such job crashed a whole collect run
        # (the enrichment cache key joins title, description and location as text).
        for f in fields(self):
            if f.type in ("str", str) and getattr(self, f.name) is None:
                setattr(self, f.name, "")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


DESCRIPTION_LIMIT = 6000  # characters kept from a fetch; enrichment reads this much, then it is cut for storage
# Characters kept in data/jobs_live.jsonl (slice 4.5: 570,000 jobs at 6,000 ran the runner out of memory).
# The site shows 1,500 and S1 and the pre-rank read about 500; enrichment and visa signals of a stored job
# come from the enrichment cache, keyed by these first characters, so they were computed on the full fetch.
STORED_DESCRIPTION_LIMIT = 2000


@dataclass
class Event:
    ts: str
    type: str          # seen | judged | shown | skipped | saved | applied | form_question | contacted
                       # | replied | interview | rejected | offer | gap_found
    job_id: str = ""
    payload: dict = field(default_factory=dict)


@dataclass
class RunHealth:
    run_id: str
    started: str
    finished: str = ""
    boards_ok: int = 0
    boards_failed: list[str] = field(default_factory=list)  # "slug: reason"
    jobs_seen: int = 0
    jobs_live: int = 0
    jobs_closed: int = 0
    per_ats: dict = field(default_factory=dict)              # ats -> {"ok": n, "failed": n, "jobs": n}
    skipped: list[str] = field(default_factory=list)        # keyed feeds not read: "reed: missing REED_API_KEY"
    breakers: dict = field(default_factory=dict)             # host -> why its circuit opened (count and last error)
