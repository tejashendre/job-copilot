"""ESCO skill mapping: match English skill labels in a posting to ESCO skills.

The ESCO bulk CSV sits behind a web form, so the table is built once from the public ESCO REST API
(no key, no login) and cached as a CSV. The version is pinned: results change when ESCO does.
"""

from __future__ import annotations

import csv
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from jobcopilot.collect.common import USER_AGENT

ESCO_VERSION = "v1.2.0"
BASE = "https://ec.europa.eu/esco/api/resource"
SCHEME = "http://data.europa.eu/esco/concept-scheme/skills-hierarchy"
DEFAULT_CACHE = Path(".cache/esco") / f"skills_{ESCO_VERSION}.csv"
COLUMNS = ["uri", "label", "alt_labels"]  # alt_labels joined with " | "
MIN_LABEL_LEN = 3  # shorter labels ("C", "R", "Go") are too ambiguous in running text


def download(dest: Path = DEFAULT_CACHE, *, delay: float = 0.2, client: httpx.Client | None = None) -> int:
    """Crawl the pinned ESCO skills hierarchy into `dest` (uri, English label). Returns the row count.

    The search endpoint stops paging at 200 results, so the table is read group by group from the
    hierarchy instead. Group responses carry the preferred English label only, no alternative labels.
    """
    own = client is None
    client = client or httpx.Client(timeout=30.0)
    headers = {"User-Agent": USER_AGENT}
    params = {"language": "en", "selectedVersion": ESCO_VERSION}

    def get(url: str, extra: dict) -> dict:
        for attempt in range(4):
            try:
                resp = client.get(url, headers=headers, params={**params, **extra})
                resp.raise_for_status()
                time.sleep(delay)
                return resp.json()
            except httpx.HTTPError:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)

    skills: dict[str, str] = {}
    try:
        top = get(f"{BASE}/taxonomy", {"uri": SCHEME})["_links"]["hasTopConcept"]
        stack = [t["uri"] for t in top]
        seen: set[str] = set()
        while stack:
            uri = stack.pop()
            if uri in seen:
                continue
            seen.add(uri)
            links = get(f"{BASE}/concept", {"uri": uri})["_links"]
            stack.extend(c["uri"] for c in links.get("narrowerConcept", []))
            for sk in links.get("narrowerSkill", []):
                skills[sk["uri"]] = sk["title"]
    finally:
        if own:
            client.close()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        w.writerows([u, label, ""] for u, label in sorted(skills.items()))
    return len(skills)


@dataclass(frozen=True)
class Skill:
    uri: str
    label: str


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9+#.]+", text.lower()))


class SkillMatcher:
    """Whole-phrase, case-insensitive match of ESCO labels against text. Longest label wins on overlap."""

    def __init__(self, rows: list[dict]):
        self._by_phrase: dict[str, Skill] = {}
        for r in rows:
            skill = Skill(r["uri"], r["label"])
            bare = re.sub(r"\s*\([^)]*\)", "", r["label"])  # "Python (computer programming)" -> "Python"
            for phrase in [r["label"], bare, *[a for a in (r.get("alt_labels") or "").split(" | ") if a]]:
                key = _norm(phrase)
                if len(key) >= MIN_LABEL_LEN:
                    self._by_phrase.setdefault(key, skill)
        self._max_words = max((k.count(" ") + 1 for k in self._by_phrase), default=1)

    @classmethod
    def from_csv(cls, path: Path) -> "SkillMatcher":
        with Path(path).open(newline="", encoding="utf-8") as fh:
            return cls(list(csv.DictReader(fh)))

    def match(self, text: str) -> list[Skill]:
        words = _norm(text).split()
        found: dict[str, Skill] = {}
        i = 0
        while i < len(words):
            for n in range(min(self._max_words, len(words) - i), 0, -1):
                skill = self._by_phrase.get(" ".join(words[i:i + n]))
                if skill:
                    found.setdefault(skill.uri, skill)
                    i += n
                    break
            else:
                i += 1
        return list(found.values())
