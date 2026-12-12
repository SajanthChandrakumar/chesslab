"""Typed Pydantic v2 Request & Response Schemas for ChessLab REST API (`/api/v1`)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    api_version: str = "v1"
    sqlite_journal_mode: str | None = None
    sqlite_foreign_keys: int | None = None
    stockfish_configured_path: str
    stockfish_binary_exists: bool
    production_config_version: str
    production_model_id: str
    games_total: int
    v1_eligible_games: int
    analyzed_games: int
    jobs_queued: int
    jobs_running: int
    jobs_failed: int


class ModeRatingCard(BaseModel):
    time_class: Literal["bullet", "blitz", "rapid"]
    current_rating: int | None = None
    best_rating: int | None = None
    snapshot_captured_at_utc: str | None = None
    latest_game_rating: int | None = None
    latest_game_ended_at_utc: str | None = None
    target_elo: int = 1000
    distance_to_target: int | None = None
    progress_pct: float | None = None
    games_played: int = 0
    wins: int = 0
    losses: int = 0
    draws: int = 0
    analyzed_games: int = 0


class GameSummaryItem(BaseModel):
    id: int
    external_url: str | None = None
    time_class: str
    time_control_raw: str
    rules: str
    rated: bool
    ended_at_utc: str | None = None
    user_side: Literal["white", "black"]
    opponent_username: str
    user_rating: int | None = None
    opponent_rating: int | None = None
    white_username: str
    black_username: str
    white_rating: int | None = None
    black_rating: int | None = None
    outcome_for_user: Literal["win", "loss", "draw"]
    termination_normalized: str
    ply_count: int
    eco_code: str | None = None
    opening_name: str | None = None
    analysis_eligible: bool
    ineligible_reason: str | None = None
    analysis_status: Literal["analyzed", "queued", "running", "failed", "not_analyzed", "ineligible"]
    analysis_run_id: int | None = None
    analysis_profile: str | None = None
    chesslab_accuracy_white: float | None = None
    chesslab_accuracy_black: float | None = None
    chesslab_accuracy_user: float | None = None
    chesslab_accuracy_method: str | None = None
    chesslab_is_complete: bool | None = None
    chesscom_accuracy_white: float | None = None
    chesscom_accuracy_black: float | None = None
    chesscom_accuracy_user: float | None = None


class OverviewResponse(BaseModel):
    username: str
    target_elo: int = 1000
    filters: dict[str, Any]
    modes: list[ModeRatingCard]
    totals: dict[str, Any]
    last_successful_sync_utc: str | None = None
    active_jobs: dict[str, int]
    recent_games: list[GameSummaryItem]
    production_config: dict[str, Any]


class RatingPoint(BaseModel):
    game_id: int
    ended_at_utc: str
    time_class: str
    rating: int
    outcome: Literal["win", "loss", "draw"]
    source: Literal["game_history"] = "game_history"


class RatingHistoryResponse(BaseModel):
    username: str
    time_class: str | None = None
    days: int | None = None
    points: list[RatingPoint]
    snapshots: list[dict[str, Any]]


class PaginatedGamesResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: list[GameSummaryItem]


class EvalPointSchema(BaseModel):
    score_type: str | None = None  # cp | mate | terminal_mate | terminal_draw | none | None
    white_cp: int | None = None
    white_mate: int | None = None
    mover_cp: int | None = None
    mover_mate: int | None = None
    white_win_pct: float | None = None
    is_lowerbound: bool = False
    is_upperbound: bool = False
    depth: int | None = None
    nodes: int | None = None
    search_profile: str | None = None
    is_time_capped: bool = False
    is_incomplete: bool = False


class MoveReviewItem(BaseModel):
    move_id: int
    ply: int
    fullmove_number: int
    side_to_move: Literal["white", "black"]
    san: str
    uci: str
    fen_before: str
    fen_after: str
    legal_moves_count: int
    is_capture: bool
    is_check: bool
    is_checkmate: bool
    is_castling: bool
    is_en_passant: bool
    promotion_piece: str | None = None
    clock_raw: str | None = None
    clock_remaining_ms: int | None = None
    time_spent_ms: int | None = None
    clock_quality_status: str

    # Explicitly separated before vs after evaluations (NEVER conflated!)
    eval_before: EvalPointSchema | None = None
    eval_after: EvalPointSchema | None = None

    best_move_uci: str | None = None
    best_move_san: str | None = None
    best_pv_uci: list[str] = Field(default_factory=list)
    best_pv_san: list[str] = Field(default_factory=list)
    played_pv_uci: list[str] = Field(default_factory=list)
    played_pv_san: list[str] = Field(default_factory=list)
    pv_is_legal: bool = True

    basic_quality: str | None = None
    quality_status: str | None = None
    uncertainty_reasons: list[str] = Field(default_factory=list)
    raw_cp_loss: int | None = None
    raw_win_pct_loss: float | None = None
    clamped_model_loss: float | None = None
    is_negative_loss: bool = False
    move_accuracy: float | None = None
    mate_transition_type: str | None = None
    special_flags: list[str] = Field(default_factory=list)
    special_determinability: dict[str, str] = Field(default_factory=dict)
    explanation: str | None = None
    explanation_items: list[str] = Field(default_factory=list)
    is_critical_moment: bool = False


class AccuracyDetailItem(BaseModel):
    side: Literal["white", "black"]
    aggregation_method: str
    accuracy_value: float | None = None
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


class GameReviewResponse(BaseModel):
    game: GameSummaryItem
    initial_setup_fen: str
    clock_semantics: str
    analysis_meta: dict[str, Any]
    classification_meta: dict[str, Any] | None = None
    accuracies: list[AccuracyDetailItem] = Field(default_factory=list)
    primary_accuracy_white: float | None = None
    primary_accuracy_black: float | None = None
    primary_accuracy_method: str
    accuracy_disclaimer: str
    chesscom_accuracy_reference: dict[str, float | None] | None = None
    moves: list[MoveReviewItem]
    critical_plies: list[int] = Field(default_factory=list)
    user_blunder_plies: list[int] = Field(default_factory=list)
    user_mistake_plies: list[int] = Field(default_factory=list)


class AnalyzeGameRequest(BaseModel):
    profile: Literal["quick", "standard", "deep"] = "quick"
    priority: int = Field(default=50, ge=1, le=1000)
    adaptive_enabled: bool = True


class AnalyzeBulkRequest(BaseModel):
    game_ids: list[int] = Field(min_length=1, max_length=20)
    profile: Literal["quick", "standard", "deep"] = "quick"
    priority: int = Field(default=100, ge=1, le=1000)
    adaptive_enabled: bool = True


class DeepAnalyzePlyRequest(BaseModel):
    priority: int = Field(default=25, ge=1, le=1000)


class JobItem(BaseModel):
    id: int
    job_type: str
    game_id: int | None = None
    status: str
    priority: int
    attempt_count: int
    max_attempts: int
    progress_done: int
    progress_total: int
    analysis_run_id: int | None = None
    profile_name: str | None = None
    worker_id: str | None = None
    last_error: str | None = None
    created_at_utc: str
    updated_at_utc: str
    finished_at_utc: str | None = None


class JobsListResponse(BaseModel):
    counts_by_status: dict[str, int]
    total_jobs: int
    items: list[JobItem]


class EnqueueJobResponse(BaseModel):
    job_id: int
    game_id: int
    created: bool
    profile: str
    status: str


class BulkEnqueueResponse(BaseModel):
    requested: int
    created: int
    reused_existing: int
    skipped_ineligible: list[int]
    jobs: list[EnqueueJobResponse]


class SyncTriggerRequest(BaseModel):
    username: str | None = None
    mode: Literal["incremental", "full"] = "incremental"


class SyncTriggerResponse(BaseModel):
    status: str
    username: str
    mode: str
    summary: dict[str, Any] | None = None
    error: str | None = None
