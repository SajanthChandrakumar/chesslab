"""ChessLab Phase 4 Benchmark & Validation package."""

from chesslab.benchmark.dataset import (
    DATASET_VERSION,
    DEFAULT_SEED,
    EXPLORATORY_PHASE23_GAME_IDS,
    build_benchmark_dataset_manifest,
)
from chesslab.benchmark.metrics import (
    CORE_CATEGORIES,
    MoveEvalPair,
    bootstrap_game_level_ci,
    compute_accuracy_error_metrics,
    compute_classification_metrics,
    game_phase_for_ply,
)
from chesslab.benchmark.runner import (
    ensure_games_analyzed_resumable,
    evaluate_curated_fixtures,
    run_stratified_validation_oracle,
)

__all__ = [
    "CORE_CATEGORIES",
    "DATASET_VERSION",
    "DEFAULT_SEED",
    "EXPLORATORY_PHASE23_GAME_IDS",
    "MoveEvalPair",
    "bootstrap_game_level_ci",
    "build_benchmark_dataset_manifest",
    "compute_accuracy_error_metrics",
    "compute_classification_metrics",
    "ensure_games_analyzed_resumable",
    "evaluate_curated_fixtures",
    "game_phase_for_ply",
    "run_stratified_validation_oracle",
]
