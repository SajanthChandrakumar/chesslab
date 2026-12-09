"""Phase 2 Stockfish Analysis Core schema: engine_fingerprints, analysis_runs,
evaluations, position_cache, and persistent jobs queue.

Revision ID: 0002_phase2
Revises: 0001_phase1
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_phase2"
down_revision = "0001_phase1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "engine_fingerprints",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("fingerprint_key", sa.String(length=64), nullable=False),
        sa.Column("engine_name", sa.String(length=128), nullable=False),
        sa.Column("engine_version", sa.String(length=128), nullable=False),
        sa.Column("binary_path", sa.String(length=512), nullable=False),
        sa.Column("binary_sha256", sa.String(length=64), nullable=False),
        sa.Column("nnue_file", sa.String(length=255), nullable=True),
        sa.Column(
            "nnue_embedded", sa.Boolean(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("nnue_sha256", sa.String(length=64), nullable=True),
        sa.Column("platform_arch", sa.String(length=128), nullable=False),
        sa.Column("compiler_info", sa.Text(), nullable=True),
        sa.Column("supported_options_json", sa.Text(), nullable=False),
        sa.Column("created_at_utc", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fingerprint_key", name="uq_engine_fingerprints_key"),
    )
    op.create_index(
        "ix_engine_fingerprints_binary_sha256",
        "engine_fingerprints",
        ["binary_sha256"],
    )

    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("engine_fingerprint_id", sa.Integer(), nullable=False),
        sa.Column(
            "analysis_version",
            sa.String(length=32),
            nullable=False,
            server_default="phase2_v1",
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "is_preferred", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("search_profile", sa.String(length=32), nullable=False),
        sa.Column(
            "paired_root_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("reset_strategy", sa.String(length=32), nullable=False),
        sa.Column("node_budget", sa.Integer(), nullable=False),
        sa.Column("movetime_cap_ms", sa.Integer(), nullable=False),
        sa.Column("multipv_default", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("threads", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("hash_mb", sa.Integer(), nullable=False),
        sa.Column(
            "syzygy_enabled", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "adaptive_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("total_plies_target", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("plies_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("escalations_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_hits_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("time_capped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_wall_time_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at_utc", sa.String(length=32), nullable=False),
        sa.Column("finished_at_utc", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["engine_fingerprint_id"], ["engine_fingerprints.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analysis_runs_game_id", "analysis_runs", ["game_id"])
    op.create_index(
        "ix_analysis_runs_game_preferred",
        "analysis_runs",
        ["game_id", "is_preferred"],
    )

    op.create_table(
        "evaluations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("analysis_run_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("move_id", sa.Integer(), nullable=False),
        sa.Column("engine_fingerprint_id", sa.Integer(), nullable=False),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("search_type", sa.String(length=32), nullable=False),
        sa.Column("escalation_level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("escalation_trigger", sa.String(length=64), nullable=True),
        sa.Column("multipv_rank", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("restricted_move_uci", sa.String(length=16), nullable=True),
        sa.Column("fen_before", sa.String(length=128), nullable=False),
        sa.Column("position_history_hash", sa.String(length=64), nullable=False),
        sa.Column("halfmove_clock_before", sa.Integer(), nullable=False),
        sa.Column("side_to_move", sa.String(length=8), nullable=False),
        sa.Column("played_move_uci", sa.String(length=16), nullable=False),
        sa.Column("best_move_uci", sa.String(length=16), nullable=True),
        sa.Column("score_type", sa.String(length=24), nullable=False),
        sa.Column("raw_score_cp", sa.Integer(), nullable=True),
        sa.Column("raw_score_mate", sa.Integer(), nullable=True),
        sa.Column("white_score_cp", sa.Integer(), nullable=True),
        sa.Column("white_score_mate", sa.Integer(), nullable=True),
        sa.Column("mover_score_cp", sa.Integer(), nullable=True),
        sa.Column("mover_score_mate", sa.Integer(), nullable=True),
        sa.Column("raw_wdl_win", sa.Integer(), nullable=True),
        sa.Column("raw_wdl_draw", sa.Integer(), nullable=True),
        sa.Column("raw_wdl_loss", sa.Integer(), nullable=True),
        sa.Column("white_wdl_win", sa.Integer(), nullable=True),
        sa.Column("white_wdl_draw", sa.Integer(), nullable=True),
        sa.Column("white_wdl_loss", sa.Integer(), nullable=True),
        sa.Column(
            "is_lowerbound", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "is_upperbound", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "is_terminal", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("terminal_type", sa.String(length=48), nullable=True),
        sa.Column("claimable_draw_flags", sa.String(length=128), nullable=True),
        sa.Column("pv_uci", sa.Text(), nullable=True),
        sa.Column("pv_san", sa.Text(), nullable=True),
        sa.Column(
            "pv_is_legal", sa.Boolean(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("search_profile", sa.String(length=32), nullable=False),
        sa.Column("requested_nodes", sa.Integer(), nullable=False),
        sa.Column("nodes_searched", sa.Integer(), nullable=False),
        sa.Column("depth_reached", sa.Integer(), nullable=False),
        sa.Column("seldepth", sa.Integer(), nullable=True),
        sa.Column("engine_time_ms", sa.Integer(), nullable=True),
        sa.Column("wall_time_ms", sa.Integer(), nullable=False),
        sa.Column("nps", sa.Integer(), nullable=True),
        sa.Column("tbhits", sa.Integer(), nullable=True),
        sa.Column("hashfull", sa.Integer(), nullable=True),
        sa.Column("reset_strategy", sa.String(length=32), nullable=False),
        sa.Column("stop_reason", sa.String(length=32), nullable=False),
        sa.Column("stop_reason_reliability", sa.String(length=16), nullable=False),
        sa.Column(
            "is_time_capped", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "is_incomplete", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("raw_cp_delta_mover", sa.Integer(), nullable=True),
        sa.Column("raw_wdl_expected_delta_mover", sa.Float(), nullable=True),
        sa.Column(
            "is_negative_loss", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "contradiction_detected",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["move_id"], ["moves.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["engine_fingerprint_id"], ["engine_fingerprints.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "analysis_run_id",
            "ply",
            "search_type",
            "escalation_level",
            "multipv_rank",
            name="uq_evaluations_run_ply_scope",
        ),
    )
    op.create_index("ix_evaluations_run_ply", "evaluations", ["analysis_run_id", "ply"])
    op.create_index("ix_evaluations_game_ply", "evaluations", ["game_id", "ply"])

    op.create_table(
        "position_cache",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("engine_fingerprint_id", sa.Integer(), nullable=False),
        sa.Column("epd", sa.String(length=128), nullable=False),
        sa.Column("position_history_hash", sa.String(length=64), nullable=False),
        sa.Column("halfmove_clock", sa.Integer(), nullable=False),
        sa.Column("search_profile", sa.String(length=32), nullable=False),
        sa.Column("node_budget", sa.Integer(), nullable=False),
        sa.Column("multipv", sa.Integer(), nullable=False),
        sa.Column("restricted_move_uci", sa.String(length=16), nullable=True),
        sa.Column("reset_strategy", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at_utc", sa.String(length=32), nullable=False),
        sa.Column("last_hit_at_utc", sa.String(length=32), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(
            ["engine_fingerprint_id"], ["engine_fingerprints.id"]
        ),
        sa.PrimaryKeyConstraint("cache_key"),
    )
    op.create_index(
        "ix_position_cache_engine_fp", "position_cache", ["engine_fingerprint_id"]
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("run_after_utc", sa.String(length=32), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("locked_at_utc", sa.String(length=32), nullable=True),
        sa.Column("lease_expires_at_utc", sa.String(length=32), nullable=True),
        sa.Column("heartbeat_at_utc", sa.String(length=32), nullable=True),
        sa.Column("progress_done", sa.Integer(), nullable=False, default=0, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, default=0, server_default="0"),
        sa.Column("analysis_run_id", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at_utc", sa.String(length=32), nullable=False),
        sa.Column("updated_at_utc", sa.String(length=32), nullable=False),
        sa.Column("finished_at_utc", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_jobs_claim_order", "jobs", ["status", "priority", "run_after_utc"]
    )
    op.create_index("ix_jobs_lease_expiry", "jobs", ["status", "lease_expires_at_utc"])
    # Partial UNIQUE index prevents duplicate active jobs while allowing historical reruns
    op.execute(
        "CREATE UNIQUE INDEX ux_jobs_active_idempotency "
        "ON jobs(idempotency_key) WHERE status IN ('queued', 'running')"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ux_jobs_active_idempotency")
    op.drop_index("ix_jobs_lease_expiry", table_name="jobs")
    op.drop_index("ix_jobs_claim_order", table_name="jobs")
    op.drop_table("jobs")

    op.drop_index("ix_position_cache_engine_fp", table_name="position_cache")
    op.drop_table("position_cache")

    op.drop_index("ix_evaluations_game_ply", table_name="evaluations")
    op.drop_index("ix_evaluations_run_ply", table_name="evaluations")
    op.drop_table("evaluations")

    op.drop_index("ix_analysis_runs_game_preferred", table_name="analysis_runs")
    op.drop_index("ix_analysis_runs_game_id", table_name="analysis_runs")
    op.drop_table("analysis_runs")

    op.drop_index("ix_engine_fingerprints_binary_sha256", table_name="engine_fingerprints")
    op.drop_table("engine_fingerprints")
