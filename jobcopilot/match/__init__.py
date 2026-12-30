"""M5 matching without AI: S0 rules (drop only on hard exclusions and markets) and S1 scoring (rank)."""

from jobcopilot.match.s0 import S0Rules
from jobcopilot.match.s1 import S1Scorer, load_embedder

__all__ = ["S0Rules", "S1Scorer", "load_embedder"]
