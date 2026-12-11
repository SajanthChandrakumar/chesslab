"""SQLAlchemy 2.x ORM models for ChessLab Phase 1 (Data Acquisition).

Implements the Phase 1 entities defined in docs/DATA_MODEL.md:
  - players
  - rating_snapshots
  - games
  - moves
  - sync_state
Plus explicit Phase 1 operational/audit metadata entities:
  - import_runs (durable import/sync run statistics & resumability)
  - identity_conflicts (explicit conflict log — never silently merges conflicting IDs)
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now_iso() -> str:
    """Return canonical UTC ISO-8601 timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Base(DeclarativeBase):
    """Declarative base for all ChessLab ORM models."""


class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chesscom")
    player_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    identity_source: Mapped[str] = mapped_column(String(32), nullable=False)  # uuid | username
    external_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    external_player_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username_current: Mapped[str] = mapped_column(String(128), nullable=False)
    username_lower: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    profile_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    joined_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_primary_user: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_profile_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    updated_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )

    rating_snapshots: Mapped[list[RatingSnapshot]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )
    sync_states: Mapped[list[SyncState]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class RatingSnapshot(Base):
    __tablename__ = "rating_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    player_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("players.id", ondelete="CASCADE"), nullable=False
    )
    captured_at_utc: Mapped[str] = mapped_column(String(32), nullable=False)
    time_class: Mapped[str] = mapped_column(String(32), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    rd: Mapped[int | None] = mapped_column(Integer, nullable=True)
    best_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wins: Mapped[int | None] = mapped_column(Integer, nullable=True)
    losses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draws: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_stats_json: Mapped[str] = mapped_column(Text, nullable=False)

    player: Mapped[Player] = relationship(back_populates="rating_snapshots")

    __table_args__ = (
        Index("ix_rating_snapshots_player_class_time", "player_id", "time_class", "captured_at_utc"),
    )


class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chesscom")
    source_game_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    identity_source: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # uuid | url | composite_fallback
    external_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    external_url: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    archive_month: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)

    white_player_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("players.id"), nullable=False
    )
    black_player_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("players.id"), nullable=False
    )
    white_username_at_game: Mapped[str] = mapped_column(String(128), nullable=False)
    black_username_at_game: Mapped[str] = mapped_column(String(128), nullable=False)
    white_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    black_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)

    white_result_raw: Mapped[str] = mapped_column(String(64), nullable=False)
    black_result_raw: Mapped[str] = mapped_column(String(64), nullable=False)
    result_pgn: Mapped[str | None] = mapped_column(String(16), nullable=True)
    termination_normalized: Mapped[str] = mapped_column(String(64), nullable=False)
    termination_raw_pgn: Mapped[str | None] = mapped_column(Text, nullable=True)
    termination_username_mismatch: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    rules: Mapped[str] = mapped_column(String(32), nullable=False)
    time_class: Mapped[str] = mapped_column(String(32), nullable=False)
    time_control_raw: Mapped[str] = mapped_column(String(64), nullable=False)
    base_time_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    increment_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rated: Mapped[bool] = mapped_column(Boolean, nullable=False)

    started_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    start_time_source: Mapped[str] = mapped_column(String(32), nullable=False)
    ended_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pgn_timezone_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)

    eco_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    eco_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    tournament_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    match_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    initial_setup_fen: Mapped[str] = mapped_column(String(128), nullable=False)
    final_fen_raw: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_fen_field_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    final_fen_reconstructed: Mapped[str | None] = mapped_column(String(128), nullable=True)
    final_fen_epd_matches: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    ply_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    clock_semantics: Mapped[str] = mapped_column(String(32), nullable=False)

    chesscom_accuracy_white: Mapped[float | None] = mapped_column(Float, nullable=True)
    chesscom_accuracy_black: Mapped[float | None] = mapped_column(Float, nullable=True)
    accuracies_updated_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)

    parse_status: Mapped[str] = mapped_column(String(32), nullable=False)  # ok | partial | failed
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_quality_flags_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    analysis_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    ineligible_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)

    raw_json: Mapped[str] = mapped_column(Text, nullable=False)
    raw_json_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_pgn: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_pgn_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    imported_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    metadata_updated_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)

    moves: Mapped[list[Move]] = relationship(
        back_populates="game",
        cascade="all, delete-orphan",
        order_by="Move.ply",
    )

    __table_args__ = (
        Index(
            "ix_games_filter_v1",
            "time_class",
            "rules",
            "analysis_eligible",
            "ended_at_utc",
        ),
        Index("ix_games_white_ended", "white_player_id", "ended_at_utc"),
        Index("ix_games_black_ended", "black_player_id", "ended_at_utc"),
    )


class Move(Base):
    __tablename__ = "moves"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    ply: Mapped[int] = mapped_column(Integer, nullable=False)
    fullmove_number: Mapped[int] = mapped_column(Integer, nullable=False)
    side_to_move: Mapped[str] = mapped_column(String(8), nullable=False)  # white | black
    san: Mapped[str] = mapped_column(String(32), nullable=False)
    uci: Mapped[str] = mapped_column(String(16), nullable=False)

    fen_before: Mapped[str] = mapped_column(String(128), nullable=False)
    fen_after: Mapped[str] = mapped_column(String(128), nullable=False)
    epd_before: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    position_history_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    halfmove_clock_before: Mapped[int] = mapped_column(Integer, nullable=False)
    legal_moves_count: Mapped[int] = mapped_column(Integer, nullable=False)

    is_capture: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_check: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_checkmate: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_castling: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_en_passant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    promotion_piece: Mapped[str | None] = mapped_column(String(4), nullable=True)

    clock_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    clock_remaining_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_spent_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_clock_delta_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data_quality_status: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")

    game: Mapped[Game] = relationship(back_populates="moves")

    __table_args__ = (
        UniqueConstraint("game_id", "ply", name="uq_moves_game_ply"),
    )


class SyncState(Base):
    __tablename__ = "sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    player_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("players.id", ondelete="CASCADE"), nullable=False
    )
    resource_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # profile | stats | archives_index | monthly_games
    resource_key: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint_url: Mapped[str] = mapped_column(String(512), nullable=False)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_modified_raw: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    games_count_last_seen: Mapped[int | None] = mapped_column(Integer, nullable=True)
    import_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_synced_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_revalidated_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    player: Mapped[Player] = relationship(back_populates="sync_states")

    __table_args__ = (
        UniqueConstraint(
            "player_id", "resource_type", "resource_key", name="uq_sync_state_resource"
        ),
    )


class ImportRun(Base):
    """Durable operational record of each historical or incremental import run."""

    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # full | incremental | profile_stats
    status: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # running | completed | failed | interrupted
    started_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    finished_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    archives_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    archives_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    archives_304: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    archives_skipped_fresh: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_skipped_conflict: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    games_parse_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    moves_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdentityConflict(Base):
    """Explicit audit log of game or player identity conflicts (never silently merged)."""

    __tablename__ = "identity_conflicts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_run_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("import_runs.id", ondelete="SET NULL"), nullable=True
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)  # game | player
    archive_month: Mapped[str | None] = mapped_column(String(16), nullable=True)
    conflict_type: Mapped[str] = mapped_column(String(64), nullable=False)
    existing_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    incoming_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    incoming_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    detected_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )


class EngineFingerprint(Base):
    """Normalized identity of an executed Stockfish binary and its NNUE/platform environment."""

    __tablename__ = "engine_fingerprints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    engine_name: Mapped[str] = mapped_column(String(128), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(128), nullable=False)
    binary_path: Mapped[str] = mapped_column(String(512), nullable=False)
    binary_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    nnue_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    nnue_embedded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    nnue_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    platform_arch: Mapped[str] = mapped_column(String(128), nullable=False)
    compiler_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    supported_options_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )


class AnalysisRun(Base):
    """Versioned Stockfish analysis run over an eligible game (never overwrites raw data)."""

    __tablename__ = "analysis_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False, index=True
    )
    engine_fingerprint_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("engine_fingerprints.id"), nullable=False
    )
    analysis_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="phase2_v1"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # running | completed | partial | failed | interrupted | superseded
    is_preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    search_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    paired_root_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reset_strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    node_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    movetime_cap_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    multipv_default: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    threads: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    hash_mb: Mapped[int] = mapped_column(Integer, nullable=False)
    syzygy_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    adaptive_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    total_plies_target: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    plies_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    escalations_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_hits_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    time_capped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_wall_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    finished_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)

    evaluations: Mapped[list[Evaluation]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_analysis_runs_game_preferred", "game_id", "is_preferred"),
    )


class Evaluation(Base):
    """Unaltered Layer-1 engine evaluation (free root, restricted root, adaptive, or terminal)."""

    __tablename__ = "evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    analysis_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    move_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("moves.id", ondelete="CASCADE"), nullable=False
    )
    engine_fingerprint_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("engine_fingerprints.id"), nullable=False
    )

    ply: Mapped[int] = mapped_column(Integer, nullable=False)
    search_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # root_free | root_played_restricted | adaptive_root_free | adaptive_root_played | terminal
    escalation_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    escalation_trigger: Mapped[str | None] = mapped_column(String(64), nullable=True)
    multipv_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    restricted_move_uci: Mapped[str | None] = mapped_column(String(16), nullable=True)

    fen_before: Mapped[str] = mapped_column(String(128), nullable=False)
    position_history_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    halfmove_clock_before: Mapped[int] = mapped_column(Integer, nullable=False)
    side_to_move: Mapped[str] = mapped_column(String(8), nullable=False)
    played_move_uci: Mapped[str] = mapped_column(String(16), nullable=False)
    best_move_uci: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # Strict CP vs Mate separation (never convert Mate to synthetic CP in raw data!)
    score_type: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # cp | mate | terminal_mate | terminal_draw | none
    raw_score_cp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_score_mate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_score_cp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_score_mate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mover_score_cp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mover_score_mate: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Engine WDL model estimates (per mille; NOT calibrated human win probability!)
    raw_wdl_win: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_wdl_draw: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_wdl_loss: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_wdl_win: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_wdl_draw: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_wdl_loss: Mapped[int | None] = mapped_column(Integer, nullable=True)

    is_lowerbound: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_upperbound: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_terminal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    terminal_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    claimable_draw_flags: Mapped[str | None] = mapped_column(String(128), nullable=True)

    pv_uci: Mapped[str | None] = mapped_column(Text, nullable=True)
    pv_san: Mapped[str | None] = mapped_column(Text, nullable=True)
    pv_is_legal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    search_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_nodes: Mapped[int] = mapped_column(Integer, nullable=False)
    nodes_searched: Mapped[int] = mapped_column(Integer, nullable=False)
    depth_reached: Mapped[int] = mapped_column(Integer, nullable=False)
    seldepth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    engine_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wall_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    nps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tbhits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hashfull: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reset_strategy: Mapped[str] = mapped_column(String(32), nullable=False)

    stop_reason: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # nodes_limit | movetime_cap | mate_found | terminal | cache_hit | unknown | error
    stop_reason_reliability: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # exact | inferred | unknown
    is_time_capped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_incomplete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Signed raw paired-root deltas (negative losses preserved UNCHANGED!)
    raw_cp_delta_mover: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_wdl_expected_delta_mover: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_negative_loss: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contradiction_detected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    analysis_run: Mapped[AnalysisRun] = relationship(back_populates="evaluations")

    __table_args__ = (
        UniqueConstraint(
            "analysis_run_id",
            "ply",
            "search_type",
            "escalation_level",
            "multipv_rank",
            name="uq_evaluations_run_ply_scope",
        ),
        Index("ix_evaluations_run_ply", "analysis_run_id", "ply"),
        Index("ix_evaluations_game_ply", "game_id", "ply"),
    )


class PositionCache(Base):
    """History- and engine-version-aware cache for exact, complete Stockfish evaluations."""

    __tablename__ = "position_cache"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    engine_fingerprint_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("engine_fingerprints.id"), nullable=False, index=True
    )
    epd: Mapped[str] = mapped_column(String(128), nullable=False)
    position_history_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    halfmove_clock: Mapped[int] = mapped_column(Integer, nullable=False)
    search_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    node_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    multipv: Mapped[int] = mapped_column(Integer, nullable=False)
    restricted_move_uci: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reset_strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    last_hit_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Job(Base):
    """Persistent SQLite job queue with priority, leases, heartbeat, retries, and idempotency."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    game_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued"
    )  # queued | running | completed | failed | cancelled
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_expires_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    heartbeat_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    progress_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    analysis_run_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("analysis_runs.id", ondelete="SET NULL"), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    updated_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )
    finished_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)

    __table_args__ = (
        Index("ix_jobs_claim_order", "status", "priority", "run_after_utc"),
        Index("ix_jobs_lease_expiry", "status", "lease_expires_at_utc"),
    )


class ClassificationRun(Base):
    """Versioned Layer-2 classification run built purely on stored Layer-1 engine data."""

    __tablename__ = "classification_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    engine_fingerprint_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("engine_fingerprints.id"), nullable=False
    )

    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    scale_type: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    mate_matrix_version: Mapped[str] = mapped_column(String(32), nullable=False)
    accuracy_policy_json: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # completed | partial | insufficient_data
    is_complete_game: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    total_game_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    classified_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ok_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uncertain_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    insufficient_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at_utc: Mapped[str] = mapped_column(
        String(32), nullable=False, default=utc_now_iso
    )

    classifications: Mapped[list[MoveClassification]] = relationship(
        back_populates="classification_run", cascade="all, delete-orphan"
    )
    game_accuracies: Mapped[list[GameAccuracy]] = relationship(
        back_populates="classification_run", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint(
            "analysis_run_id",
            "model_name",
            "model_version",
            "config_fingerprint",
            name="uq_classification_runs_identity",
        ),
        Index("ix_classification_runs_game_model", "game_id", "model_name", "model_version"),
    )


class MoveClassification(Base):
    """Per-ply Layer-2 classification with raw/derived losses, special features, and provenance."""

    __tablename__ = "classifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    classification_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("classification_runs.id", ondelete="CASCADE"), nullable=False
    )
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    move_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("moves.id", ondelete="CASCADE"), nullable=False
    )
    ply: Mapped[int] = mapped_column(Integer, nullable=False)
    side_to_move: Mapped[str] = mapped_column(String(8), nullable=False)

    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    primary_free_evaluation_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("evaluations.id", ondelete="SET NULL"), nullable=True
    )
    primary_played_evaluation_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("evaluations.id", ondelete="SET NULL"), nullable=True
    )
    used_evaluation_ids_json: Mapped[str] = mapped_column(Text, nullable=False)

    basic_quality: Mapped[str] = mapped_column(String(32), nullable=False)
    quality_status: Mapped[str] = mapped_column(String(32), nullable=False)
    uncertainty_reasons_json: Mapped[str] = mapped_column(Text, nullable=False)
    is_near_threshold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    near_threshold_margin: Mapped[float | None] = mapped_column(Float, nullable=True)
    follow_up_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Signed raw losses preserved UNCHANGED alongside clamped derived loss
    raw_cp_loss: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_win_pct_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_wdl_loss_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_model_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    clamped_model_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_negative_loss: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    mover_score_best: Mapped[float | None] = mapped_column(Float, nullable=True)
    mover_score_played: Mapped[float | None] = mapped_column(Float, nullable=True)
    white_win_pct_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    white_win_pct_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    move_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)

    mate_transition_type: Mapped[str] = mapped_column(String(48), nullable=False)
    mate_transition_rationale: Mapped[str] = mapped_column(Text, nullable=False)

    # Special move flags stored strictly separately from basic_quality
    is_brilliant_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_great_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_sacrifice: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_only_good_move: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_only_legal_move: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_missed_win: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_missed_mate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_allows_mate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_book_move: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_uncertain_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    special_moves_json: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)

    classification_run: Mapped[ClassificationRun] = relationship(
        back_populates="classifications"
    )

    __table_args__ = (
        UniqueConstraint("classification_run_id", "ply", name="uq_classifications_run_ply"),
        Index("ix_classifications_game_ply", "game_id", "ply"),
        Index("ix_classifications_quality_status", "quality_status", "basic_quality"),
    )


class GameAccuracy(Base):
    """Per-player, per-method game accuracy linked to a versioned ClassificationRun."""

    __tablename__ = "game_accuracies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    classification_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("classification_runs.id", ondelete="CASCADE"), nullable=False
    )
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # white | black
    aggregation_method: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # arithmetic | harmonic | lichess_volatility | chesslab_experimental
    accuracy_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_player_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evaluable_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    included_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_forced_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_book_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_uncertain_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_insufficient_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mate_plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_complete_game: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    meets_min_moves: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    exclusion_policy_json: Mapped[str] = mapped_column(Text, nullable=False)

    classification_run: Mapped[ClassificationRun] = relationship(
        back_populates="game_accuracies"
    )

    __table_args__ = (
        UniqueConstraint(
            "classification_run_id",
            "side",
            "aggregation_method",
            name="uq_game_accuracies_run_side_method",
        ),
        Index("ix_game_accuracies_game_side", "game_id", "side"),
    )
