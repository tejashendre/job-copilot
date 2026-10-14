"""S0.5 pre-rank, 0 tokens: order every S0-passing job without the embedding model, so only the best
`s1.max_embed_candidates` are embedded (slice 4.4: 185,000 live jobs on 14 Oct 2026 and growing, while
the model embeds ~13.5 texts/s on the runner).

Three signals, each in 0..1: lexical overlap (BM25, the job's title + duties as the document and the
capability profile as the query), ESCO skill overlap with the profile, and freshness. Like S1, the
pre-rank only orders jobs; it never drops one.
"""

from __future__ import annotations

import math
import re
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


def prerank(jobs: list[Job], profile_markdown: str, today: date, skills=None) -> dict[str, float]:
    """Pre-rank score (0..1) by job id for `jobs`. `skills` is an esco.SkillMatcher or None; without it
    the skill signal is 0 for every job, so the order rests on the other two."""
    lines = profile_lines(profile_markdown)
    query = set(tokens(" ".join(lines)))
    profile_skills = {s.uri for s in skills.match("\n".join(lines))} if skills is not None else set()

    docs: list[tuple[int, dict[str, int]]] = []   # (length in tokens, counts of query words)
    df: Counter = Counter()
    for j in jobs:
        words = tokens(duties_text(j))
        tf = {w: n for w, n in Counter(words).items() if w in query}
        docs.append((len(words), tf))
        df.update(tf.keys())
    n = len(docs)
    avg_len = (sum(length for length, _ in docs) / n) if n else 0.0
    idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}   # never negative
    lexical = []
    for length, tf in docs:
        norm = BM25_K1 * (1 - BM25_B + BM25_B * length / avg_len) if avg_len else BM25_K1
        lexical.append(sum(idf[w] * f * (BM25_K1 + 1) / (f + norm) for w, f in tf.items()))
    overlap = [len(profile_skills.intersection(j.skills)) for j in jobs]
    top_lex = max(lexical, default=0.0) or 1.0
    top_skill = max(overlap, default=0) or 1
    return {j.id: LEXICAL_WEIGHT * lex / top_lex + SKILL_WEIGHT * sk / top_skill + FRESHNESS_WEIGHT * freshness(j, today)
            for j, lex, sk in zip(jobs, lexical, overlap)}
