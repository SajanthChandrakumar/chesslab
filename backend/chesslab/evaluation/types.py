"""Typed data structures for ChessLab Layer-2 Classification & Accuracy (Phase 3).

Strict separation of concerns:
  1. Layer-1 raw Engine Evaluation (input, never mutated)
  2. Mathematical Evaluation Model (Models A-D, interchangeable & versioned)
  3. Basic Move Quality (best/excellent/good/inaccuracy/mistake/blunder/forced/uncertain/insufficient_data)
  4. Special Move Features (stored & reasoned about separately from basic move quality)
  5. Analysis Reliability / Quality Control (no uncalibrated numeric confidence scores)
  6. Aggregated Game Accuracy (multiple methods, per player, coverage-aware)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class EvalSnapshot:
    """Immutable view of a single stored Layer-1 `Evaluation` row."""

    evaluation_id: int
    analysis_run_id: int
    engine_fingerprint_id: int
    ply: int
    search_type: str
    escalation_level: int
    multipv_rank: int
    restricted_move_uci: str | None
    side_to_move: str
    played_move_uci: str
    best_move_uci: str | None
    score_type: str  # cp | mate | terminal_mate | terminal_draw | none
    raw_score_cp: int | None
    raw_score_mate: int | None
    white_score_cp: int | None
    white_score_mate: int | None
    mover_score_cp: int | None
    mover_score_mate: int | None
    raw_wdl_win: int | None
    raw_wdl_draw: int | None
    raw_wdl_loss: int | None
    white_wdl_win: int | None
    white_wdl_draw: int | None
    white_wdl_loss: int | None
    is_lowerbound: bool
    is_upperbound: bool
    is_terminal: bool
    terminal_type: str | None
    claimable_draw_flags: str | None
    pv_uci: str | None
    pv_san: str | None
    pv_is_legal: bool
    search_profile: str
    requested_nodes: int
    nodes_searched: int
    depth_reached: int
    stop_reason: str
    stop_reason_reliability: str
    is_time_capped: bool
    is_incomplete: bool
    raw_cp_delta_mover: int | None
    raw_wdl_expected_delta_mover: float | None
    is_negative_loss: bool
    contradiction_detected: bool


@dataclass(frozen=True, slots=True)
class PlyContext:
    """All immutable Layer-1 inputs needed to classify a single half-move (ply)."""

    game_id: int
    move_id: int
    ply: int
    fullmove_number: int
    side_to_move: str  # white | black
    san: str
    uci: str
    fen_before: str
    fen_after: str
    epd_before: str
    epd_after: str
    legal_moves_count: int
    is_capture: bool
    is_check: bool
    is_checkmate: bool
    is_castling: bool
    is_en_passant: bool
    promotion_piece: str | None

    # Selected highest-level compatible evaluations for this ply
    free_eval: EvalSnapshot | None
    played_eval: EvalSnapshot | None
    multipv_evals: tuple[EvalSnapshot, ...] = ()
    # Earlier escalation level (e.g. level 0 when level 1 exists) for cross-profile stability check
    baseline_free_eval: EvalSnapshot | None = None
    baseline_played_eval: EvalSnapshot | None = None

    # Optional context from previous ply (for conservative `missed_win` detection)
    prev_ply_opponent_loss_pp: float | None = None
    prev_ply_was_book: bool = False
    is_in_opening_book: bool | None = None  # None when no opening reference is configured

    @property
    def used_evaluation_ids(self) -> tuple[int, ...]:
        ids: list[int] = []
        for ev in (
            self.free_eval,
            self.played_eval,
            *self.multipv_evals,
            self.baseline_free_eval,
            self.baseline_played_eval,
        ):
            if ev is not None and ev.evaluation_id not in ids:
                ids.append(ev.evaluation_id)
        return tuple(ids)


@dataclass(frozen=True, slots=True)
class MateTransitionResult:
    """Explicit outcome of the versioned Mate-Transition Matrix (`mate_matrix_v1`)."""

    matrix_version: str
    transition_type: str
    # One of:
    # cp_to_cp | cp_to_positive_mate | cp_to_negative_mate |
    # positive_mate_to_cp | negative_mate_to_cp |
    # positive_mate_to_positive_mate | negative_mate_to_negative_mate |
    # mate_sign_flip | terminal_win | terminal_loss | terminal_draw | missing
    override_category: str | None  # Forced category when transition fully determines quality
    min_severity_category: str | None  # Minimum severity floor (e.g. blunder on allows_mate)
    max_category: str | None  # Ceiling (e.g. never brilliant on delayed mate)
    executed_mate: bool = False
    missed_mate: bool = False
    allows_mate: bool = False
    mate_sign_flip: bool = False
    mate_shortened: bool = False
    mate_delayed_by: int | None = None
    root_contradiction: bool = False
    override_accuracy: float | None = None
    rationale: str = ""


@dataclass(frozen=True, slots=True)
class QualityAssessment:
    """Explicit reliability & quality control verdict (NO uncalibrated numeric probabilities)."""

    quality_status: str  # ok | uncertain | insufficient_data
    reasons: tuple[str, ...] = ()
    is_near_threshold: bool = False
    near_threshold_margin: float | None = None
    follow_up_recommended: bool = False
    follow_up_reason: str | None = None


@dataclass(frozen=True, slots=True)
class SpecialMoveAssessment:
    """Special move flags stored strictly separately from basic move quality."""

    brilliant_candidate: bool = False
    great_candidate: bool = False
    sacrifice: bool = False
    only_good_move: bool = False
    only_legal_move: bool = False
    missed_win: bool = False
    missed_mate: bool = False
    allows_mate: bool = False
    book_move: bool = False
    uncertain: bool = False
    # Explicit determinability map for transparency (e.g. "determined" | "not_determinable_no_multipv")
    determinability: dict[str, str] = field(default_factory=dict)
    rationales: list[dict[str, Any]] = field(default_factory=list)

    def active_flags(self) -> list[str]:
        flags: list[str] = []
        for name in (
            "brilliant_candidate",
            "great_candidate",
            "sacrifice",
            "only_good_move",
            "only_legal_move",
            "missed_win",
            "missed_mate",
            "allows_mate",
            "book_move",
            "uncertain",
        ):
            if getattr(self, name):
                flags.append(name)
        return flags

    def to_dict(self) -> dict[str, Any]:
        return {
            "flags": {
                "brilliant_candidate": self.brilliant_candidate,
                "great_candidate": self.great_candidate,
                "sacrifice": self.sacrifice,
                "only_good_move": self.only_good_move,
                "only_legal_move": self.only_legal_move,
                "missed_win": self.missed_win,
                "missed_mate": self.missed_mate,
                "allows_mate": self.allows_mate,
                "book_move": self.book_move,
                "uncertain": self.uncertain,
            },
            "active_flags": self.active_flags(),
            "determinability": dict(self.determinability),
            "rationales": list(self.rationales),
        }


@dataclass(frozen=True, slots=True)
class ModelConfig:
    """Versioned configuration of an evaluation model with a deterministic fingerprint."""

    model_name: str
    model_version: str
    scale_type: str  # cp | lichess_win_pct | stockfish_wdl | hybrid_win_pct
    description: str
    thresholds: dict[str, float]
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def model_id(self) -> str:
        return f"{self.model_name}@{self.model_version}"

    def config_dict(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "model_version": self.model_version,
            "scale_type": self.scale_type,
            "thresholds": self.thresholds,
            "parameters": self.parameters,
        }

    @property
    def config_fingerprint(self) -> str:
        canonical = json.dumps(self.config_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MoveClassificationResult:
    """Complete Layer-2 classification result for a single ply."""

    game_id: int
    move_id: int
    ply: int
    side_to_move: str
    model_name: str
    model_version: str
    config_fingerprint: str

    # Basic quality (strictly separate from special_moves!)
    basic_quality: str  # best | excellent | good | inaccuracy | mistake | blunder | forced | uncertain | insufficient_data
    quality_status: str  # ok | uncertain | insufficient_data

    # Raw signed deltas (NEVER silently clamped!)
    raw_cp_loss: int | None
    raw_win_pct_loss: float | None
    raw_wdl_loss_pp: float | None
    raw_model_loss: float | None
    clamped_model_loss: float | None
    is_negative_loss: bool

    # Model-derived before/after scores in mover POV (for transparency & volatility weighting)
    mover_score_best: float | None
    mover_score_played: float | None
    white_win_pct_before: float | None
    white_win_pct_after: float | None

    # Per-move accuracy [0, 100] or None when not evaluable
    move_accuracy: float | None

    mate_transition: MateTransitionResult
    quality_assessment: QualityAssessment
    special_moves: SpecialMoveAssessment
    used_evaluation_ids: tuple[int, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class PlayerAccuracySummary:
    """Aggregated game-level accuracy for one player (`white` or `black`) and one method."""

    side: str  # white | black
    aggregation_method: str  # arithmetic | harmonic | lichess_volatility | chesslab_experimental
    accuracy_value: float | None
    total_player_plies: int
    evaluable_plies: int
    included_plies: int
    excluded_forced_plies: int
    excluded_book_plies: int
    excluded_uncertain_plies: int
    excluded_insufficient_plies: int
    mate_plies: int
    coverage_pct: float
    is_complete_game: bool
    meets_min_moves: bool
    exclusion_policy: dict[str, Any] = field(default_factory=dict)
