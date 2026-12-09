"""Experimental search profiles and adaptive escalation heuristics (Phase 2).

Note: All node budgets and adaptive trigger thresholds are experimental baselines
to be validated empirically in Phase 2/4 benchmarks — NOT final production parameters.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SearchProfile:
    """Experimental Stockfish search budget profile."""

    name: str
    node_budget: int
    movetime_cap_ms: int
    default_multipv: int = 1


SEARCH_PROFILES: dict[str, SearchProfile] = {
    "quick": SearchProfile(
        name="quick",
        node_budget=100_000,
        movetime_cap_ms=3_000,
        default_multipv=1,
    ),
    "standard": SearchProfile(
        name="standard",
        node_budget=500_000,
        movetime_cap_ms=10_000,
        default_multipv=1,
    ),
    "deep": SearchProfile(
        name="deep",
        node_budget=2_000_000,
        movetime_cap_ms=25_000,
        default_multipv=2,
    ),
    "validation": SearchProfile(
        name="validation",
        node_budget=10_000_000,
        movetime_cap_ms=120_000,
        default_multipv=2,
    ),
}


def get_search_profile(
    name: str,
    *,
    node_budget_override: int | None = None,
    movetime_cap_ms_override: int | None = None,
    multipv_override: int | None = None,
) -> SearchProfile:
    key = name.strip().lower()
    if key not in SEARCH_PROFILES:
        raise ValueError(
            f"Unknown search profile {name!r}; expected one of {sorted(SEARCH_PROFILES)}"
        )
    base = SEARCH_PROFILES[key]
    return SearchProfile(
        name=base.name,
        node_budget=node_budget_override if node_budget_override is not None else base.node_budget,
        movetime_cap_ms=(
            movetime_cap_ms_override
            if movetime_cap_ms_override is not None
            else base.movetime_cap_ms
        ),
        default_multipv=(
            multipv_override if multipv_override is not None else base.default_multipv
        ),
    )


@dataclass(frozen=True, slots=True)
class AdaptiveConfig:
    """Configurable experimental heuristics for selective deepening of critical positions.

    Not final move classification — purely search-budget escalation triggers.
    """

    enabled: bool = True
    max_escalations: int = 2
    escalation_profile_level1: str = "deep"
    escalation_multipv: int = 2
    high_cp_loss_threshold: int = 200
    high_wdl_expected_loss_threshold: float = 0.15
    negative_cp_loss_threshold: int = -50
    negative_wdl_loss_threshold: float = -0.05
    min_depth_threshold: int = 10
    escalate_on_mate_transition: bool = True
    escalate_on_bound_score: bool = True
    escalate_on_incomplete: bool = True
    escalate_on_contradiction: bool = True
