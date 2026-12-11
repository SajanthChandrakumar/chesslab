"""ChessLab Layer-2 Classification & Accuracy package (Phase 3)."""

from chesslab.evaluation.accuracy import AccuracyPolicy, aggregate_game_accuracies, compute_volatility_weights
from chesslab.evaluation.classifier import (
    ClassificationRunSummary,
    classify_analyzed_games,
    classify_game,
    classify_ply,
    compare_models_for_game,
    explain_move_classification,
    list_uncertain_or_missing,
)
from chesslab.evaluation.mate_transitions import MATE_MATRIX_VERSION, evaluate_mate_transition
from chesslab.evaluation.models import (
    ModelACentipawnLoss,
    ModelBLichessWinPercent,
    ModelCStockfishWDL,
    ModelDChessLabHybrid,
    build_default_model_registry,
    get_evaluation_model,
    lichess_move_accuracy,
    lichess_win_percent,
    list_evaluation_models,
    stockfish_wdl_expected_score_pp,
)
from chesslab.evaluation.special_moves import detect_special_moves, static_exchange_eval
from chesslab.evaluation.types import (
    EvalSnapshot,
    MateTransitionResult,
    ModelConfig,
    MoveClassificationResult,
    PlayerAccuracySummary,
    PlyContext,
    QualityAssessment,
    SpecialMoveAssessment,
)
from chesslab.evaluation.uncertainty import assess_ply_quality

__all__ = [
    "AccuracyPolicy",
    "ClassificationRunSummary",
    "EvalSnapshot",
    "MATE_MATRIX_VERSION",
    "MateTransitionResult",
    "ModelACentipawnLoss",
    "ModelBLichessWinPercent",
    "ModelCStockfishWDL",
    "ModelConfig",
    "ModelDChessLabHybrid",
    "MoveClassificationResult",
    "PlayerAccuracySummary",
    "PlyContext",
    "QualityAssessment",
    "SpecialMoveAssessment",
    "aggregate_game_accuracies",
    "assess_ply_quality",
    "build_default_model_registry",
    "classify_analyzed_games",
    "classify_game",
    "classify_ply",
    "compare_models_for_game",
    "compute_volatility_weights",
    "detect_special_moves",
    "evaluate_mate_transition",
    "explain_move_classification",
    "get_evaluation_model",
    "lichess_move_accuracy",
    "lichess_win_percent",
    "list_evaluation_models",
    "list_uncertain_or_missing",
    "static_exchange_eval",
    "stockfish_wdl_expected_score_pp",
]
