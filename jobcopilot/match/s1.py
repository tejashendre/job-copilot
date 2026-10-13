"""S1 scoring, 0 tokens: rank S0-passing jobs by local embeddings of title + duties against
config/capability_profile.md, plus freshness. S1 only orders jobs; it never drops one.

Embeddings run on this machine (`fastembed`, optional group `match`); nothing is sent anywhere.
Without fastembed the stage is skipped and every score stays 0.0, said in the run report.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path

from jobcopilot.models import Job

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # ~0.22 GB, ~50 languages, 384 dims
CACHE_DIR = Path(".cache/fastembed")
# Design weights, not measured facts: tune against config/eval_labels.csv once it is filled (slice 3.2).
SIMILARITY_WEIGHT = 0.85
FRESHNESS_WEIGHT = 0.15
FRESH_DAYS = 30        # freshness falls from 1 (today) to 0 (this many days old)
TOP_K = 3              # similarity = mean of the job's best TOP_K matches among profile lines
DUTIES_CHARS = 500     # the model reads ~128 tokens; the rest of the text would be cut anyway

EmbedFn = Callable[[list[str]], Sequence[Sequence[float]]]

# Section headings that start the duties part of a posting (language data, EN/FR/DE/ES).
_DUTIES = re.compile(
    r"(responsibilities|what you(?:'|’)ll do|what you will do|your role|the role|your mission|duties|your tasks|"
    r"key tasks|vos missions|vos responsabilit[ée]s|ihre aufgaben|deine aufgaben|aufgaben|tus funciones|"
    r"responsabilidades|funciones)", re.I)


def load_embedder(model: str = MODEL, cache_dir: Path = CACHE_DIR) -> EmbedFn | None:
    """The fastembed model as a function, or None when fastembed is not installed."""
    try:
        from fastembed import TextEmbedding
    except ImportError:
        return None
    m = TextEmbedding(model, cache_dir=str(cache_dir))
    return lambda texts: [[float(x) for x in v] for v in m.embed(texts)]


class EmbeddingCache:
    """Vectors by hash of the text that was embedded, so an unchanged job is not embedded again.
    The key also covers the model name; a model change starts an empty cache. Stored as JSON."""

    def __init__(self, path: Path | None = None, model: str = MODEL):
        self.path = path
        self.model = model
        self.vectors: dict[str, list[float]] = {}
        self.dirty = False
        if path is not None and path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            if isinstance(raw, dict) and raw.get("model") == model and isinstance(raw.get("vectors"), dict):
                self.vectors = raw["vectors"]

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]

    def embed(self, texts: list[str], embed: EmbedFn) -> list[Sequence[float]]:
        keys = [self.key(t) for t in texts]
        missing = {k: t for k, t in zip(keys, texts) if k not in self.vectors}
        if missing:
            for k, v in zip(missing, embed(list(missing.values()))):
                self.vectors[k] = [round(float(x), 6) for x in v]
            self.dirty = True
        return [self.vectors[k] for k in keys]

    def prune(self, texts: list[str]) -> None:
        """Keep only vectors for the texts of this run, so the file does not grow without bound."""
        keep = {self.key(t) for t in texts}
        if set(self.vectors) - keep:
            self.vectors = {k: v for k, v in self.vectors.items() if k in keep}
            self.dirty = True

    def save(self) -> None:
        if self.path is None or not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"model": self.model, "vectors": self.vectors}), encoding="utf-8")
        self.dirty = False


def profile_lines(markdown: str) -> list[str]:
    """One text per bullet or semicolon-separated idea under the profile's `##` sections."""
    body = "## " + markdown.split("\n## ", 1)[1] if "\n## " in markdown else ""  # the preamble is not a capability
    blocks: list[list[str]] = []  # each block: bullet or paragraph lines
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            blocks.append([])     # a blank line or heading closes the current block
        elif line.startswith("- ") or not blocks:
            blocks.append([line])
        else:
            blocks[-1].append(line)
    out: list[str] = []
    for block in filter(None, blocks):
        text = re.sub(r"[*`]", "", " ".join(block))
        parts = [text[2:]] if text.startswith("- ") else text.split(";")
        out.extend(p.strip().rstrip(".") for p in parts if len(p.strip()) > 3)
    return out


def duties_text(job: Job) -> str:
    text = job.description or ""
    m = _DUTIES.search(text)
    start = m.start() if m else 0
    return f"{job.title}\n{' '.join(text[start:start + DUTIES_CHARS].split())}".strip()


def freshness(job: Job, today: date) -> float:
    stamp = job.posted_at or job.first_seen
    try:
        seen = datetime.fromisoformat(stamp[:10]).date() if stamp else None
    except ValueError:
        seen = None
    if seen is None:
        return 0.0
    return max(0.0, min(1.0, 1 - (today - seen).days / FRESH_DAYS))


def _unit(v: Sequence[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class S1Scorer:
    def __init__(self, profile_markdown: str, embed: EmbedFn, today: date, cache: EmbeddingCache | None = None):
        self.embed = embed
        self.cache = cache
        self.today = today
        self.lines = profile_lines(profile_markdown)
        if not self.lines:
            raise ValueError("capability profile has no lines to match against")
        self.profile = [_unit(v) for v in embed(self.lines)]

    def similarity(self, vec: Sequence[float]) -> float:
        u = _unit(vec)
        sims = sorted((sum(a * b for a, b in zip(u, p)) for p in self.profile), reverse=True)[:TOP_K]
        return max(0.0, sum(sims) / len(sims))

    def score_all(self, jobs: list[Job]) -> int:
        """Score every S0-passing job in place; dropped jobs get 0.0. Returns the number scored."""
        passing = [j for j in jobs if j.s0_pass]
        for j in jobs:
            if not j.s0_pass:
                j.s1_score = 0.0
        texts = [duties_text(j) for j in passing]
        if self.cache is not None:
            vectors = self.cache.embed(texts, self.embed) if texts else []
            self.cache.prune(texts)
            self.cache.save()
        else:
            vectors = self.embed(texts) if texts else []
        for j, vec in zip(passing, vectors):
            score = SIMILARITY_WEIGHT * self.similarity(vec) + FRESHNESS_WEIGHT * freshness(j, self.today)
            j.s1_score = round(score, 4)
        return len(passing)
