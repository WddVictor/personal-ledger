"""Cross-source matching."""

from .duplicates import MatchCandidate, apply_match_groups, find_duplicate_groups, score_duplicate

__all__ = [
    "MatchCandidate",
    "apply_match_groups",
    "find_duplicate_groups",
    "score_duplicate",
]
