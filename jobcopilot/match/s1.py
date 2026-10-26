"""S1 scoring, 0 tokens: rank S0-passing jobs by local embeddings of title + duties against
config/capability_profile.md, plus freshness. Only the best `s1.max_embed_candidates` by the S0.5
pre-rank (match/prerank.py) are embedded; the rest keep their pre-rank, scaled below every embedded
score. S1 only orders jobs; it never drops one.

Embeddings run on this machine (`fastembed`, optional group `match`); nothing is sent anywhere.
Without fastembed the stage is skipped and every score stays 0.0, said in the run report.
"""

from __future__ import annotations

import hashlib
import math
import re
import sys
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path

import numpy as np

from jobcopilot.models import Job

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # ~0.22 GB, ~50 languages, 384 dims
CACHE_DIR = Path(".cache/fastembed")
# Design weights, not measured facts: tune against config/eval_labels.csv once it is filled (slice 3.2).
SIMILARITY_WEIGHT = 0.85
FRESHNESS_WEIGHT = 0.15
FRESH_DAYS = 30        # freshness falls from 1 (today) to 0 (this many days old)
TOP_K = 3              # similarity = mean of the job's best TOP_K matches among profile lines
DUTIES_CHARS = 500     # the model reads ~128 tokens; the rest of the text would be cut anyway
PRERANK_SHARE = 0.9    # a job ranked by pre-rank only scores at most this share of the lowest embedded score

EmbedFn = Callable[[list[str]], Sequence[Sequence[float]]]

# Section headings that start the duties part of a posting (language data, EN/FR/DE/ES).
_DUTIES = re.compile(
    r"(responsibilities|what you(?:'|’)ll do|what you will do|your role|the role|your mission|duties|your tasks|"
    r"key tasks|vos missions|vos responsabilit[ée]s|ihre aufgaben|deine aufgaben|aufgaben|tus funciones|"
    r"responsabilidades|funciones)", re.I)
# The same pattern on lowercased text: about 4x faster than re.I, which mattered at 500,000 jobs (slice 4.4).
_DUTIES_LOWER = re.compile(_DUTIES.pattern)


def load_embedder(model: str = MODEL, cache_dir: Path = CACHE_DIR) -> EmbedFn | None:
    """The fastembed model as a function, or None when fastembed is not installed."""
    try:
        from fastembed import TextEmbedding
    except ImportError:
        return None
    m = TextEmbedding(model, cache_dir=str(cache_dir))
    # float32 rows, never Python float lists: 71,000 jobs x 384 dims as Python floats cost
    # gigabytes of memory on a 7 GB runner.
    return lambda texts: np.asarray(list(m.embed(texts)), dtype=np.float32).reshape(len(texts), -1)


def _progress(msg: str) -> None:
    """Progress on stderr, flushed, so a long or killed run shows where it was."""
    print(f"{time.strftime('%H:%M:%S')} s1: {msg}", file=sys.stderr, flush=True)


class EmbeddingCache:
    """Vectors by hash of the text that was embedded, so an unchanged job is not embedded again.
    The key also covers the model name; a model change starts an empty cache. Stored as a NumPy
    archive (keys + float32 matrix), about 109 MB for 71,000 jobs where JSON took 284 MB, and
    checkpointed while embedding so a run cut off by a time limit keeps what it computed."""

    CHECKPOINT = 5_000    # new vectors between saves while embedding

    def __init__(self, path: Path | None = None, model: str = MODEL):
        self.path = path
        self.model = model
        self.vectors: dict[str, np.ndarray] = {}
        self.dirty = False
        self.hits = 0
        self.misses = 0
        if path is not None and path.exists():
            try:
                with np.load(path, allow_pickle=False) as z:
                    if str(z["model"]) == model:
                        self.vectors = dict(zip((str(k) for k in z["keys"]), z["matrix"].astype(np.float32)))
            except Exception:   # corrupt, old JSON format or unreadable: start empty
                self.vectors = {}

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]

    def embed(self, texts: list[str], embed: EmbedFn, *, seconds: float | None = None) -> list[np.ndarray | None]:
        """Vectors in the order of `texts`; None for a text not embedded within `seconds`.
        Texts are embedded in the order given, so callers put the newest jobs first."""
        keys = [self.key(t) for t in texts]
        missing = list(dict.fromkeys(k for k in keys if k not in self.vectors))
        by_key = dict(zip(keys, texts))
        self.misses = len(missing)
        self.hits = len(keys) - sum(1 for k in keys if k not in self.vectors)
        _progress(f"{len(keys)} texts: {self.hits} from cache, {self.misses} to embed"
                  + (f", budget {seconds:.0f}s" if seconds is not None else ""))
        deadline = None if seconds is None else time.monotonic() + seconds
        done = 0
        for i in range(0, len(missing), self.CHECKPOINT):
            if deadline is not None and time.monotonic() >= deadline:
                break
            chunk = missing[i:i + self.CHECKPOINT]
            for j in range(0, len(chunk), 250):   # small batches so the deadline is checked often
                if deadline is not None and time.monotonic() >= deadline:
                    break
                part = chunk[j:j + 250]
                for k, v in zip(part, np.asarray(embed([by_key[k] for k in part]), dtype=np.float32)):
                    self.vectors[k] = v
                done += len(part)
            self.dirty = True
            self.save()
            _progress(f"embedded {done}/{len(missing)}")
        if done < len(missing):
            _progress(f"time budget reached: {len(missing) - done} texts wait for the next run")
        return [self.vectors.get(k) for k in keys]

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
        keys = list(self.vectors)
        matrix = np.stack([self.vectors[k] for k in keys]) if keys else np.zeros((0, 0), dtype=np.float32)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "wb") as fh:   # a file handle, so numpy does not append ".npz" to the name
            np.savez(fh, model=np.array(self.model), keys=np.array(keys, dtype=str), matrix=matrix)
        tmp.replace(self.path)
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
    low = text.lower()   # same positions unless lowercasing changed the length ("İ"): then the re.I path
    m = _DUTIES_LOWER.search(low) if len(low) == len(text) else _DUTIES.search(text)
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


def _unit_rows(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class S1Scorer:
    def __init__(self, profile_markdown: str, embed: EmbedFn, today: date, cache: EmbeddingCache | None = None,
                 embed_seconds: float | None = None):
        self.embed = embed
        self.cache = cache
        self.embed_seconds = embed_seconds   # time budget for new vectors per run; None = no limit
        self.waiting = 0
        self.candidates = 0      # jobs sent to the model this run (slice 4.4)
        self.prerank_only = 0    # passing jobs left to their pre-rank score
        self.today = today
        self.lines = profile_lines(profile_markdown)
        if not self.lines:
            raise ValueError("capability profile has no lines to match against")
        self.profile = _unit_rows(np.asarray(embed(self.lines), dtype=np.float32))

    def similarities(self, vectors: np.ndarray) -> np.ndarray:
        """Mean of each job's best TOP_K cosine matches among profile lines, all jobs at once."""
        if len(vectors) == 0:
            return np.zeros(0, dtype=np.float32)
        sims = _unit_rows(np.asarray(vectors, dtype=np.float32)) @ self.profile.T
        k = min(TOP_K, sims.shape[1])
        top = np.sort(sims, axis=1)[:, -k:]
        return np.maximum(0.0, top.mean(axis=1))

    def similarity(self, vec: Sequence[float]) -> float:
        return float(self.similarities(np.asarray([vec], dtype=np.float32))[0])

    def score_all(self, jobs: list[Job], prerank: dict[str, float] | None = None,
                  max_candidates: int | None = None) -> int:
        """Score every S0-passing job in place; dropped jobs get 0.0. Returns the number scored by the model.

        With `prerank` and `max_candidates`, only the best `max_candidates` by pre-rank are embedded
        (slice 4.4). Every other passing job, and a candidate still waiting under the time budget, keeps
        its pre-rank as the score, scaled below the lowest embedded score so the model decides the top."""
        prerank = prerank or {}
        passing = [j for j in jobs if j.s0_pass]
        for j in jobs:
            if not j.s0_pass:
                j.s1_score = 0.0
        if max_candidates is not None and len(passing) > max_candidates:
            passing.sort(key=lambda j: (-prerank.get(j.id, 0.0), j.id))
            candidates, rest = passing[:max_candidates], passing[max_candidates:]
        else:
            candidates, rest = passing, []
        self.candidates, self.prerank_only = len(candidates), len(rest)
        # newest first: under a time budget, today's jobs are embedded before the backlog
        candidates.sort(key=lambda j: j.first_seen or "", reverse=True)
        scores, floor = self.score_candidates([(j.id, duties_text(j), freshness(j, self.today)) for j in candidates])
        for j in candidates:
            if j.id in scores:
                j.s1_score = scores[j.id]
        for j in rest + [j for j in candidates if j.id not in scores]:   # not embedded yet: a later run will
            j.s1_score = scaled_prerank(prerank.get(j.id, 0.0), floor)
        return len(scores)

    def score_candidates(self, candidates: list[tuple[str, str, float]]) -> tuple[dict[str, float], float]:
        """(job id, duties text, freshness) of the jobs to embed, newest first. Returns the S1 score by id of
        those embedded within the time budget, and the floor (their lowest score; 1.0 when none) below which
        scaled_prerank puts every other passing job. Sets `waiting`."""
        texts = [t for _, t, _ in candidates]
        started = time.monotonic()
        if self.cache is not None:
            got = self.cache.embed(texts, self.embed, seconds=self.embed_seconds) if texts else []
            self.cache.prune(texts)
            self.cache.save()
        else:
            got = list(np.asarray(self.embed(texts), dtype=np.float32)) if texts else []
        ready = [(c, v) for c, v in zip(candidates, got) if v is not None]
        self.waiting = len(candidates) - len(ready)
        sims = self.similarities(np.stack([v for _, v in ready])) if ready else []
        scores = {c[0]: round(SIMILARITY_WEIGHT * float(sim) + FRESHNESS_WEIGHT * c[2], 4)
                  for (c, _), sim in zip(ready, sims)}
        _progress(f"scored {len(ready)} jobs, {self.waiting} waiting, in {time.monotonic() - started:.0f}s")
        return scores, min(scores.values(), default=1.0)


def scaled_prerank(prerank: float, floor: float) -> float:
    """A pre-rank (0..1) as an S1 score strictly below `floor`, the lowest embedded score (when it is
    above 0). Truncated, not rounded, to 4 decimals, so rounding cannot lift it to the floor."""
    return math.floor(PRERANK_SHARE * floor * max(0.0, min(1.0, prerank)) * 10_000) / 10_000
