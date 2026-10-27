"""S0.5 pre-rank, 0 tokens: order every S0-passing job without the embedding model, so only the best
`s1.max_embed_candidates` are embedded (slice 4.4: 185,000 live jobs on 14 Oct 2026 and growing, while
the model embeds ~13.5 texts/s on the runner).

Three signals, each in 0..1: lexical overlap (BM25, the job's title + duties as the document and the
capability profile as the query), ESCO skill overlap with the profile, and freshness. Like S1, the
pre-rank only orders jobs; it never drops one.

Slice 4.5: the jobs stream past PreRank.add one at a time (the working file is never held in memory);
each keeps only its length, its counts of profile words and its skill overlap, in flat arrays.
"""

from __future__ import annotations

import math
import re
from array import array
from collections import Counter
from datetime import date

from jobcopilot.match.s1 import duties_text, freshness, profile_lines
from jobcopilot.models import Job

# Design weights, not measured facts: tune against config/eval_labels.csv once it is filled (slice 3.2).
LEXICAL_WEIGHT = 0.6
SKILL_WEIGHT = 0.25
FRESHNESS_WEIGHT = 0.15
BM25_K1 = 1.2   # the common BM25 defaults (Robertson and Zaragoza, 2009)
BM25_B = 0.75
DEFAULT_MAX_EMBED_CANDIDATES = 15000

_TOKEN = re.compile(r"[^\W\d_]{3,}")   # words of 3+ letters, any script


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def max_embed_candidates_from_config() -> int:
    from jobcopilot import config
    return int((config.preferences().get("s1") or {}).get("max_embed_candidates", DEFAULT_MAX_EMBED_CANDIDATES))


class PreRank:
    """Add every S0-passing job once, then read the scores."""

    def __init__(self, profile_markdown: str, today: date, skills=None):
        """`skills` is an esco.SkillMatcher or None; without it the skill signal is 0 for every job, so the
        order rests on the other two."""
        lines = profile_lines(profile_markdown)
        self.words = {w: i for i, w in enumerate(dict.fromkeys(tokens(" ".join(lines))))}
        self.profile_skills = {s.uri for s in skills.match("\n".join(lines))} if skills is not None else set()
        self.today = today
        self.ids: list[str] = []
        self.lengths = array("l")           # tokens per document
        self.starts = array("l", [0])       # document i's profile words are terms[starts[i]:starts[i + 1]]
        self.terms = array("l")             # profile word number, in order of first occurrence
        self.counts = array("l")
        self.overlap = array("l")           # ESCO skills shared with the profile
        self.fresh = array("d")
        self.df: Counter = Counter()

    def __len__(self) -> int:
        return len(self.ids)

    def add(self, job: Job) -> None:
        words = tokens(duties_text(job))
        tf = {w: n for w, n in Counter(words).items() if w in self.words}
        self.ids.append(job.id)
        self.lengths.append(len(words))
        self.terms.extend(self.words[w] for w in tf)
        self.counts.extend(tf.values())
        self.starts.append(len(self.terms))
        self.df.update(self.words[w] for w in tf)
        self.overlap.append(len(self.profile_skills.intersection(job.skills)))
        self.fresh.append(freshness(job, self.today))

    def scores(self) -> dict[str, float]:
        """Pre-rank score (0..1) by job id for every job added."""
        n = len(self.ids)
        avg_len = (sum(self.lengths) / n) if n else 0.0
        idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in self.df.items()}   # never negative
        lexical = []
        for i, length in enumerate(self.lengths):
            norm = BM25_K1 * (1 - BM25_B + BM25_B * length / avg_len) if avg_len else BM25_K1
            lo, hi = self.starts[i], self.starts[i + 1]
            lexical.append(sum(idf[w] * f * (BM25_K1 + 1) / (f + norm)
                               for w, f in zip(self.terms[lo:hi], self.counts[lo:hi])))
        top_lex = max(lexical, default=0.0) or 1.0
        top_skill = max(self.overlap, default=0) or 1
        return {i: LEXICAL_WEIGHT * lex / top_lex + SKILL_WEIGHT * sk / top_skill + FRESHNESS_WEIGHT * fr
                for i, lex, sk, fr in zip(self.ids, lexical, self.overlap, self.fresh)}


def prerank(jobs: list[Job], profile_markdown: str, today: date, skills=None) -> dict[str, float]:
    """Pre-rank score (0..1) by job id for `jobs` (see PreRank)."""
    ranker = PreRank(profile_markdown, today, skills)
    for j in jobs:
        ranker.add(j)
    return ranker.scores()
