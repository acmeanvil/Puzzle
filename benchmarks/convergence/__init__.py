"""Convergence benchmark suite for nonlinear CalculiX solves in Puzzle.

Provides 18 matched benchmark cases across six physical and numerical families
with independently established ground truths (`CONVERGES`, `FIXABLE`, or
`NO_SOLUTION`), cheap diagnostic follow-up builders, and signal extraction from
CalculiX logs, `.sta`, `.cvg`, partial `.frd`, and Puzzle progress events.
"""

from benchmarks.convergence.cases import (
    CASES,
    FOLLOWUPS,
    TRUTHS,
    CaseSpec,
    FollowupSpec,
    build_case,
    build_followup,
)
from benchmarks.convergence.signals import extract_signals

__all__ = [
    "CASES",
    "FOLLOWUPS",
    "TRUTHS",
    "CaseSpec",
    "FollowupSpec",
    "build_case",
    "build_followup",
    "extract_signals",
]
