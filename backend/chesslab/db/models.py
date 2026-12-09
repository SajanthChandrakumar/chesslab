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
