"""Phase 3 Classification & Accuracy schema: classification_runs, classifications, game_accuracies.

Revision ID: 0003_phase3
Revises: 0002_phase2
Create Date: 2026-12-12 00:00:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_phase3"
down_revision = "0002_phase2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "classification_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("analysis_run_id", sa.Integer(), nullable=False),
        sa.Column("engine_fingerprint_id", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("scale_type", sa.String(length=32), nullable=False),
        sa.Column("config_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("mate_matrix_version", sa.String(length=32), nullable=False),
        sa.Column("accuracy_policy_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_complete_game", sa.Boolean(), nullable=False),
        sa.Column("total_game_plies", sa.Integer(), nullable=False),
        sa.Column("classified_plies", sa.Integer(), nullable=False),
        sa.Column("ok_plies", sa.Integer(), nullable=False),
        sa.Column("uncertain_plies", sa.Integer(), nullable=False),
        sa.Column("insufficient_plies", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=False),
        sa.Column("created_at_utc", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["engine_fingerprint_id"], ["engine_fingerprints.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "analysis_run_id",
            "model_name",
            "model_version",
            "config_fingerprint",
            name="uq_classification_runs_identity",
        ),
    )
    op.create_index("ix_classification_runs_game_id", "classification_runs", ["game_id"])
    op.create_index(
        "ix_classification_runs_analysis_run_id", "classification_runs", ["analysis_run_id"]
    )
    op.create_index(
        "ix_classification_runs_game_model",
        "classification_runs",
        ["game_id", "model_name", "model_version"],
    )

    op.create_table(
        "classifications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("classification_run_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("move_id", sa.Integer(), nullable=False),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("side_to_move", sa.String(length=8), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("config_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("primary_free_evaluation_id", sa.Integer(), nullable=True),
        sa.Column("primary_played_evaluation_id", sa.Integer(), nullable=True),
        sa.Column("used_evaluation_ids_json", sa.Text(), nullable=False),
        sa.Column("basic_quality", sa.String(length=32), nullable=False),
        sa.Column("quality_status", sa.String(length=32), nullable=False),
        sa.Column("uncertainty_reasons_json", sa.Text(), nullable=False),
        sa.Column("is_near_threshold", sa.Boolean(), nullable=False),
        sa.Column("near_threshold_margin", sa.Float(), nullable=True),
        sa.Column("follow_up_recommended", sa.Boolean(), nullable=False),
        sa.Column("raw_cp_loss", sa.Integer(), nullable=True),
        sa.Column("raw_win_pct_loss", sa.Float(), nullable=True),
        sa.Column("raw_wdl_loss_pp", sa.Float(), nullable=True),
        sa.Column("raw_model_loss", sa.Float(), nullable=True),
        sa.Column("clamped_model_loss", sa.Float(), nullable=True),
        sa.Column("is_negative_loss", sa.Boolean(), nullable=False),
        sa.Column("mover_score_best", sa.Float(), nullable=True),
        sa.Column("mover_score_played", sa.Float(), nullable=True),
        sa.Column("white_win_pct_before", sa.Float(), nullable=True),
        sa.Column("white_win_pct_after", sa.Float(), nullable=True),
        sa.Column("move_accuracy", sa.Float(), nullable=True),
        sa.Column("mate_transition_type", sa.String(length=48), nullable=False),
        sa.Column("mate_transition_rationale", sa.Text(), nullable=False),
        sa.Column("is_brilliant_candidate", sa.Boolean(), nullable=False),
        sa.Column("is_great_candidate", sa.Boolean(), nullable=False),
        sa.Column("is_sacrifice", sa.Boolean(), nullable=False),
        sa.Column("is_only_good_move", sa.Boolean(), nullable=False),
        sa.Column("is_only_legal_move", sa.Boolean(), nullable=False),
        sa.Column("is_missed_win", sa.Boolean(), nullable=False),
        sa.Column("is_missed_mate", sa.Boolean(), nullable=False),
        sa.Column("is_allows_mate", sa.Boolean(), nullable=False),
        sa.Column("is_book_move", sa.Boolean(), nullable=False),
        sa.Column("is_uncertain_flag", sa.Boolean(), nullable=False),
        sa.Column("special_moves_json", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["classification_run_id"], ["classification_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["move_id"], ["moves.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["primary_free_evaluation_id"], ["evaluations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["primary_played_evaluation_id"], ["evaluations.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("classification_run_id", "ply", name="uq_classifications_run_ply"),
    )
    op.create_index("ix_classifications_game_ply", "classifications", ["game_id", "ply"])
    op.create_index(
        "ix_classifications_quality_status",
        "classifications",
        ["quality_status", "basic_quality"],
    )

    op.create_table(
        "game_accuracies",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("classification_run_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("aggregation_method", sa.String(length=32), nullable=False),
        sa.Column("accuracy_value", sa.Float(), nullable=True),
        sa.Column("total_player_plies", sa.Integer(), nullable=False),
        sa.Column("evaluable_plies", sa.Integer(), nullable=False),
        sa.Column("included_plies", sa.Integer(), nullable=False),
        sa.Column("excluded_forced_plies", sa.Integer(), nullable=False),
        sa.Column("excluded_book_plies", sa.Integer(), nullable=False),
        sa.Column("excluded_uncertain_plies", sa.Integer(), nullable=False),
        sa.Column("excluded_insufficient_plies", sa.Integer(), nullable=False),
        sa.Column("mate_plies", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=False),
        sa.Column("is_complete_game", sa.Boolean(), nullable=False),
        sa.Column("meets_min_moves", sa.Boolean(), nullable=False),
        sa.Column("exclusion_policy_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["classification_run_id"], ["classification_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "classification_run_id",
            "side",
            "aggregation_method",
            name="uq_game_accuracies_run_side_method",
        ),
    )
    op.create_index("ix_game_accuracies_game_side", "game_accuracies", ["game_id", "side"])


def downgrade() -> None:
    op.drop_index("ix_game_accuracies_game_side", table_name="game_accuracies")
    op.drop_table("game_accuracies")
    op.drop_index("ix_classifications_quality_status", table_name="classifications")
    op.drop_index("ix_classifications_game_ply", table_name="classifications")
    op.drop_table("classifications")
    op.drop_index("ix_classification_runs_game_model", table_name="classification_runs")
    op.drop_index("ix_classification_runs_analysis_run_id", table_name="classification_runs")
    op.drop_index("ix_classification_runs_game_id", table_name="classification_runs")
    op.drop_table("classification_runs")
