"""Import status and data-quality reporting over the local SQLite database."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from chesslab.db.models import (
    Game,
    IdentityConflict,
    ImportRun,
    Move,
    Player,
    RatingSnapshot,
    SyncState,
)
from chesslab.db.session import get_sqlite_pragmas


def build_import_status(engine: Engine, *, username: str | None = None) -> dict[str, Any]:
    """Return concise operational status of players, archives, games, moves, and recent runs."""
    with Session(engine) as session:
        total_players = session.scalar(select(func.count(Player.id))) or 0
        total_games = session.scalar(select(func.count(Game.id))) or 0
        total_moves = session.scalar(select(func.count(Move.id))) or 0
        total_snapshots = session.scalar(select(func.count(RatingSnapshot.id))) or 0
        total_conflicts = session.scalar(select(func.count(IdentityConflict.id))) or 0

        eligible_games = (
            session.scalar(
                select(func.count(Game.id)).where(Game.analysis_eligible.is_(True))
            )
            or 0
        )
        games_with_acc = (
            session.scalar(
                select(func.count(Game.id)).where(
                    Game.chesscom_accuracy_white.is_not(None),
                    Game.chesscom_accuracy_black.is_not(None),
                )
            )
            or 0
        )

        by_time_class = dict(
            session.execute(
                select(Game.time_class, func.count(Game.id)).group_by(Game.time_class)
            ).all()
        )
        by_rules = dict(
            session.execute(
                select(Game.rules, func.count(Game.id)).group_by(Game.rules)
            ).all()
        )

        archive_states = list(
            session.scalars(
                select(SyncState)
                .where(SyncState.resource_type == "monthly_games")
                .order_by(SyncState.resource_key.asc())
            )
        )
        completed_archives = sum(1 for s in archive_states if s.import_complete)
        incomplete_archives = [s.resource_key for s in archive_states if not s.import_complete]
        empty_archives = [
            s.resource_key
            for s in archive_states
            if s.import_complete and s.games_count_last_seen == 0
        ]

        recent_runs_q = select(ImportRun).order_by(ImportRun.id.desc()).limit(5)
        if username:
            recent_runs_q = recent_runs_q.where(
                ImportRun.username == username.strip().lower()
            )
        recent_runs = [
            {
                "id": r.id,
                "username": r.username,
                "mode": r.mode,
                "status": r.status,
                "started_at_utc": r.started_at_utc,
                "finished_at_utc": r.finished_at_utc,
                "archives_total": r.archives_total,
                "archives_fetched": r.archives_fetched,
                "archives_304": r.archives_304,
                "archives_skipped_fresh": r.archives_skipped_fresh,
                "games_inserted": r.games_inserted,
                "games_updated": r.games_updated,
                "games_unchanged": r.games_unchanged,
                "games_skipped_conflict": r.games_skipped_conflict,
                "moves_inserted": r.moves_inserted,
            }
            for r in session.scalars(recent_runs_q)
        ]

    return {
        "sqlite_pragmas": get_sqlite_pragmas(engine),
        "counts": {
            "players": total_players,
            "rating_snapshots": total_snapshots,
            "games": total_games,
            "v1_analysis_eligible_games": eligible_games,
            "games_with_chesscom_accuracy": games_with_acc,
            "moves": total_moves,
            "identity_conflicts": total_conflicts,
            "monthly_archives_tracked": len(archive_states),
            "monthly_archives_complete": completed_archives,
        },
        "games_by_time_class": by_time_class,
        "games_by_rules": by_rules,
        "incomplete_archives": incomplete_archives,
        "empty_archives": empty_archives,
        "recent_import_runs": recent_runs,
    }


def build_quality_report(engine: Engine) -> dict[str, Any]:
    """Generate a comprehensive Phase 1 data-quality and raw-vs-normalized deviation report."""
    with Session(engine) as session:
        games = list(session.scalars(select(Game)))
        total_games = len(games)

        parse_statuses = Counter(g.parse_status for g in games)
        ineligible_reasons = Counter(
            g.ineligible_reason for g in games if not g.analysis_eligible
        )
        identity_sources = Counter(g.identity_source for g in games)
        start_time_sources = Counter(g.start_time_source for g in games)
        clock_semantics = Counter(g.clock_semantics for g in games)
        raw_fen_fields = Counter(g.raw_fen_field_count for g in games)
        terminations = Counter(g.termination_normalized for g in games)
        rated_counts = Counter("rated" if g.rated else "unrated" for g in games)

        quality_flags: Counter[str] = Counter()
        fen_epd_mismatches = 0
        termination_mismatches = 0
        undefined_eco = 0
        missing_eco_url = 0
        for g in games:
            if g.final_fen_epd_matches is False:
                fen_epd_mismatches += 1
            if g.termination_username_mismatch:
                termination_mismatches += 1
            if g.eco_url is None:
                missing_eco_url += 1
            elif g.eco_url.endswith("/Undefined"):
                undefined_eco += 1
            if g.data_quality_flags_json:
                for flag in json.loads(g.data_quality_flags_json):
                    quality_flags[flag] += 1

        # Move-level quality breakdown
        total_moves = session.scalar(select(func.count(Move.id))) or 0
        move_quality_counts = dict(
            session.execute(
                select(Move.data_quality_status, func.count(Move.id)).group_by(
                    Move.data_quality_status
                )
            ).all()
        )
        moves_null_time_spent = (
            session.scalar(
                select(func.count(Move.id)).where(Move.time_spent_ms.is_(None))
            )
            or 0
        )
        moves_null_remaining = (
            session.scalar(
                select(func.count(Move.id)).where(Move.clock_remaining_ms.is_(None))
            )
            or 0
        )
        castling_moves = (
            session.scalar(
                select(func.count(Move.id)).where(Move.is_castling.is_(True))
            )
            or 0
        )
        en_passant_moves = (
            session.scalar(
                select(func.count(Move.id)).where(Move.is_en_passant.is_(True))
            )
            or 0
        )
        promotion_moves = (
            session.scalar(
                select(func.count(Move.id)).where(Move.promotion_piece.is_not(None))
            )
            or 0
        )
        checkmate_moves = (
            session.scalar(
                select(func.count(Move.id)).where(Move.is_checkmate.is_(True))
            )
            or 0
        )

        # Duplicate & integrity invariants
        dup_urls = session.execute(
            select(Game.external_url, func.count(Game.id))
            .where(Game.external_url.is_not(None))
            .group_by(Game.external_url)
            .having(func.count(Game.id) > 1)
        ).all()
        dup_uuids = session.execute(
            select(Game.external_uuid, func.count(Game.id))
            .where(Game.external_uuid.is_not(None))
            .group_by(Game.external_uuid)
            .having(func.count(Game.id) > 1)
        ).all()

        # Check every ok game has move_count == ply_count
        move_counts_by_game = dict(
            session.execute(
                select(Move.game_id, func.count(Move.id)).group_by(Move.game_id)
            ).all()
        )
        ply_count_mismatches = sum(
            1
            for g in games
            if g.parse_status == "ok" and move_counts_by_game.get(g.id, 0) != g.ply_count
        )

        # Accuracies breakdown by time_class
        acc_by_class: dict[str, dict[str, int]] = {}
        for g in games:
            bucket = acc_by_class.setdefault(
                g.time_class, {"total": 0, "with_accuracies": 0}
            )
            bucket["total"] += 1
            if (
                g.chesscom_accuracy_white is not None
                and g.chesscom_accuracy_black is not None
            ):
                bucket["with_accuracies"] += 1

        conflicts_by_type = dict(
            session.execute(
                select(
                    IdentityConflict.conflict_type, func.count(IdentityConflict.id)
                ).group_by(IdentityConflict.conflict_type)
            ).all()
        )

    return {
        "total_games": total_games,
        "total_moves": total_moves,
        "v1_analysis_eligible": sum(1 for g in games if g.analysis_eligible),
        "v1_ineligible_reasons": dict(ineligible_reasons),
        "parse_statuses": dict(parse_statuses),
        "rated_distribution": dict(rated_counts),
        "identity_sources": dict(identity_sources),
        "start_time_sources": dict(start_time_sources),
        "clock_semantics": dict(clock_semantics),
        "raw_fen_field_counts": {str(k): v for k, v in raw_fen_fields.items()},
        "terminations_normalized": dict(terminations),
        "accuracies_by_time_class": acc_by_class,
        "raw_vs_normalized_deviations": {
            "historical_4field_fens_reconstructed_to_6field": raw_fen_fields.get(4, 0),
            "final_fen_epd_mismatches": fen_epd_mismatches,
            "termination_username_mismatches": termination_mismatches,
            "missing_eco_url": missing_eco_url,
            "undefined_eco_url": undefined_eco,
            "ply_count_vs_stored_moves_mismatches": ply_count_mismatches,
        },
        "game_quality_flags": dict(sorted(quality_flags.items())),
        "move_quality": {
            "status_breakdown": move_quality_counts,
            "moves_with_null_time_spent": moves_null_time_spent,
            "moves_with_null_clock_remaining": moves_null_remaining,
            "special_moves_reconstructed": {
                "castling": castling_moves,
                "en_passant": en_passant_moves,
                "promotions": promotion_moves,
                "checkmates": checkmate_moves,
            },
        },
        "integrity_checks": {
            "duplicate_external_urls": len(dup_urls),
            "duplicate_external_uuids": len(dup_uuids),
            "ply_count_mismatches": ply_count_mismatches,
            "identity_conflicts_by_type": conflicts_by_type,
        },
    }
