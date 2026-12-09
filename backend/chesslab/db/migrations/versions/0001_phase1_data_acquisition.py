"""Initial Phase 1 Data Acquisition schema.

Revision ID: 0001_phase1
Revises:
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_phase1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "players",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="chesscom"),
        sa.Column("player_key", sa.String(length=255), nullable=False),
        sa.Column("identity_source", sa.String(length=32), nullable=False),
        sa.Column("external_uuid", sa.String(length=64), nullable=True),
        sa.Column("external_player_id", sa.Integer(), nullable=True),
        sa.Column("username_current", sa.String(length=128), nullable=False),
        sa.Column("username_lower", sa.String(length=128), nullable=False),
        sa.Column("profile_url", sa.String(length=512), nullable=True),
        sa.Column("country_code", sa.String(length=16), nullable=True),
        sa.Column("joined_at_utc", sa.String(length=32), nullable=True),
        sa.Column("is_primary_user", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("raw_profile_json", sa.Text(), nullable=True),
        sa.Column("created_at_utc", sa.String(length=32), nullable=False),
        sa.Column("updated_at_utc", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("player_key", name="uq_players_player_key"),
    )
    op.create_index("ix_players_external_uuid", "players", ["external_uuid"])
    op.create_index("ix_players_username_lower", "players", ["username_lower"])

    op.create_table(
        "rating_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("captured_at_utc", sa.String(length=32), nullable=False),
        sa.Column("time_class", sa.String(length=32), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("rd", sa.Integer(), nullable=True),
        sa.Column("best_rating", sa.Integer(), nullable=True),
        sa.Column("wins", sa.Integer(), nullable=True),
        sa.Column("losses", sa.Integer(), nullable=True),
        sa.Column("draws", sa.Integer(), nullable=True),
        sa.Column("raw_stats_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_rating_snapshots_player_class_time",
        "rating_snapshots",
        ["player_id", "time_class", "captured_at_utc"],
    )

    op.create_table(
        "games",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="chesscom"),
        sa.Column("source_game_key", sa.String(length=255), nullable=False),
        sa.Column("identity_source", sa.String(length=32), nullable=False),
        sa.Column("external_uuid", sa.String(length=64), nullable=True),
        sa.Column("external_url", sa.String(length=512), nullable=True),
        sa.Column("archive_month", sa.String(length=16), nullable=True),
        sa.Column("white_player_id", sa.Integer(), nullable=False),
        sa.Column("black_player_id", sa.Integer(), nullable=False),
        sa.Column("white_username_at_game", sa.String(length=128), nullable=False),
        sa.Column("black_username_at_game", sa.String(length=128), nullable=False),
        sa.Column("white_rating", sa.Integer(), nullable=True),
        sa.Column("black_rating", sa.Integer(), nullable=True),
        sa.Column("white_result_raw", sa.String(length=64), nullable=False),
        sa.Column("black_result_raw", sa.String(length=64), nullable=False),
        sa.Column("result_pgn", sa.String(length=16), nullable=True),
        sa.Column("termination_normalized", sa.String(length=64), nullable=False),
        sa.Column("termination_raw_pgn", sa.Text(), nullable=True),
        sa.Column(
            "termination_username_mismatch",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("rules", sa.String(length=32), nullable=False),
        sa.Column("time_class", sa.String(length=32), nullable=False),
        sa.Column("time_control_raw", sa.String(length=64), nullable=False),
        sa.Column("base_time_seconds", sa.Integer(), nullable=True),
        sa.Column("increment_seconds", sa.Integer(), nullable=True),
        sa.Column("rated", sa.Boolean(), nullable=False),
        sa.Column("started_at_utc", sa.String(length=32), nullable=True),
        sa.Column("start_time_source", sa.String(length=32), nullable=False),
        sa.Column("ended_at_utc", sa.String(length=32), nullable=True),
        sa.Column("pgn_timezone_raw", sa.String(length=32), nullable=True),
        sa.Column("eco_code", sa.String(length=16), nullable=True),
        sa.Column("eco_url", sa.String(length=512), nullable=True),
        sa.Column("tournament_url", sa.String(length=512), nullable=True),
        sa.Column("match_url", sa.String(length=512), nullable=True),
        sa.Column("initial_setup_fen", sa.String(length=128), nullable=False),
        sa.Column("final_fen_raw", sa.String(length=128), nullable=True),
        sa.Column("raw_fen_field_count", sa.Integer(), nullable=True),
        sa.Column("final_fen_reconstructed", sa.String(length=128), nullable=True),
        sa.Column("final_fen_epd_matches", sa.Boolean(), nullable=True),
        sa.Column("ply_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("clock_semantics", sa.String(length=32), nullable=False),
        sa.Column("chesscom_accuracy_white", sa.Float(), nullable=True),
        sa.Column("chesscom_accuracy_black", sa.Float(), nullable=True),
        sa.Column("accuracies_updated_at_utc", sa.String(length=32), nullable=True),
        sa.Column("parse_status", sa.String(length=32), nullable=False),
        sa.Column("parse_error", sa.Text(), nullable=True),
        sa.Column("data_quality_flags_json", sa.Text(), nullable=True),
        sa.Column("analysis_eligible", sa.Boolean(), nullable=False),
        sa.Column("ineligible_reason", sa.String(length=128), nullable=True),
        sa.Column("raw_json", sa.Text(), nullable=False),
        sa.Column("raw_json_sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_pgn", sa.Text(), nullable=True),
        sa.Column("raw_pgn_sha256", sa.String(length=64), nullable=True),
        sa.Column("imported_at_utc", sa.String(length=32), nullable=False),
        sa.Column("metadata_updated_at_utc", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["white_player_id"], ["players.id"]),
        sa.ForeignKeyConstraint(["black_player_id"], ["players.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_game_key", name="uq_games_source_game_key"),
    )
    op.create_index("ix_games_external_uuid", "games", ["external_uuid"])
    op.create_index("ix_games_external_url", "games", ["external_url"])
    op.create_index("ix_games_archive_month", "games", ["archive_month"])
    op.create_index(
        "ix_games_filter_v1",
        "games",
        ["time_class", "rules", "analysis_eligible", "ended_at_utc"],
    )
    op.create_index("ix_games_white_ended", "games", ["white_player_id", "ended_at_utc"])
    op.create_index("ix_games_black_ended", "games", ["black_player_id", "ended_at_utc"])

    op.create_table(
        "moves",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("fullmove_number", sa.Integer(), nullable=False),
        sa.Column("side_to_move", sa.String(length=8), nullable=False),
        sa.Column("san", sa.String(length=32), nullable=False),
        sa.Column("uci", sa.String(length=16), nullable=False),
        sa.Column("fen_before", sa.String(length=128), nullable=False),
        sa.Column("fen_after", sa.String(length=128), nullable=False),
        sa.Column("epd_before", sa.String(length=128), nullable=False),
        sa.Column("position_history_hash", sa.String(length=64), nullable=False),
        sa.Column("halfmove_clock_before", sa.Integer(), nullable=False),
        sa.Column("legal_moves_count", sa.Integer(), nullable=False),
        sa.Column("is_capture", sa.Boolean(), nullable=False),
        sa.Column("is_check", sa.Boolean(), nullable=False),
        sa.Column("is_checkmate", sa.Boolean(), nullable=False),
        sa.Column("is_castling", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_en_passant", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("promotion_piece", sa.String(length=4), nullable=True),
        sa.Column("clock_raw", sa.String(length=32), nullable=True),
        sa.Column("clock_remaining_ms", sa.Integer(), nullable=True),
        sa.Column("time_spent_ms", sa.Integer(), nullable=True),
        sa.Column("raw_clock_delta_ms", sa.Integer(), nullable=True),
        sa.Column(
            "data_quality_status", sa.String(length=32), nullable=False, server_default="ok"
        ),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("game_id", "ply", name="uq_moves_game_ply"),
    )
    op.create_index("ix_moves_epd_before", "moves", ["epd_before"])

    op.create_table(
        "sync_state",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_key", sa.String(length=64), nullable=False),
        sa.Column("endpoint_url", sa.String(length=512), nullable=False),
        sa.Column("etag", sa.String(length=255), nullable=True),
        sa.Column("last_modified_raw", sa.String(length=128), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("games_count_last_seen", sa.Integer(), nullable=True),
        sa.Column(
            "import_complete", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("last_synced_at_utc", sa.String(length=32), nullable=True),
        sa.Column("last_revalidated_at_utc", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "player_id", "resource_type", "resource_key", name="uq_sync_state_resource"
        ),
    )

    op.create_table(
        "import_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at_utc", sa.String(length=32), nullable=False),
        sa.Column("finished_at_utc", sa.String(length=32), nullable=True),
        sa.Column("archives_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("archives_fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("archives_304", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("archives_skipped_fresh", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_seen", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_unchanged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_skipped_conflict", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("games_parse_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("moves_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors_json", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_import_runs_username", "import_runs", ["username"])

    op.create_table(
        "identity_conflicts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("import_run_id", sa.Integer(), nullable=True),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("archive_month", sa.String(length=16), nullable=True),
        sa.Column("conflict_type", sa.String(length=64), nullable=False),
        sa.Column("existing_key", sa.String(length=255), nullable=True),
        sa.Column("incoming_uuid", sa.String(length=64), nullable=True),
        sa.Column("incoming_url", sa.String(length=512), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("detected_at_utc", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(["import_run_id"], ["import_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("identity_conflicts")
    op.drop_index("ix_import_runs_username", table_name="import_runs")
    op.drop_table("import_runs")
    op.drop_table("sync_state")
    op.drop_index("ix_moves_epd_before", table_name="moves")
    op.drop_table("moves")
    op.drop_index("ix_games_black_ended", table_name="games")
    op.drop_index("ix_games_white_ended", table_name="games")
    op.drop_index("ix_games_filter_v1", table_name="games")
    op.drop_index("ix_games_archive_month", table_name="games")
    op.drop_index("ix_games_external_url", table_name="games")
    op.drop_index("ix_games_external_uuid", table_name="games")
    op.drop_table("games")
    op.drop_index("ix_rating_snapshots_player_class_time", table_name="rating_snapshots")
    op.drop_table("rating_snapshots")
    op.drop_index("ix_players_username_lower", table_name="players")
    op.drop_index("ix_players_external_uuid", table_name="players")
    op.drop_table("players")
