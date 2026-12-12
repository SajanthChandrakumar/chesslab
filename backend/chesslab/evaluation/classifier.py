"""Layer-2 Classification & Accuracy Orchestrator (Phase 3).

Reads strictly from stored Layer-1 `AnalysisRun` and `Evaluation` rows:
  - Never invokes Stockfish during classification.
  - Never mutates or overwrites Layer-1 raw engine rows.
  - Supports multiple models per game independently via versioned `ClassificationRun` rows.
  - Idempotent on `(analysis_run_id, model_name, model_version, config_fingerprint)`.
  - Optionally enqueues deeper follow-up analysis jobs via the existing SQLite `jobs` queue.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Collection, Sequence

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from chesslab.db.models import (
    AnalysisRun,
    ClassificationRun,
    Evaluation,
    Game,
    GameAccuracy,
    Move,
    MoveClassification,
    utc_now_iso,
)
from chesslab.db.session import begin_immediate
from chesslab.evaluation.accuracy import AccuracyPolicy, aggregate_game_accuracies
from chesslab.evaluation.mate_transitions import (
    MATE_MATRIX_VERSION,
    apply_severity_floor,
    evaluate_mate_transition,
)
from chesslab.evaluation.models import (
    EvaluationModel,
    eval_to_mover_win_pct,
    eval_to_white_win_pct,
    get_evaluation_model,
    lichess_move_accuracy,
    mover_wdl_expected_pp,
)
from chesslab.evaluation.special_moves import detect_special_moves
from chesslab.evaluation.types import (
    EvalSnapshot,
    MoveClassificationResult,
    PlayerAccuracySummary,
    PlyContext,
)
from chesslab.evaluation.uncertainty import assess_ply_quality
from chesslab.jobs.queue import enqueue_analysis_job


@dataclass(frozen=True, slots=True)
class ClassificationRunSummary:
    classification_run_id: int
    game_id: int
    analysis_run_id: int
    model_name: str
    model_version: str
    config_fingerprint: str
    status: str
    is_complete_game: bool
    total_game_plies: int
    classified_plies: int
    ok_plies: int
    uncertain_plies: int
    insufficient_plies: int
    coverage_pct: float
    reused_existing: bool
    follow_up_job_id: int | None
    accuracies: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "classification_run_id": self.classification_run_id,
            "game_id": self.game_id,
            "analysis_run_id": self.analysis_run_id,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "config_fingerprint": self.config_fingerprint,
            "status": self.status,
            "is_complete_game": self.is_complete_game,
            "total_game_plies": self.total_game_plies,
            "classified_plies": self.classified_plies,
            "ok_plies": self.ok_plies,
            "uncertain_plies": self.uncertain_plies,
            "insufficient_plies": self.insufficient_plies,
            "coverage_pct": self.coverage_pct,
            "reused_existing": self.reused_existing,
            "follow_up_job_id": self.follow_up_job_id,
            "accuracies": self.accuracies,
        }


def _snapshot_from_orm(row: Evaluation) -> EvalSnapshot:
    return EvalSnapshot(
        evaluation_id=row.id,
        analysis_run_id=row.analysis_run_id,
        engine_fingerprint_id=row.engine_fingerprint_id,
        ply=row.ply,
        search_type=row.search_type,
        escalation_level=row.escalation_level,
        multipv_rank=row.multipv_rank,
        restricted_move_uci=row.restricted_move_uci,
        side_to_move=row.side_to_move,
        played_move_uci=row.played_move_uci,
        best_move_uci=row.best_move_uci,
        score_type=row.score_type,
        raw_score_cp=row.raw_score_cp,
        raw_score_mate=row.raw_score_mate,
        white_score_cp=row.white_score_cp,
        white_score_mate=row.white_score_mate,
        mover_score_cp=row.mover_score_cp,
        mover_score_mate=row.mover_score_mate,
        raw_wdl_win=row.raw_wdl_win,
        raw_wdl_draw=row.raw_wdl_draw,
        raw_wdl_loss=row.raw_wdl_loss,
        white_wdl_win=row.white_wdl_win,
        white_wdl_draw=row.white_wdl_draw,
        white_wdl_loss=row.white_wdl_loss,
        is_lowerbound=row.is_lowerbound,
        is_upperbound=row.is_upperbound,
        is_terminal=row.is_terminal,
        terminal_type=row.terminal_type,
        claimable_draw_flags=row.claimable_draw_flags,
        pv_uci=row.pv_uci,
        pv_san=row.pv_san,
        pv_is_legal=row.pv_is_legal,
        search_profile=row.search_profile,
        requested_nodes=row.requested_nodes,
        nodes_searched=row.nodes_searched,
        depth_reached=row.depth_reached,
        stop_reason=row.stop_reason,
        stop_reason_reliability=row.stop_reason_reliability,
        is_time_capped=row.is_time_capped,
        is_incomplete=row.is_incomplete,
        raw_cp_delta_mover=row.raw_cp_delta_mover,
        raw_wdl_expected_delta_mover=row.raw_wdl_expected_delta_mover,
        is_negative_loss=row.is_negative_loss,
        contradiction_detected=row.contradiction_detected,
    )


def _epd_from_fen(fen: str) -> str:
    parts = fen.split()
    return " ".join(parts[:4]) if len(parts) >= 4 else fen


def classify_ply(
    ctx: PlyContext,
    model: EvaluationModel,
) -> MoveClassificationResult:
    """Pure, deterministic Layer-2 classification of a single ply under `model`."""
    cfg = model.config
    mate_res = evaluate_mate_transition(ctx)

    free = ctx.free_eval
    effective_played = ctx.played_eval
    if effective_played is None and free is not None:
        if free.best_move_uci == ctx.uci or ctx.legal_moves_count == 1:
            effective_played = free

    # Compute raw cross-scale deltas (always preserved UNCHANGED with sign!)
    raw_cp_loss: int | None = None
    if (
        free is not None
        and effective_played is not None
        and free.score_type == "cp"
        and effective_played.score_type == "cp"
        and free.mover_score_cp is not None
        and effective_played.mover_score_cp is not None
    ):
        raw_cp_loss = free.mover_score_cp - effective_played.mover_score_cp

    w_best_mover = eval_to_mover_win_pct(free)
    w_played_mover = eval_to_mover_win_pct(effective_played)
    raw_win_pct_loss: float | None = (
        round(w_best_mover - w_played_mover, 6)
        if w_best_mover is not None and w_played_mover is not None
        else None
    )

    wdl_best = mover_wdl_expected_pp(free)
    wdl_played = mover_wdl_expected_pp(effective_played)
    raw_wdl_loss_pp: float | None = (
        round(wdl_best - wdl_played, 6)
        if wdl_best is not None and wdl_played is not None
        else None
    )

    white_win_before = eval_to_white_win_pct(free)
    white_win_after = eval_to_white_win_pct(effective_played)
    if mate_res.executed_mate:
        white_win_after = 100.0 if ctx.side_to_move == "white" else 0.0
        w_played_mover = 100.0

    # Evaluate model-specific score when transition is CP -> CP
    raw_model_loss: float | None = None
    clamped_model_loss: float | None = None
    mover_score_best: float | None = None
    mover_score_played: float | None = None
    basic_quality: str | None = None
    move_accuracy: float | None = None
    model_missing_reason: str | None = None
    model_rationale = ""

    if mate_res.executed_mate:
        raw_model_loss = 0.0
        clamped_model_loss = 0.0
        mover_score_best = 100.0
        mover_score_played = 100.0
        basic_quality = "best"
        move_accuracy = 100.0
        model_rationale = mate_res.rationale
    elif ctx.legal_moves_count == 1:
        raw_model_loss = 0.0
        clamped_model_loss = 0.0
        mover_score_best = w_best_mover
        mover_score_played = w_best_mover
        basic_quality = "forced"
        move_accuracy = 100.0
        model_rationale = "Only one legal move available (forced)."
    elif mate_res.transition_type == "cp_to_cp" and free is not None and effective_played is not None:
        out = model.evaluate_cp_pair(ctx, free, effective_played)
        raw_model_loss = out.raw_model_loss
        clamped_model_loss = out.clamped_model_loss
        mover_score_best = out.mover_score_best
        mover_score_played = out.mover_score_played
        basic_quality = out.basic_quality
        move_accuracy = out.move_accuracy
        model_missing_reason = out.missing_reason
        model_rationale = out.rationale
    elif mate_res.transition_type not in ("missing", "terminal_loss", "terminal_draw") or (
        mate_res.transition_type == "terminal_draw"
        and mate_res.override_category not in (None, "insufficient_data")
    ):
        # Non-CP mate transition or induced automatic draw: derive transparent loss without synthetic CP!
        if mate_res.transition_type == "terminal_draw" and w_best_mover is not None:
            raw_model_loss = round(w_best_mover - 50.0, 6)
            clamped_model_loss = max(0.0, raw_model_loss)
            mover_score_best = w_best_mover
            mover_score_played = 50.0
            white_win_after = 50.0
        elif cfg.scale_type == "stockfish_wdl" and raw_wdl_loss_pp is not None:
            raw_model_loss = raw_wdl_loss_pp
            clamped_model_loss = max(0.0, raw_wdl_loss_pp)
            mover_score_best = wdl_best
            mover_score_played = wdl_played
        elif raw_win_pct_loss is not None:
            raw_model_loss = raw_win_pct_loss
            clamped_model_loss = max(0.0, raw_win_pct_loss)
            mover_score_best = w_best_mover
            mover_score_played = w_played_mover
        basic_quality = mate_res.override_category or mate_res.min_severity_category or "blunder"
        if mate_res.override_accuracy is not None:
            move_accuracy = mate_res.override_accuracy
        elif clamped_model_loss is not None:
            move_accuracy = round(lichess_move_accuracy(clamped_model_loss), 4)
        else:
            move_accuracy = 0.0 if basic_quality == "blunder" else 50.0
        model_rationale = mate_res.rationale
    else:
        model_rationale = mate_res.rationale

    # Apply Mate-Transition severity floor when applicable
    if basic_quality is not None and mate_res.min_severity_category is not None:
        basic_quality = apply_severity_floor(basic_quality, mate_res.min_severity_category)

    # Quality & uncertainty control (never silently compare incompatible results!)
    quality = assess_ply_quality(
        ctx,
        raw_model_loss=raw_model_loss,
        clamped_model_loss=clamped_model_loss,
        scale_type=cfg.scale_type,
        threshold_boundaries=model.threshold_boundaries(),
        mate_transition=mate_res,
        model_missing_reason=model_missing_reason,
    )

    if quality.quality_status == "insufficient_data":
        basic_quality = "insufficient_data"
        move_accuracy = None
    elif quality.quality_status == "uncertain":
        basic_quality = "uncertain"
    elif basic_quality is None:
        basic_quality = "insufficient_data"
        move_accuracy = None

    # Special Move Detection (strictly separate from basic_quality!)
    clamped_win_loss = max(0.0, raw_win_pct_loss) if raw_win_pct_loss is not None else None
    special = detect_special_moves(
        ctx,
        basic_quality=basic_quality,
        clamped_win_pct_loss=clamped_win_loss,
        mover_win_pct_before=w_best_mover,
        mover_win_pct_after=w_played_mover,
        mate_transition=mate_res,
        quality_assessment=quality,
    )

    is_negative = (
        (raw_cp_loss is not None and raw_cp_loss < 0)
        or (raw_win_pct_loss is not None and raw_win_pct_loss < 0.0)
        or (raw_wdl_loss_pp is not None and raw_wdl_loss_pp < 0.0)
        or (raw_model_loss is not None and raw_model_loss < 0.0)
    )

    explanation_parts = [f"[{cfg.model_id}] ply {ctx.ply} ({ctx.side_to_move} {ctx.san}): {basic_quality}."]
    if model_rationale:
        explanation_parts.append(model_rationale)
    if quality.reasons:
        explanation_parts.append(f"Quality flags: {', '.join(quality.reasons)}.")
    active_specials = special.active_flags()
    if active_specials:
        explanation_parts.append(f"Special features: {', '.join(active_specials)}.")

    return MoveClassificationResult(
        game_id=ctx.game_id,
        move_id=ctx.move_id,
        ply=ctx.ply,
        side_to_move=ctx.side_to_move,
        model_name=cfg.model_name,
        model_version=cfg.model_version,
        config_fingerprint=cfg.config_fingerprint,
        basic_quality=basic_quality,
        quality_status=quality.quality_status,
        raw_cp_loss=raw_cp_loss,
        raw_win_pct_loss=raw_win_pct_loss,
        raw_wdl_loss_pp=raw_wdl_loss_pp,
        raw_model_loss=raw_model_loss,
        clamped_model_loss=clamped_model_loss,
        is_negative_loss=is_negative,
        mover_score_best=mover_score_best,
        mover_score_played=mover_score_played,
        white_win_pct_before=round(white_win_before, 4) if white_win_before is not None else None,
        white_win_pct_after=round(white_win_after, 4) if white_win_after is not None else None,
        move_accuracy=move_accuracy,
        mate_transition=mate_res,
        quality_assessment=quality,
        special_moves=special,
        used_evaluation_ids=ctx.used_evaluation_ids,
        explanation=" ".join(explanation_parts),
    )


def _select_ply_evaluations(
    ply_evals: Sequence[EvalSnapshot],
) -> tuple[EvalSnapshot | None, EvalSnapshot | None, tuple[EvalSnapshot, ...], EvalSnapshot | None, EvalSnapshot | None]:
    """Select the highest escalation level's free/played/MultiPV snapshots plus level-0 baseline."""
    if not ply_evals:
        return None, None, (), None, None

    free_types = ("root_free", "adaptive_root_free", "terminal")
    played_types = ("root_played_restricted", "adaptive_root_played")

    free_candidates = [e for e in ply_evals if e.search_type in free_types and e.multipv_rank == 1]
    if not free_candidates:
        return None, None, (), None, None

    max_free_level = max(e.escalation_level for e in free_candidates)
    best_free = next(
        e for e in free_candidates if e.escalation_level == max_free_level
    )
    baseline_free = next(
        (e for e in free_candidates if e.escalation_level == 0),
        None,
    )

    multipv_at_level = tuple(
        sorted(
            [
                e
                for e in ply_evals
                if e.search_type in free_types and e.escalation_level == max_free_level
            ],
            key=lambda e: e.multipv_rank,
        )
    )

    played_candidates = [
        e for e in ply_evals if e.search_type in played_types and e.multipv_rank == 1
    ]
    # Prefer restricted search at the SAME escalation level as best_free; fall back to highest available
    best_played = next(
        (e for e in played_candidates if e.escalation_level == max_free_level),
        None,
    )
    if best_played is None and played_candidates:
        max_played_level = max(e.escalation_level for e in played_candidates)
        best_played = next(
            e for e in played_candidates if e.escalation_level == max_played_level
        )
    baseline_played = next(
        (e for e in played_candidates if e.escalation_level == 0),
        None,
    )

    return best_free, best_played, multipv_at_level, baseline_free, baseline_played


def _resolve_analysis_run(
    session: Session,
    game_id: int,
    analysis_run_id: int | None,
) -> AnalysisRun:
    if analysis_run_id is not None:
        run = session.get(AnalysisRun, analysis_run_id)
        if run is None or run.game_id != game_id:
            raise ValueError(
                f"AnalysisRun id={analysis_run_id} not found for game_id={game_id}"
            )
        return run

    preferred = session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.game_id == game_id, AnalysisRun.is_preferred.is_(True))
        .order_by(AnalysisRun.id.desc())
    )
    if preferred is not None:
        return preferred

    latest = session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.game_id == game_id)
        .order_by(AnalysisRun.id.desc())
    )
    if latest is None:
        raise ValueError(f"Game id={game_id} has no stored Layer-1 AnalysisRun")
    return latest


def classify_game(
    db_engine: Engine,
    game_id: int,
    *,
    model_name: str = "model_d_hybrid",
    model_override: EvaluationModel | None = None,
    analysis_run_id: int | None = None,
    accuracy_policy: AccuracyPolicy | None = None,
    opening_book_epds: Collection[str] | None = None,
    enqueue_follow_up: bool = False,
) -> ClassificationRunSummary:
    """Classify a single already-analyzed game using stored Layer-1 engine data only."""
    model = model_override or get_evaluation_model(model_name)
    cfg = model.config
    policy = accuracy_policy or AccuracyPolicy()

    with Session(db_engine) as session:
        game = session.get(Game, game_id)
        if game is None:
            raise ValueError(f"Game id={game_id} not found")
        run = _resolve_analysis_run(session, game_id, analysis_run_id)

        # Idempotent check: reuse existing ClassificationRun for identical (run, model, version, config)
        existing = session.scalar(
            select(ClassificationRun).where(
                ClassificationRun.analysis_run_id == run.id,
                ClassificationRun.model_name == cfg.model_name,
                ClassificationRun.model_version == cfg.model_version,
                ClassificationRun.config_fingerprint == cfg.config_fingerprint,
            )
        )
        if existing is not None:
            existing_accs = list(
                session.scalars(
                    select(GameAccuracy)
                    .where(GameAccuracy.classification_run_id == existing.id)
                    .order_by(GameAccuracy.side.asc(), GameAccuracy.aggregation_method.asc())
                )
            )
            return ClassificationRunSummary(
                classification_run_id=existing.id,
                game_id=existing.game_id,
                analysis_run_id=existing.analysis_run_id,
                model_name=existing.model_name,
                model_version=existing.model_version,
                config_fingerprint=existing.config_fingerprint,
                status=existing.status,
                is_complete_game=existing.is_complete_game,
                total_game_plies=existing.total_game_plies,
                classified_plies=existing.classified_plies,
                ok_plies=existing.ok_plies,
                uncertain_plies=existing.uncertain_plies,
                insufficient_plies=existing.insufficient_plies,
                coverage_pct=existing.coverage_pct,
                reused_existing=True,
                follow_up_job_id=None,
                accuracies=[_game_accuracy_orm_to_dict(a) for a in existing_accs],
            )

        moves = list(
            session.scalars(
                select(Move).where(Move.game_id == game_id).order_by(Move.ply.asc())
            )
        )
        eval_rows = list(
            session.scalars(
                select(Evaluation)
                .where(Evaluation.analysis_run_id == run.id)
                .order_by(Evaluation.ply.asc(), Evaluation.escalation_level.asc(), Evaluation.multipv_rank.asc())
            )
        )
        run_id = run.id
        run_engine_fp_id = run.engine_fingerprint_id
        run_complete = (
            run.status == "completed"
            and run.plies_completed == run.total_plies_target
            and run.total_plies_target > 0
        )
        total_game_plies = max(game.ply_count, len(moves))

    evals_by_ply: dict[int, list[EvalSnapshot]] = {}
    for er in eval_rows:
        evals_by_ply.setdefault(er.ply, []).append(_snapshot_from_orm(er))

    book_set = set(opening_book_epds) if opening_book_epds is not None else None
    results: list[MoveClassificationResult] = []
    prev_loss_pp: float | None = None
    prev_was_book = False

    for mv in moves:
        ply_snaps = evals_by_ply.get(mv.ply, [])
        best_free, best_played, multipv_snaps, base_free, base_played = _select_ply_evaluations(
            ply_snaps
        )
        epd_after = _epd_from_fen(mv.fen_after)
        in_book: bool | None = (epd_after in book_set) if book_set is not None else None

        ctx = PlyContext(
            game_id=game_id,
            move_id=mv.id,
            ply=mv.ply,
            fullmove_number=mv.fullmove_number,
            side_to_move=mv.side_to_move,
            san=mv.san,
            uci=mv.uci,
            fen_before=mv.fen_before,
            fen_after=mv.fen_after,
            epd_before=mv.epd_before,
            epd_after=epd_after,
            legal_moves_count=mv.legal_moves_count,
            is_capture=mv.is_capture,
            is_check=mv.is_check,
            is_checkmate=mv.is_checkmate,
            is_castling=mv.is_castling,
            is_en_passant=mv.is_en_passant,
            promotion_piece=mv.promotion_piece,
            free_eval=best_free,
            played_eval=best_played,
            multipv_evals=multipv_snaps,
            baseline_free_eval=base_free,
            baseline_played_eval=base_played,
            prev_ply_opponent_loss_pp=prev_loss_pp,
            prev_ply_was_book=prev_was_book,
            is_in_opening_book=in_book,
        )
        res = classify_ply(ctx, model)
        results.append(res)

        prev_loss_pp = (
            max(0.0, res.raw_win_pct_loss) if res.raw_win_pct_loss is not None else None
        )
        prev_was_book = res.special_moves.book_move

    acc_summaries = aggregate_game_accuracies(
        results,
        total_game_plies=total_game_plies,
        analysis_run_complete=run_complete,
        policy=policy,
    )

    ok_plies = sum(1 for r in results if r.quality_status == "ok")
    uncertain_plies = sum(1 for r in results if r.quality_status == "uncertain")
    insufficient_plies = sum(1 for r in results if r.quality_status == "insufficient_data")
    coverage_pct = (
        round(100.0 * (len(results) - insufficient_plies) / float(total_game_plies), 2)
        if total_game_plies > 0
        else 0.0
    )
    is_complete_game = bool(
        run_complete and total_game_plies > 0 and len(results) == total_game_plies and insufficient_plies == 0
    )
    if insufficient_plies == len(results):
        run_status = "insufficient_data"
    elif is_complete_game:
        run_status = "completed"
    else:
        run_status = "partial"

    # Persist atomically without touching any Layer-1 rows
    with begin_immediate(db_engine) as session:
        crun = ClassificationRun(
            game_id=game_id,
            analysis_run_id=run_id,
            engine_fingerprint_id=run_engine_fp_id,
            model_name=cfg.model_name,
            model_version=cfg.model_version,
            scale_type=cfg.scale_type,
            config_fingerprint=cfg.config_fingerprint,
            config_json=json.dumps(cfg.config_dict(), sort_keys=True, ensure_ascii=False),
            mate_matrix_version=MATE_MATRIX_VERSION,
            accuracy_policy_json=json.dumps(policy.to_dict(), sort_keys=True, ensure_ascii=False),
            status=run_status,
            is_complete_game=is_complete_game,
            total_game_plies=total_game_plies,
            classified_plies=len(results),
            ok_plies=ok_plies,
            uncertain_plies=uncertain_plies,
            insufficient_plies=insufficient_plies,
            coverage_pct=coverage_pct,
            created_at_utc=utc_now_iso(),
        )
        session.add(crun)
        session.flush()
        crun_id = crun.id

        for r in results:
            # Resolve primary free/played evaluation ids from ply snapshots
            ply_snaps = evals_by_ply.get(r.ply, [])
            p_free, p_played, _, _, _ = _select_ply_evaluations(ply_snaps)
            session.add(
                MoveClassification(
                    classification_run_id=crun_id,
                    game_id=r.game_id,
                    move_id=r.move_id,
                    ply=r.ply,
                    side_to_move=r.side_to_move,
                    model_name=r.model_name,
                    model_version=r.model_version,
                    config_fingerprint=r.config_fingerprint,
                    primary_free_evaluation_id=p_free.evaluation_id if p_free else None,
                    primary_played_evaluation_id=p_played.evaluation_id if p_played else None,
                    used_evaluation_ids_json=json.dumps(list(r.used_evaluation_ids)),
                    basic_quality=r.basic_quality,
                    quality_status=r.quality_status,
                    uncertainty_reasons_json=json.dumps(list(r.quality_assessment.reasons)),
                    is_near_threshold=r.quality_assessment.is_near_threshold,
                    near_threshold_margin=r.quality_assessment.near_threshold_margin,
                    follow_up_recommended=r.quality_assessment.follow_up_recommended,
                    raw_cp_loss=r.raw_cp_loss,
                    raw_win_pct_loss=r.raw_win_pct_loss,
                    raw_wdl_loss_pp=r.raw_wdl_loss_pp,
                    raw_model_loss=r.raw_model_loss,
                    clamped_model_loss=r.clamped_model_loss,
                    is_negative_loss=r.is_negative_loss,
                    mover_score_best=r.mover_score_best,
                    mover_score_played=r.mover_score_played,
                    white_win_pct_before=r.white_win_pct_before,
                    white_win_pct_after=r.white_win_pct_after,
                    move_accuracy=r.move_accuracy,
                    mate_transition_type=r.mate_transition.transition_type,
                    mate_transition_rationale=r.mate_transition.rationale,
                    is_brilliant_candidate=r.special_moves.brilliant_candidate,
                    is_great_candidate=r.special_moves.great_candidate,
                    is_sacrifice=r.special_moves.sacrifice,
                    is_only_good_move=r.special_moves.only_good_move,
                    is_only_legal_move=r.special_moves.only_legal_move,
                    is_missed_win=r.special_moves.missed_win,
                    is_missed_mate=r.special_moves.missed_mate,
                    is_allows_mate=r.special_moves.allows_mate,
                    is_book_move=r.special_moves.book_move,
                    is_uncertain_flag=r.special_moves.uncertain,
                    special_moves_json=json.dumps(
                        r.special_moves.to_dict(), sort_keys=True, ensure_ascii=False
                    ),
                    explanation=r.explanation,
                )
            )

        for acc in acc_summaries:
            session.add(
                GameAccuracy(
                    classification_run_id=crun_id,
                    game_id=game_id,
                    side=acc.side,
                    aggregation_method=acc.aggregation_method,
                    accuracy_value=acc.accuracy_value,
                    total_player_plies=acc.total_player_plies,
                    evaluable_plies=acc.evaluable_plies,
                    included_plies=acc.included_plies,
                    excluded_forced_plies=acc.excluded_forced_plies,
                    excluded_book_plies=acc.excluded_book_plies,
                    excluded_uncertain_plies=acc.excluded_uncertain_plies,
                    excluded_insufficient_plies=acc.excluded_insufficient_plies,
                    mate_plies=acc.mate_plies,
                    coverage_pct=acc.coverage_pct,
                    is_complete_game=acc.is_complete_game,
                    meets_min_moves=acc.meets_min_moves,
                    exclusion_policy_json=json.dumps(
                        acc.exclusion_policy, sort_keys=True, ensure_ascii=False
                    ),
                )
            )

    follow_up_job_id: int | None = None
    if enqueue_follow_up and any(r.quality_assessment.follow_up_recommended for r in results):
        follow_up_job_id, _ = enqueue_analysis_job(
            db_engine,
            game_id,
            profile_name="deep",
            priority=50,
            paired_root_enabled=True,
            adaptive_enabled=True,
        )

    return ClassificationRunSummary(
        classification_run_id=crun_id,
        game_id=game_id,
        analysis_run_id=run_id,
        model_name=cfg.model_name,
        model_version=cfg.model_version,
        config_fingerprint=cfg.config_fingerprint,
        status=run_status,
        is_complete_game=is_complete_game,
        total_game_plies=total_game_plies,
        classified_plies=len(results),
        ok_plies=ok_plies,
        uncertain_plies=uncertain_plies,
        insufficient_plies=insufficient_plies,
        coverage_pct=coverage_pct,
        reused_existing=False,
        follow_up_job_id=follow_up_job_id,
        accuracies=[_player_accuracy_to_dict(a) for a in acc_summaries],
    )


def _player_accuracy_to_dict(a: PlayerAccuracySummary) -> dict[str, Any]:
    return {
        "side": a.side,
        "aggregation_method": a.aggregation_method,
        "accuracy_value": a.accuracy_value,
        "total_player_plies": a.total_player_plies,
        "evaluable_plies": a.evaluable_plies,
        "included_plies": a.included_plies,
        "excluded_forced_plies": a.excluded_forced_plies,
        "excluded_book_plies": a.excluded_book_plies,
        "excluded_uncertain_plies": a.excluded_uncertain_plies,
        "excluded_insufficient_plies": a.excluded_insufficient_plies,
        "mate_plies": a.mate_plies,
        "coverage_pct": a.coverage_pct,
        "is_complete_game": a.is_complete_game,
        "meets_min_moves": a.meets_min_moves,
    }


def _game_accuracy_orm_to_dict(a: GameAccuracy) -> dict[str, Any]:
    return {
        "side": a.side,
        "aggregation_method": a.aggregation_method,
        "accuracy_value": a.accuracy_value,
        "total_player_plies": a.total_player_plies,
        "evaluable_plies": a.evaluable_plies,
        "included_plies": a.included_plies,
        "excluded_forced_plies": a.excluded_forced_plies,
        "excluded_book_plies": a.excluded_book_plies,
        "excluded_uncertain_plies": a.excluded_uncertain_plies,
        "excluded_insufficient_plies": a.excluded_insufficient_plies,
        "mate_plies": a.mate_plies,
        "coverage_pct": a.coverage_pct,
        "is_complete_game": a.is_complete_game,
        "meets_min_moves": a.meets_min_moves,
    }


def classify_analyzed_games(
    db_engine: Engine,
    *,
    model_names: Sequence[str] = ("model_d_hybrid",),
    game_ids: Sequence[int] | None = None,
    limit: int | None = None,
    enqueue_follow_up: bool = False,
) -> list[ClassificationRunSummary]:
    """Classify multiple already-analyzed games across one or more models."""
    with Session(db_engine) as session:
        if game_ids is not None:
            target_ids = list(dict.fromkeys(int(g) for g in game_ids))
        else:
            stmt = (
                select(AnalysisRun.game_id)
                .where(AnalysisRun.status == "completed")
                .distinct()
                .order_by(AnalysisRun.game_id.asc())
            )
            if limit is not None:
                stmt = stmt.limit(limit)
            target_ids = list(session.scalars(stmt))

    summaries: list[ClassificationRunSummary] = []
    for gid in target_ids:
        for mname in model_names:
            summaries.append(
                classify_game(
                    db_engine,
                    gid,
                    model_name=mname,
                    enqueue_follow_up=enqueue_follow_up,
                )
            )
    return summaries


def compare_models_for_game(
    db_engine: Engine,
    game_id: int,
    *,
    model_names: Sequence[str] = (
        "model_a_cpl",
        "model_b_lichess",
        "model_c_wdl",
        "model_d_hybrid",
    ),
    analysis_run_id: int | None = None,
) -> dict[str, Any]:
    """Classify (idempotently) and compare multiple models on the exact same game & AnalysisRun."""
    runs: dict[str, ClassificationRunSummary] = {}
    for mname in model_names:
        runs[mname] = classify_game(
            db_engine,
            game_id,
            model_name=mname,
            analysis_run_id=analysis_run_id,
        )

    with Session(db_engine) as session:
        game = session.get(Game, game_id)
        if game is None:
            raise ValueError(f"Game id={game_id} not found")
        moves = {
            m.ply: m
            for m in session.scalars(select(Move).where(Move.game_id == game_id))
        }
        per_model_rows: dict[str, dict[int, MoveClassification]] = {}
        category_counts: dict[str, dict[str, int]] = {}
        for mname, summ in runs.items():
            rows = list(
                session.scalars(
                    select(MoveClassification)
                    .where(MoveClassification.classification_run_id == summ.classification_run_id)
                    .order_by(MoveClassification.ply.asc())
                )
            )
            per_model_rows[mname] = {r.ply: r for r in rows}
            counts: dict[str, int] = {}
            for r in rows:
                counts[r.basic_quality] = counts.get(r.basic_quality, 0) + 1
            category_counts[mname] = counts

        disagreements: list[dict[str, Any]] = []
        all_plies = sorted(moves.keys())
        for ply in all_plies:
            cats = {
                mname: per_model_rows[mname][ply].basic_quality
                for mname in model_names
                if ply in per_model_rows[mname]
            }
            if len(set(cats.values())) > 1:
                mv = moves[ply]
                disagreements.append(
                    {
                        "ply": ply,
                        "side": mv.side_to_move,
                        "san": mv.san,
                        "categories": cats,
                        "raw_cp_loss": next(
                            (per_model_rows[m][ply].raw_cp_loss for m in model_names if ply in per_model_rows[m]),
                            None,
                        ),
                        "raw_win_pct_loss": next(
                            (per_model_rows[m][ply].raw_win_pct_loss for m in model_names if ply in per_model_rows[m]),
                            None,
                        ),
                        "raw_wdl_loss_pp": next(
                            (per_model_rows[m][ply].raw_wdl_loss_pp for m in model_names if ply in per_model_rows[m]),
                            None,
                        ),
                    }
                )

        chesscom_ref = (
            {
                "white": game.chesscom_accuracy_white,
                "black": game.chesscom_accuracy_black,
            }
            if game.chesscom_accuracy_white is not None or game.chesscom_accuracy_black is not None
            else None
        )

    return {
        "game_id": game_id,
        "time_class": game.time_class,
        "ply_count": game.ply_count,
        "chesscom_accuracy_reference": chesscom_ref,
        "models": {
            mname: {
                "classification_run_id": summ.classification_run_id,
                "analysis_run_id": summ.analysis_run_id,
                "status": summ.status,
                "is_complete_game": summ.is_complete_game,
                "coverage_pct": summ.coverage_pct,
                "uncertain_plies": summ.uncertain_plies,
                "insufficient_plies": summ.insufficient_plies,
                "category_counts": category_counts[mname],
                "accuracies": summ.accuracies,
            }
            for mname, summ in runs.items()
        },
        "disagreement_count": len(disagreements),
        "disagreements": disagreements,
    }


def explain_move_classification(
    db_engine: Engine,
    game_id: int,
    ply: int,
    *,
    model_name: str = "model_d_hybrid",
    classification_run_id: int | None = None,
) -> dict[str, Any]:
    """Return a structured, evidence-backed explanation for a single classified move."""
    with Session(db_engine) as session:
        if classification_run_id is not None:
            crun = session.get(ClassificationRun, classification_run_id)
        else:
            crun = session.scalar(
                select(ClassificationRun)
                .where(
                    ClassificationRun.game_id == game_id,
                    ClassificationRun.model_name == model_name,
                )
                .order_by(ClassificationRun.id.desc())
            )
        if crun is None:
            raise ValueError(
                f"No ClassificationRun found for game_id={game_id}, model={model_name!r}"
            )
        mc = session.scalar(
            select(MoveClassification).where(
                MoveClassification.classification_run_id == crun.id,
                MoveClassification.ply == ply,
            )
        )
        if mc is None:
            raise ValueError(
                f"No MoveClassification found for classification_run_id={crun.id}, ply={ply}"
            )
        mv = session.get(Move, mc.move_id)
        return {
            "classification_run_id": crun.id,
            "analysis_run_id": crun.analysis_run_id,
            "game_id": game_id,
            "ply": ply,
            "side_to_move": mc.side_to_move,
            "san": mv.san if mv else None,
            "uci": mv.uci if mv else None,
            "model": f"{mc.model_name}@{mc.model_version}",
            "config_fingerprint": mc.config_fingerprint,
            "basic_quality": mc.basic_quality,
            "quality_status": mc.quality_status,
            "uncertainty_reasons": json.loads(mc.uncertainty_reasons_json),
            "is_near_threshold": mc.is_near_threshold,
            "near_threshold_margin": mc.near_threshold_margin,
            "follow_up_recommended": mc.follow_up_recommended,
            "raw_cp_loss": mc.raw_cp_loss,
            "raw_win_pct_loss": mc.raw_win_pct_loss,
            "raw_wdl_loss_pp": mc.raw_wdl_loss_pp,
            "raw_model_loss": mc.raw_model_loss,
            "clamped_model_loss": mc.clamped_model_loss,
            "is_negative_loss": mc.is_negative_loss,
            "move_accuracy": mc.move_accuracy,
            "mate_transition_type": mc.mate_transition_type,
            "mate_transition_rationale": mc.mate_transition_rationale,
            "special_moves": json.loads(mc.special_moves_json),
            "used_evaluation_ids": json.loads(mc.used_evaluation_ids_json),
            "explanation": mc.explanation,
        }


def list_uncertain_or_missing(
    db_engine: Engine,
    *,
    game_id: int | None = None,
    model_name: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List all classified plies flagged as `uncertain` or `insufficient_data`."""
    with Session(db_engine) as session:
        stmt = (
            select(MoveClassification, Move)
            .join(Move, Move.id == MoveClassification.move_id)
            .where(MoveClassification.quality_status.in_(("uncertain", "insufficient_data")))
            .order_by(MoveClassification.game_id.asc(), MoveClassification.ply.asc())
            .limit(limit)
        )
        if game_id is not None:
            stmt = stmt.where(MoveClassification.game_id == game_id)
        if model_name is not None:
            stmt = stmt.where(MoveClassification.model_name == model_name)

        rows = session.execute(stmt).all()
        return [
            {
                "classification_run_id": mc.classification_run_id,
                "game_id": mc.game_id,
                "ply": mc.ply,
                "san": mv.san,
                "side_to_move": mc.side_to_move,
                "model": f"{mc.model_name}@{mc.model_version}",
                "basic_quality": mc.basic_quality,
                "quality_status": mc.quality_status,
                "uncertainty_reasons": json.loads(mc.uncertainty_reasons_json),
                "raw_cp_loss": mc.raw_cp_loss,
                "raw_model_loss": mc.raw_model_loss,
                "follow_up_recommended": mc.follow_up_recommended,
            }
            for mc, mv in rows
        ]
