"""Versioned Phase-4 Benchmark Runner (3 Validation Layers + Curated Fixtures + Calibration).

Layer A — Engine Quality:
  Compares `quick` (100k), `standard` (500k), `deep` (2M) against a pre-defined stratified
  sample of `validation` (10M nodes) positions — explicitly including quiet/unremarkable moves
  so False Negatives are never hidden.

Layer B — Move Classification:
  Evaluates all registered models (`model_a_cpl`, `model_b_lichess`, `model_c_wdl`,
  `model_d_hybrid`, `model_d_hybrid_lichess15`, plus any candidate/production model)
  against:
    1. Independent curated board-verified positions (`benchmarks/fixtures/curated_positions_v1.json`)
    2. Deeper reference evaluations (non-circular cross-depth comparison)

Layer C — Game-Level Accuracy:
  Compares `arithmetic`, `harmonic`, `lichess_volatility`, `chesslab_experimental` and
  harmonic-floor sweeps (`1.0`, `5.0`, `10.0`) against available Chess.com reference accuracies
  (explicitly separated by mode & split, without overfitting).
"""

from __future__ import annotations

import json
import random
import resource
import statistics
import time
from pathlib import Path
from typing import Any, Sequence

import chess
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from chesslab.benchmark.metrics import (
    MoveEvalPair,
    bootstrap_game_level_ci,
    compute_accuracy_error_metrics,
    compute_classification_metrics,
    game_phase_for_ply,
)
from chesslab.config.settings import Settings
from chesslab.db.models import AnalysisRun, Evaluation, Game, Move
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig, get_search_profile
from chesslab.engine.uci_engine import StockfishEngine
from chesslab.evaluation.accuracy import AccuracyPolicy, aggregate_game_accuracies
from chesslab.evaluation.classifier import classify_game, classify_ply, _epd_from_fen
from chesslab.evaluation.models import EvaluationModel, get_evaluation_model
from chesslab.evaluation.types import EvalSnapshot, PlyContext
from chesslab.jobs.queue import enqueue_analysis_job
from chesslab.jobs.worker import AnalysisWorkerPool


def evaluate_curated_fixtures(
    fixture_path: Path,
    model: EvaluationModel,
) -> dict[str, Any]:
    """Run deterministic non-circular validation on independently annotated curated positions."""
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    cases = data.get("cases", [])

    passed = 0
    failed_cases: list[dict[str, Any]] = []
    by_group: dict[str, dict[str, int]] = {}
    brilliant_tp = brilliant_fp = brilliant_fn = 0
    mate_total = mate_passed = 0

    for idx, case in enumerate(cases, start=1):
        grp = str(case.get("group", "other"))
        by_group.setdefault(grp, {"total": 0, "passed": 0})
        by_group[grp]["total"] += 1

        board = chess.Board(case["fen_before"])
        move = chess.Move.from_uci(case["played_uci"])
        assert move in board.legal_moves, f"Curated case {case['id']} has illegal move {case['played_uci']}"
        side = "white" if board.turn == chess.WHITE else "black"
        san = board.san(move)
        legal_cnt = board.legal_moves.count()
        epd_before = " ".join(board.fen().split()[:4])
        is_cap = board.is_capture(move)
        is_ep = board.is_en_passant(move)
        is_castle = board.is_castling(move)
        board.push(move)
        fen_after = board.fen()
        epd_after = " ".join(fen_after.split()[:4])

        def _snap(spec: dict[str, Any] | None, *, eid: int, stype: str, rank: int = 1) -> EvalSnapshot | None:
            if spec is None:
                return None
            mcp = spec.get("mover_cp")
            mmate = spec.get("mover_mate")
            wcp = (mcp if side == "white" else -mcp) if mcp is not None else None
            wmate = (mmate if side == "white" else -mmate) if mmate is not None else None
            wdl = spec.get("raw_wdl")
            if wdl is not None:
                rw, rd, rl = int(wdl[0]), int(wdl[1]), int(wdl[2])
                ww, wd, wl = (rw, rd, rl) if side == "white" else (rl, rd, rw)
            else:
                rw = rd = rl = ww = wd = wl = None
            return EvalSnapshot(
                evaluation_id=eid,
                analysis_run_id=1,
                engine_fingerprint_id=1,
                ply=idx,
                search_type=stype,
                escalation_level=0,
                multipv_rank=rank,
                restricted_move_uci=case["played_uci"] if "restricted" in stype else None,
                side_to_move=side,
                played_move_uci=case["played_uci"],
                best_move_uci=spec.get("best_move_uci"),
                score_type=spec["score_type"],
                raw_score_cp=mcp,
                raw_score_mate=mmate,
                white_score_cp=wcp,
                white_score_mate=wmate,
                mover_score_cp=mcp,
                mover_score_mate=mmate,
                raw_wdl_win=rw,
                raw_wdl_draw=rd,
                raw_wdl_loss=rl,
                white_wdl_win=ww,
                white_wdl_draw=wd,
                white_wdl_loss=wl,
                is_lowerbound=False,
                is_upperbound=False,
                is_terminal=False,
                terminal_type=None,
                claimable_draw_flags=None,
                pv_uci=spec.get("pv_uci"),
                pv_san=None,
                pv_is_legal=True,
                search_profile="validation",
                requested_nodes=10_000_000,
                nodes_searched=10_000_000,
                depth_reached=28,
                stop_reason="nodes_limit",
                stop_reason_reliability="exact",
                is_time_capped=False,
                is_incomplete=False,
                raw_cp_delta_mover=None,
                raw_wdl_expected_delta_mover=None,
                is_negative_loss=False,
                contradiction_detected=False,
            )

        free_ev = _snap(case.get("free_eval"), eid=idx * 10 + 1, stype="root_free", rank=1)
        played_ev = _snap(case.get("played_eval"), eid=idx * 10 + 2, stype="root_played_restricted", rank=1)
        mpv2_ev = _snap(case.get("multipv2_eval"), eid=idx * 10 + 3, stype="root_free", rank=2)
        mpv_tuple = tuple(e for e in (free_ev, mpv2_ev) if e is not None)

        ctx = PlyContext(
            game_id=0,
            move_id=idx,
            ply=idx,
            fullmove_number=1,
            side_to_move=side,
            san=san,
            uci=case["played_uci"],
            fen_before=case["fen_before"],
            fen_after=fen_after,
            epd_before=epd_before,
            epd_after=epd_after,
            legal_moves_count=legal_cnt,
            is_capture=is_cap,
            is_check=board.is_check(),
            is_checkmate=board.is_checkmate(),
            is_castling=is_castle,
            is_en_passant=is_ep,
            promotion_piece=chess.piece_symbol(move.promotion) if move.promotion else None,
            free_eval=free_ev,
            played_eval=played_ev,
            multipv_evals=mpv_tuple,
            prev_ply_opponent_loss_pp=case.get("prev_opp_loss_pp"),
            prev_ply_was_book=bool(case.get("prev_was_book", False)),
            is_in_opening_book=case.get("in_book"),
        )
        res = classify_ply(ctx, model)

        exp_cat = case["expected_basic_quality"]
        exp_flags = case.get("expected_flags", {})
        cat_ok = res.basic_quality == exp_cat
        flags_ok = all(
            getattr(res.special_moves, fname) == fval
            for fname, fval in exp_flags.items()
        )
        ok = cat_ok and flags_ok
        if ok:
            passed += 1
            by_group[grp]["passed"] += 1
        else:
            failed_cases.append(
                {
                    "id": case["id"],
                    "expected_basic_quality": exp_cat,
                    "actual_basic_quality": res.basic_quality,
                    "expected_flags": exp_flags,
                    "actual_flags": res.special_moves.to_dict()["flags"],
                }
            )

        if grp == "mate":
            mate_total += 1
            if ok:
                mate_passed += 1
        if "brilliant_candidate" in exp_flags:
            exp_b = bool(exp_flags["brilliant_candidate"])
            act_b = res.special_moves.brilliant_candidate
            if exp_b and act_b:
                brilliant_tp += 1
            elif not exp_b and act_b:
                brilliant_fp += 1
            elif exp_b and not act_b:
                brilliant_fn += 1

    brilliant_prec = (
        round(brilliant_tp / float(brilliant_tp + brilliant_fp), 4)
        if (brilliant_tp + brilliant_fp) > 0
        else None
    )
    return {
        "fixture_version": data.get("fixture_version"),
        "model_id": model.config.model_id,
        "total_cases": len(cases),
        "passed_cases": passed,
        "pass_rate_pct": round(100.0 * passed / float(len(cases)), 2) if cases else 0.0,
        "mate_cases_passed": f"{mate_passed}/{mate_total}",
        "mate_pass_rate_pct": round(100.0 * mate_passed / float(mate_total), 2) if mate_total else 0.0,
        "brilliant_precision": brilliant_prec,
        "brilliant_tp_fp_fn": [brilliant_tp, brilliant_fp, brilliant_fn],
        "by_group": by_group,
        "failed_cases": failed_cases,
    }


def ensure_games_analyzed_resumable(
    db_engine: Engine,
    settings: Settings,
    game_ids: Sequence[int],
    *,
    profile_name: str = "standard",
    num_workers: int = 4,
    adaptive_enabled: bool = True,
    max_wall_seconds: float | None = None,
) -> dict[str, Any]:
    """Ensure every game in `game_ids` has a completed AnalysisRun for `profile_name`.

    Resumable: skips games that already have a completed run for `(game_id, profile_name)`
    and runs missing ones via the persistent SQLite job worker pool.
    """
    t0 = time.monotonic()
    already_done: dict[int, int] = {}
    missing: list[int] = []

    with Session(db_engine) as session:
        for gid in game_ids:
            existing = session.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.game_id == gid,
                    AnalysisRun.search_profile == profile_name,
                    AnalysisRun.status == "completed",
                )
                .order_by(AnalysisRun.id.desc())
            )
            if existing is not None:
                already_done[gid] = existing.id
            else:
                missing.append(gid)

    enqueued = 0
    if missing:
        for gid in missing:
            enqueue_analysis_job(
                db_engine,
                gid,
                profile_name=profile_name,
                priority=50,
                paired_root_enabled=True,
                reset_strategy=settings.stockfish_reset_strategy,
                adaptive_enabled=adaptive_enabled,
                use_cache=True,
            )
            enqueued += 1

        pool = AnalysisWorkerPool(
            db_engine,
            settings,
            num_workers=num_workers,
            poll_interval_seconds=0.1,
        )
        pool.run(run_once=True)

    # Collect final run IDs and resource stats
    run_ids: dict[int, int] = dict(already_done)
    total_plies = 0
    total_evals = 0
    total_cache_hits = 0
    total_escalations = 0
    total_time_capped = 0

    with Session(db_engine) as session:
        for gid in game_ids:
            run = session.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.game_id == gid,
                    AnalysisRun.search_profile == profile_name,
                    AnalysisRun.status == "completed",
                )
                .order_by(AnalysisRun.id.desc())
            )
            if run is not None:
                run_ids[gid] = run.id
                total_plies += run.plies_completed
                total_cache_hits += run.cache_hits_count
                total_escalations += run.escalations_count
                total_time_capped += run.time_capped_count
                total_evals += len(
                    list(
                        session.scalars(
                            select(Evaluation.id).where(Evaluation.analysis_run_id == run.id)
                        )
                    )
                )

    wall_s = round(time.monotonic() - t0, 2)
    peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024), 1)
    return {
        "profile_name": profile_name,
        "requested_games": len(game_ids),
        "already_completed": len(already_done),
        "newly_enqueued": enqueued,
        "completed_games": len(run_ids),
        "run_ids_by_game": run_ids,
        "total_plies": total_plies,
        "total_evaluations": total_evals,
        "cache_hits": total_cache_hits,
        "escalations": total_escalations,
        "time_capped": total_time_capped,
        "wall_seconds": wall_s,
        "peak_rss_mb": peak_rss_mb,
    }


def run_stratified_validation_oracle(
    db_engine: Engine,
    settings: Settings,
    run_ids_by_game: dict[int, int],
    *,
    sample_quiet: int = 12,
    sample_moderate: int = 8,
    sample_critical: int = 10,
    seed: int = 20261212,
) -> dict[str, Any]:
    """Run a stratified 10M-node Validation Oracle sample (explicitly including quiet moves!).

    Compares `quick` (100k), `standard` (500k), and `deep` (2M) against the 10M-node
    approximation reference (NOT absolute ground truth!) for Layer A Engine Quality.
    """
    rng = random.Random(seed)
    quiet_pool: list[tuple[int, int, str]] = []
    moderate_pool: list[tuple[int, int, str]] = []
    critical_pool: list[tuple[int, int, str]] = []

    with Session(db_engine) as session:
        for gid, rid in sorted(run_ids_by_game.items()):
            evals = list(
                session.scalars(
                    select(Evaluation)
                    .where(
                        Evaluation.analysis_run_id == rid,
                        Evaluation.escalation_level == 0,
                        Evaluation.multipv_rank == 1,
                        Evaluation.search_type.in_(("root_free", "root_played_restricted")),
                    )
                    .order_by(Evaluation.ply.asc())
                )
            )
            by_ply: dict[int, dict[str, Evaluation]] = {}
            for ev in evals:
                by_ply.setdefault(ev.ply, {})[ev.search_type] = ev
            for ply, pair in by_ply.items():
                free = pair.get("root_free")
                if free is None or free.is_terminal:
                    continue
                played = pair.get("root_played_restricted")
                cp_loss = (
                    played.raw_cp_delta_mover
                    if (played is not None and played.raw_cp_delta_mover is not None)
                    else 0
                )
                if played is None or cp_loss < 35:
                    quiet_pool.append((gid, ply, "quiet"))
                elif cp_loss < 180:
                    moderate_pool.append((gid, ply, "moderate"))
                else:
                    critical_pool.append((gid, ply, "critical"))

    rng.shuffle(quiet_pool)
    rng.shuffle(moderate_pool)
    rng.shuffle(critical_pool)
    selected = (
        quiet_pool[:sample_quiet]
        + moderate_pool[:sample_moderate]
        + critical_pool[:sample_critical]
    )

    # Reconstruct full move stack for each selected (game_id, ply)
    boards_by_key: dict[tuple[int, int], tuple[chess.Board, str]] = {}
    with Session(db_engine) as session:
        needed_games = sorted({g for g, _, _ in selected})
        for gid in needed_games:
            game = session.get(Game, gid)
            if game is None:
                continue
            moves = list(
                session.scalars(
                    select(Move).where(Move.game_id == gid).order_by(Move.ply.asc())
                )
            )
            wanted_plies = {p for g, p, _ in selected if g == gid}
            board = chess.Board(game.initial_setup_fen)
            for mv in moves:
                if mv.ply in wanted_plies:
                    boards_by_key[(gid, mv.ply)] = (board.copy(stack=True), mv.uci)
                board.push(chess.Move.from_uci(mv.uci))

    profiles_to_test = ("quick", "standard", "deep", "validation")
    results_by_profile: dict[str, list[dict[str, Any]]] = {p: [] for p in profiles_to_test}
    t0 = time.monotonic()

    with StockfishEngine(
        settings.stockfish_path,
        threads=1,
        hash_mb=settings.stockfish_hash_mb,
        show_wdl=True,
    ) as sf:
        for pname in profiles_to_test:
            prof = get_search_profile(pname)
            for gid, ply, stratum in selected:
                board, played_uci = boards_by_key[(gid, ply)]
                res_free = sf.analyze_position(
                    board,
                    node_budget=prof.node_budget,
                    movetime_cap_ms=prof.movetime_cap_ms,
                    multipv=1,
                    reset_strategy=settings.stockfish_reset_strategy,
                )
                lf = res_free.primary_line
                results_by_profile[pname].append(
                    {
                        "game_id": gid,
                        "ply": ply,
                        "stratum": stratum,
                        "played_uci": played_uci,
                        "best_move_uci": lf.best_move_uci if lf else None,
                        "score_type": lf.score_type if lf else "none",
                        "mover_cp": lf.mover_score_cp if lf else None,
                        "mover_mate": lf.mover_score_mate if lf else None,
                        "depth": lf.depth if lf else 0,
                        "nodes": lf.nodes if lf else 0,
                        "wall_ms": res_free.wall_time_ms,
                        "is_time_capped": res_free.is_time_capped,
                        "pv_is_legal": lf.pv_is_legal if lf else False,
                    }
                )

    ref_map = {(r["game_id"], r["ply"]): r for r in results_by_profile["validation"]}
    summary_by_profile: dict[str, Any] = {}
    for pname in profiles_to_test:
        rows = results_by_profile[pname]
        n = len(rows)
        best_match = sum(
            1 for r in rows
            if r["best_move_uci"] == ref_map[(r["game_id"], r["ply"])]["best_move_uci"]
        )
        cp_diffs = [
            abs(r["mover_cp"] - ref_map[(r["game_id"], r["ply"])]["mover_cp"])
            for r in rows
            if r["mover_cp"] is not None and ref_map[(r["game_id"], r["ply"])]["mover_cp"] is not None
        ]
        # Equivalent-move tolerance: either same best move OR CP diff <= 25 cp
        equiv_match = sum(
            1 for r in rows
            if (
                r["best_move_uci"] == ref_map[(r["game_id"], r["ply"])]["best_move_uci"]
                or (
                    r["mover_cp"] is not None
                    and ref_map[(r["game_id"], r["ply"])]["mover_cp"] is not None
                    and abs(r["mover_cp"] - ref_map[(r["game_id"], r["ply"])]["mover_cp"]) <= 25
                )
            )
        )
        mate_ref = [r for r in rows if ref_map[(r["game_id"], r["ply"])]["score_type"] == "mate"]
        mate_ok = sum(1 for r in mate_ref if r["score_type"] == "mate")
        summary_by_profile[pname] = {
            "positions": n,
            "best_move_agreement_pct": round(100.0 * best_match / float(n), 1) if n else 0.0,
            "equivalent_or_best_pct": round(100.0 * equiv_match / float(n), 1) if n else 0.0,
            "median_abs_cp_diff_vs_10m": round(statistics.median(cp_diffs), 1) if cp_diffs else None,
            "mean_abs_cp_diff_vs_10m": round(statistics.mean(cp_diffs), 1) if cp_diffs else None,
            "median_depth": int(statistics.median([r["depth"] for r in rows])) if rows else 0,
            "median_wall_ms": int(statistics.median([r["wall_ms"] for r in rows])) if rows else 0,
            "time_capped_count": sum(1 for r in rows if r["is_time_capped"]),
            "legal_pv_pct": round(100.0 * sum(1 for r in rows if r["pv_is_legal"]) / float(n), 1) if n else 0.0,
            "mate_agreement_vs_10m": f"{mate_ok}/{len(mate_ref)}",
        }

    return {
        "sample_counts": {
            "total": len(selected),
            "quiet": sum(1 for _, _, s in selected if s == "quiet"),
            "moderate": sum(1 for _, _, s in selected if s == "moderate"),
            "critical": sum(1 for _, _, s in selected if s == "critical"),
        },
        "wall_seconds": round(time.monotonic() - t0, 2),
        "by_profile": summary_by_profile,
        "note": "10M-node Validation is a deeper approximation reference, NOT absolute ground truth.",
    }
