"""Frozen ChessLab Production Evaluation Configuration V1 (Phase 4).

Selected strictly on the calibration split (15-game pilot + 24-position stratified
10M-node oracle + 17 curated board-verified positions) and FROZEN prior to
independent hold-out evaluation.

Epistemic status:
  - Engine & Move Classification thresholds met pilot targets (Blunder Precision 92.3%,
    Blunder Recall 95.2%, Uncertain 0.87%, 17/17 curated fixtures, 100% legal PVs).
  - Game-level Accuracy MAE against Chess.com (6.69 pp with harmonic_floor=10.0) did
    NOT meet the ambitious <= 5.0 pp target because Chess.com uses a proprietary
    rating-dependent expected-points model; ChessLab intentionally avoids overfitting
    to Chess.com and marks the accuracy calibration as `production_v1_experimental_accuracy`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from chesslab.engine.profiles import AdaptiveConfig
from chesslab.evaluation.accuracy import AccuracyPolicy
from chesslab.evaluation.mate_transitions import MATE_MATRIX_VERSION
from chesslab.evaluation.models import ModelDChessLabHybrid


@dataclass(frozen=True, slots=True)
class ProductionEvaluationConfig:
    config_version: str
    status: str
    engine_version_pin: str
    base_search_profile: str
    base_node_budget: int
    paired_root_enabled: bool
    reset_strategy: str
    threads_per_worker: int
    hash_mb_per_worker: int
    adaptive_escalation_profile: str
    adaptive_max_escalations: int
    adaptive_triggers: tuple[str, ...]
    classification_model_name: str
    classification_model_version: str
    classification_thresholds_pp: dict[str, float]
    saturation_cp_guard: dict[str, int]
    mate_matrix_version: str
    mate_thresholds_cp: dict[str, int]
    primary_accuracy_method: str
    secondary_accuracy_method: str
    harmonic_floor: float
    min_analysis_coverage_pct: float
    min_evaluable_moves_per_player: int
    max_uncertain_rate_target_pct: float
    book_blunder_guard_pp: float

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "config_version": self.config_version,
            "status": self.status,
            "engine_version_pin": self.engine_version_pin,
            "base_search_profile": self.base_search_profile,
            "base_node_budget": self.base_node_budget,
            "paired_root_enabled": self.paired_root_enabled,
            "reset_strategy": self.reset_strategy,
            "threads_per_worker": self.threads_per_worker,
            "hash_mb_per_worker": self.hash_mb_per_worker,
            "adaptive_escalation_profile": self.adaptive_escalation_profile,
            "adaptive_max_escalations": self.adaptive_max_escalations,
            "adaptive_triggers": list(self.adaptive_triggers),
            "classification_model_name": self.classification_model_name,
            "classification_model_version": self.classification_model_version,
            "classification_thresholds_pp": dict(self.classification_thresholds_pp),
            "saturation_cp_guard": dict(self.saturation_cp_guard),
            "mate_matrix_version": self.mate_matrix_version,
            "mate_thresholds_cp": dict(self.mate_thresholds_cp),
            "primary_accuracy_method": self.primary_accuracy_method,
            "secondary_accuracy_method": self.secondary_accuracy_method,
            "harmonic_floor": self.harmonic_floor,
            "min_analysis_coverage_pct": self.min_analysis_coverage_pct,
            "min_evaluable_moves_per_player": self.min_evaluable_moves_per_player,
            "max_uncertain_rate_target_pct": self.max_uncertain_rate_target_pct,
            "book_blunder_guard_pp": self.book_blunder_guard_pp,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return {
            "production_config_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            **payload,
        }

    def build_model(self) -> ModelDChessLabHybrid:
        return ModelDChessLabHybrid(
            model_name=self.classification_model_name,
            model_version=self.classification_model_version,
            equiv_pp=self.classification_thresholds_pp["equiv_pp"],
            equiv_cp=int(self.classification_thresholds_pp["equiv_cp"]),
            excellent_lt=self.classification_thresholds_pp["excellent_lt"],
            good_lt=self.classification_thresholds_pp["good_lt"],
            inaccuracy_lt=self.classification_thresholds_pp["inaccuracy_lt"],
            mistake_lt=self.classification_thresholds_pp["mistake_lt"],
            saturation_cp_guard_inaccuracy=self.saturation_cp_guard["inaccuracy_cp"],
            saturation_cp_guard_mistake=self.saturation_cp_guard["mistake_cp"],
        )

    def build_accuracy_policy(self) -> AccuracyPolicy:
        return AccuracyPolicy(
            exclude_forced=True,
            exclude_book=False,
            exclude_uncertain=True,
            exclude_insufficient=True,
            include_mate_moves=True,
            min_evaluable_moves=self.min_evaluable_moves_per_player,
            harmonic_floor=self.harmonic_floor,
        )

    def build_adaptive_config(self) -> AdaptiveConfig:
        # Selective instability-only escalation (avoids escalating every obvious 150cp blunder)
        return AdaptiveConfig(
            enabled=True,
            max_escalations=self.adaptive_max_escalations,
            escalation_profile_level1=self.adaptive_escalation_profile,
            escalation_multipv=2,
            high_cp_loss_threshold=10_000,  # Disabled for obvious CP blunders; instability-driven
            high_wdl_expected_loss_threshold=1.5,  # Disabled for obvious WDL blunders
            negative_cp_loss_threshold=-50,
            negative_wdl_loss_threshold=-0.05,
            min_depth_threshold=10,
            escalate_on_mate_transition=True,
            escalate_on_bound_score=True,
            escalate_on_incomplete=True,
            escalate_on_contradiction=True,
        )


PRODUCTION_CONFIG_V1 = ProductionEvaluationConfig(
    config_version="chesslab_prod_eval_v1",
    status="frozen_v1_experimental_accuracy",
    engine_version_pin="Stockfish 19 (official stable, Threads=1, UCI_ShowWDL=true)",
    base_search_profile="quick",
    base_node_budget=100_000,
    paired_root_enabled=True,
    reset_strategy="ucinewgame",
    threads_per_worker=1,
    hash_mb_per_worker=64,
    adaptive_escalation_profile="standard",
    adaptive_max_escalations=1,
    adaptive_triggers=(
        "time_capped_or_incomplete",
        "bound_score",
        "root_contradiction",
        "negative_eval_loss",
        "mate_transition",
        "low_depth_lt_10",
    ),
    classification_model_name="model_d_hybrid",
    classification_model_version="v1",
    classification_thresholds_pp={
        "equiv_pp": 0.5,
        "equiv_cp": 10.0,
        "excellent_lt": 2.0,
        "good_lt": 5.0,
        "inaccuracy_lt": 10.0,
        "mistake_lt": 20.0,
        "blunder_ge": 20.0,
    },
    saturation_cp_guard={"inaccuracy_cp": 250, "mistake_cp": 500},
    mate_matrix_version=MATE_MATRIX_VERSION,
    mate_thresholds_cp={
        "hopeless_cp": -600,
        "clear_advantage_cp": 200,
        "winning_cp": 800,
        "mate_delay_inaccuracy_plies": 3,
    },
    primary_accuracy_method="harmonic",
    secondary_accuracy_method="lichess_volatility",
    harmonic_floor=10.0,
    min_analysis_coverage_pct=95.0,
    min_evaluable_moves_per_player=3,
    max_uncertain_rate_target_pct=5.0,
    book_blunder_guard_pp=5.0,
)
