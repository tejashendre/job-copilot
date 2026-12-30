"""Learned ranking, 0 tokens: the owner's labels (apply / maybe / no + reason tags) and decisions
(Apply / Save / Skip) move the S1 score of similar jobs up or down. Nothing is sent anywhere.

Three signals, each read from the feedback and nothing else (no title or keyword list lives here):

  role       a job whose title shares at least `min_title_similarity` of its words with a liked or a
             disliked example moves with it. A "no" counts against the role only when its reason is
             about the role (ROLE_NO_TAGS). A "no" for language, visa, pay, level or missing skills
             says nothing about the role, so similar roles are left alone.
  company    the tags "Company or industry not for me" and "Company I want" move that company's jobs.
  seniority  when most labelled jobs of one title level (senior, executive, ...) carry "Too senior"
             (or junior ones "Too junior"), that level is ranked lower, in proportion to the share.

Ranking only: no job is dropped here. A demoted job falls out of the published `site.max_jobs`, and a
board whose best score falls leaves tier 1 and is read weekly instead of daily (runner.assign_tiers).
The amounts are design weights in config/preferences.yaml (`learning:`), not measured facts.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from jobcopilot.enrich.seniority import seniority_from_title, without_level_words
from jobcopilot.models import Job

# Reason tags (site/labelling.py REASONS) by what they say.
ROLE_NO_TAGS = {"not_my_field", "cold_sales", "engineering"}   # the role itself is unwanted
COMPANY_NO_TAG = "company"
COMPANY_YES_TAG = "great_company"
LEVEL_TAGS = {"too_senior": ("senior", "executive"), "too_junior": ("intern", "junior")}

DEFAULTS = {
    "enabled": True,
    "role_boost": 0.15,            # added to the S1 score of a job with the same title as an "apply"
    "role_penalty": 0.30,          # taken from a job with the same title as a role "no"
    "company_boost": 0.10,
    "company_penalty": 0.30,
    "seniority_penalty": 0.20,     # at most, when every labelled job of that level was "too senior"
    "min_title_similarity": 0.6,   # share of title words in common (Jaccard) before a job moves at all
    "min_level_labels": 3,         # labelled jobs of one level needed before the level is judged
}
POSITIVE = {"apply": 1.0, "applied": 1.0, "maybe": 0.5, "saved": 0.5}
NEGATIVE = {"no", "skipped"}

_WORD = re.compile(r"[^\W\d_]{2,}")
_BRACKETS = re.compile(r"\([^)]*\)")   # (m/w/d), (f/m/x), (Remote)


def title_words(title: str) -> frozenset[str]:
    """The words that name the role: the part before a "|" (the rest is a place), without bracketed
    notes and level words (seniority is its own signal). Two-letter words count only when written in
    capitals (AE, AI, HR), so "of", "in" and "de" do not."""
    text = without_level_words(_BRACKETS.sub(" ", (title or "").split("|")[0]))
    return frozenset(w.lower() for w in _WORD.findall(text) if len(w) > 2 or w.isupper())


def _company_key(name: str) -> str:
    return " ".join((name or "").lower().split())


@dataclass
class Example:
    """One labelled or decided job."""
    job_id: str
    title: str
    company: str
    kind: str                 # apply | maybe | no | applied | saved | skipped
    tags: frozenset[str]


def tags_of(row_tags: str, reason: str, reasons: dict[str, str]) -> frozenset[str]:
    """Tags of a label row. Early rows have the chip texts in `reason` and an empty tags column."""
    tags = {t for t in (row_tags or "").split(",") if t}
    low = (reason or "").lower()
    tags.update(tag for tag, text in reasons.items() if text.lower() in low)
    return frozenset(tags)


def read_examples(labels_path: Path | None, events_path: Path | None, site_jobs: Path | None = None) -> list[Example]:
    """Latest label per job, then the latest decision per job (a decision replaces a label of the same job).
    A decision made before events carried the title is looked up in `site_jobs` (the published file the
    decision was made on); one that cannot be found is left out."""
    from jobcopilot.site import labelling, store

    out: dict[str, Example] = {}
    if labels_path is not None:
        for jid, row in store.read_labels(labels_path).items():
            out[jid] = Example(jid, row.get("title") or "", row.get("company") or "", row["label"],
                               tags_of(row.get("tags") or "", row.get("reason") or "", labelling.REASONS))
    if events_path is not None:
        events = store.read_events(events_path)
        last = {e["job_id"]: e for e in events if e.get("type") in store.DECISIONS and e.get("job_id")}
        missing = {jid for jid, e in last.items() if not (e.get("payload") or {}).get("title")}
        found: dict[str, tuple[str, str]] = {}
        if missing and site_jobs is not None and site_jobs.exists():
            from jobcopilot.collect.runner import iter_jobs
            found = {j.id: (j.title, j.company) for j in iter_jobs(site_jobs) if j.id in missing}
        for jid, e in last.items():
            payload = e.get("payload") or {}
            title, company = payload.get("title") or "", payload.get("company") or ""
            if not title:
                if jid in found:
                    title, company = found[jid]
                elif jid in out:
                    title, company = out[jid].title, out[jid].company
                else:
                    continue
            tags = frozenset(t for t in payload.get("tags") or [] if isinstance(t, str))
            out[jid] = Example(jid, title, company, e["type"], tags)
    return list(out.values())


class Learned:
    """`delta(job)` is what the feedback adds to (or takes from) a job's S1 score."""

    def __init__(self, examples: list[Example], settings: dict | None = None):
        cfg = {**DEFAULTS, **(settings or {})}
        self.enabled = bool(cfg["enabled"]) and bool(examples)
        self.cfg = cfg
        self.examples = len(examples)
        self.liked: list[tuple[frozenset[str], float]] = []      # (title words, weight 0..1)
        self.disliked: list[tuple[frozenset[str], float]] = []
        self.company: dict[str, float] = {}
        levels: Counter = Counter()
        level_hits: Counter = Counter()
        for ex in examples:
            words = title_words(ex.title)
            role_no = bool(ex.tags & ROLE_NO_TAGS)
            if ex.kind in POSITIVE and not role_no and words:
                self.liked.append((words, POSITIVE[ex.kind]))
            elif ex.kind in NEGATIVE and role_no and words:
                self.disliked.append((words, 1.0))
            key = _company_key(ex.company)
            if key and COMPANY_NO_TAG in ex.tags and ex.kind in NEGATIVE:
                self.company[key] = -float(cfg["company_penalty"])
            elif key and COMPANY_YES_TAG in ex.tags:
                self.company.setdefault(key, float(cfg["company_boost"]))
            level = seniority_from_title(ex.title)
            if level:
                levels[level] += 1
                if ex.kind in NEGATIVE and any(t in ex.tags and level in lv for t, lv in LEVEL_TAGS.items()):
                    level_hits[level] += 1
        self.level_penalty = {lv: round(float(cfg["seniority_penalty"]) * level_hits[lv] / n, 4)
                              for lv, n in levels.items()
                              if n >= int(cfg["min_level_labels"]) and level_hits[lv] * 2 >= n}
        self._by_word: dict[str, list[int]] = {}
        self._all = [(w, wt, 1) for w, wt in self.liked] + [(w, wt, -1) for w, wt in self.disliked]
        for i, (words, _, _) in enumerate(self._all):
            for w in words:
                self._by_word.setdefault(w, []).append(i)
        self._role_cache: dict[str, float] = {}
        self.boosted = 0
        self.demoted = 0

    def role_delta(self, title: str) -> float:
        hit = self._role_cache.get(title)
        if hit is not None:
            return hit
        words = title_words(title)
        best = {1: 0.0, -1: 0.0}
        floor = float(self.cfg["min_title_similarity"])
        for i in {i for w in words for i in self._by_word.get(w, ())}:
            other, weight, sign = self._all[i]
            sim = len(words & other) / len(words | other)
            if sim >= floor:
                best[sign] = max(best[sign], sim * weight)
        out = float(self.cfg["role_boost"]) * best[1] - float(self.cfg["role_penalty"]) * best[-1]
        if len(self._role_cache) < 500_000:   # titles repeat heavily across boards and cities
            self._role_cache[title] = out
        return out

    def delta(self, job: Job) -> float:
        if not self.enabled:
            return 0.0
        level = job.seniority or seniority_from_title(job.title)
        out = (self.role_delta(job.title) + self.company.get(_company_key(job.company), 0.0)
               - self.level_penalty.get(level, 0.0))
        if out > 0:
            self.boosted += 1
        elif out < 0:
            self.demoted += 1
        return out

    def summary(self) -> str:
        if not self.examples:
            return "no labels or decisions yet"
        if not self.enabled:
            return f"{self.examples} labels and decisions read, learning switched off in preferences.yaml"
        avoid = sum(1 for v in self.company.values() if v < 0)
        levels = ", ".join(f"{lv} -{p:.2f}" for lv, p in sorted(self.level_penalty.items())) or "none"
        return (f"{self.examples} labels and decisions: {len(self.liked)} liked roles, {len(self.disliked)} "
                f"disliked roles, {avoid} companies avoided, {len(self.company) - avoid} wanted; "
                f"level penalties: {levels}")


def settings_from_config() -> dict:
    from jobcopilot import config
    return dict(config.preferences().get("learning") or {})


def load(labels_path: Path | None, events_path: Path | None, site_jobs: Path | None = None,
         settings: dict | None = None) -> Learned:
    return Learned(read_examples(labels_path, events_path, site_jobs),
                   settings_from_config() if settings is None else settings)
