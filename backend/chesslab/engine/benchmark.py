"""Bounded empirical Stockfish benchmark suite for Phase 2.

Measures on real Stockfish 19:
  1. Cold-TT reproducibility comparison: `ucinewgame`, `clear_hash`,
     `ucinewgame_and_clear_hash`, and freshly spawned processes.
  2. Node-budget sweep (`quick` 100k, `standard` 500k, `deep` 2M, `validation` 10M)
     on curated positions (tactics, forced mates, repetition, single-legal-move)
     + representative Bullet/Blitz/Rapid games (bounded subset).
  3. Single-worker vs Multi-worker scaling and position-cache speedup.
  4. Realistic runtime extrapolation for the full 1'115 eligible historical games.
"""

from __future__ import annotations

import resource
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import chess
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from chesslab.config.settings import Settings
from chesslab.db.models import Game, Move
from chesslab.engine.analyzer import analyze_game, compute_paired_deltas
from chesslab.engine.profiles import AdaptiveConfig, get_search_profile
from chesslab.engine.uci_engine import StockfishEngine

# Curated synthetic benchmark positions (tactical, mate, repetition, single legal move)
CURATED_POSITIONS: list[dict[str, Any]] = [
    {
        "name": "mate_in_2_back_rank",
        "kind": "mate",
        "fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",
        "moves": [],
        "expected_mate": 1,  # 1.Rd8#
    },
    {
        "name": "mate_in_2_queen_sac",
        "kind": "mate",
        "fen": "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
        "moves": [],
        "expected_mate": 1,  # 4.Qxf7#
    },
    {
        "name": "tactical_knight_fork",
        "kind": "tactic",
        "fen": "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/2N2N2/PPPP1PPP/R1BQK2R w KQkq - 4 5",
        "moves": [],
    },
    {
        "name": "tactical_middlegame_sharp",
        "kind": "tactic",
        "fen": "r2q1rk1/ppp2ppp/2npbn2/2b1p3/2B1P3/2NP1N2/PPP2PPP/R1BQ1RK1 w - - 0 7",
        "moves": [],
    },
    {
        "name": "single_legal_move_forced",
        "kind": "forced",
        "fen": "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1",
        "moves": [],
    },
    {
        "name": "repetition_history_position",
        "kind": "repetition",
        "fen": chess.STARTING_FEN,
        "moves": ["g1f3", "g8f6", "f3g1", "f6g8", "g1f3", "g8f6"],
    },
]


def _build_board(spec: dict[str, Any]) -> chess.Board:
    board = chess.Board(spec["fen"])
    for uci in spec.get("moves", []):
        board.push(chess.Move.from_uci(uci))
    return board


def run_cold_tt_reproducibility_experiment(
    stockfish_path: str | Path,
    *,
    hash_mb: int = 64,
    node_budget: int = 100_000,
    repeats: int = 3,
) -> dict[str, Any]:
    """Compare reproducibility across reset strategies and fresh processes."""
    test_boards = [
        _build_board(CURATED_POSITIONS[2]),
        _build_board(CURATED_POSITIONS[3]),
        _build_board(CURATED_POSITIONS[5]),
    ]

    strategies = ("ucinewgame", "clear_hash", "ucinewgame_and_clear_hash")
    results: dict[str, Any] = {}

    for strat in strategies:
        per_pos_signatures: list[list[tuple[Any, ...]]] = [[] for _ in test_boards]
        wall_times: list[int] = []
        with StockfishEngine(stockfish_path, threads=1, hash_mb=hash_mb, show_wdl=True) as eng:
            for _ in range(repeats):
                for idx, board in enumerate(test_boards):
                    res = eng.analyze_position(
                        board,
                        node_budget=node_budget,
                        movetime_cap_ms=5_000,
                        multipv=1,
                        reset_strategy=strat,
                    )
                    line = res.primary_line
                    sig = (
                        line.best_move_uci if line else None,
                        line.raw_score_cp if line else None,
                        line.raw_score_mate if line else None,
                        line.nodes if line else None,
                        line.depth if line else None,
                    )
                    per_pos_signatures[idx].append(sig)
                    wall_times.append(res.wall_time_ms)
        identical_count = sum(1 for sigs in per_pos_signatures if len(set(sigs)) == 1)
        results[strat] = {
            "positions_tested": len(test_boards),
            "repeats": repeats,
            "bit_identical_positions": identical_count,
            "reproducible_pct": round(100.0 * identical_count / len(test_boards), 1),
            "median_wall_ms": int(statistics.median(wall_times)) if wall_times else 0,
        }

    # Compare against freshly spawned processes
    fresh_sigs: list[list[tuple[Any, ...]]] = [[] for _ in test_boards]
    fresh_times: list[int] = []
    for _ in range(2):
        for idx, board in enumerate(test_boards):
            with StockfishEngine(
                stockfish_path, threads=1, hash_mb=hash_mb, show_wdl=True
            ) as eng:
                res = eng.analyze_position(
                    board,
                    node_budget=node_budget,
                    movetime_cap_ms=5_000,
                    multipv=1,
                    reset_strategy="ucinewgame",
                )
                line = res.primary_line
                fresh_sigs[idx].append(
                    (
                        line.best_move_uci if line else None,
                        line.raw_score_cp if line else None,
                        line.raw_score_mate if line else None,
                        line.nodes if line else None,
                        line.depth if line else None,
                    )
                )
                fresh_times.append(res.wall_time_ms)
    fresh_identical = sum(1 for sigs in fresh_sigs if len(set(sigs)) == 1)
    matches_ucinewgame = sum(
        1
        for idx in range(len(test_boards))
        if fresh_sigs[idx][0] == per_pos_signatures[idx][0]
    )
    results["fresh_process"] = {
        "positions_tested": len(test_boards),
        "repeats": 2,
        "bit_identical_positions": fresh_identical,
        "reproducible_pct": round(100.0 * fresh_identical / len(test_boards), 1),
        "matches_reused_process_count": matches_ucinewgame,
        "median_wall_ms": int(statistics.median(fresh_times)) if fresh_times else 0,
    }
    return results


def run_empirical_benchmark(
    db_engine: Engine,
    settings: Settings,
    *,
    profiles: list[str] | None = None,
    games_per_mode: int = 1,
    multi_workers: int = 2,
    temp_db_engine: Engine | None = None,
) -> dict[str, Any]:
    """Run the bounded Phase-2 empirical Stockfish benchmark on curated + real games."""
    profile_list = profiles or ["quick", "standard", "deep"]
    bench_db = temp_db_engine or db_engine

    # 1. Cold-TT reproducibility study
    cold_tt = run_cold_tt_reproducibility_experiment(
        settings.stockfish_path, hash_mb=settings.stockfish_hash_mb
    )

    # 2. Curated positions budget sweep (including validation 10M on curated positions)
    curated_profiles = list(dict.fromkeys([*profile_list, "validation"]))
    curated_results: dict[str, Any] = {}
    ref_by_pos: dict[str, Any] = {}

    with StockfishEngine(
        settings.stockfish_path,
        threads=1,
        hash_mb=settings.stockfish_hash_mb,
        show_wdl=True,
    ) as eng:
        fp_dict = eng.fingerprint.to_dict()
        # Run validation first as deeper approximation reference (NOT absolute ground truth)
        for pname in reversed(curated_profiles):
            prof = get_search_profile(pname)
            pos_metrics: list[dict[str, Any]] = []
            for spec in CURATED_POSITIONS:
                board = _build_board(spec)
                res = eng.analyze_position(
                    board,
                    node_budget=prof.node_budget,
                    movetime_cap_ms=prof.movetime_cap_ms,
                    multipv=1,
                    reset_strategy=settings.stockfish_reset_strategy,
                )
                line = res.primary_line
                entry = {
                    "name": spec["name"],
                    "kind": spec["kind"],
                    "best_move": line.best_move_uci if line else None,
                    "score_type": line.score_type if line else "none",
                    "mover_cp": line.mover_score_cp if line else None,
                    "mover_mate": line.mover_score_mate if line else None,
                    "depth": line.depth if line else 0,
                    "nodes": line.nodes if line else 0,
                    "nps": line.nps if line else None,
                    "wall_ms": res.wall_time_ms,
                    "stop_reason": res.stop_reason,
                }
                if pname == "validation":
                    ref_by_pos[spec["name"]] = entry
                pos_metrics.append(entry)

            nps_vals = [m["nps"] for m in pos_metrics if m["nps"]]
            wall_vals = [m["wall_ms"] for m in pos_metrics]
            best_matches = sum(
                1
                for m in pos_metrics
                if m["best_move"] == ref_by_pos.get(m["name"], {}).get("best_move")
            )
            cp_diffs = [
                abs(m["mover_cp"] - ref_by_pos[m["name"]]["mover_cp"])
                for m in pos_metrics
                if m["mover_cp"] is not None
                and ref_by_pos.get(m["name"], {}).get("mover_cp") is not None
            ]
            mate_correct = sum(
                1
                for m in pos_metrics
                if m["kind"] == "mate" and m["score_type"] == "mate"
            )
            curated_results[pname] = {
                "node_budget": prof.node_budget,
                "positions": len(pos_metrics),
                "median_nps": int(statistics.median(nps_vals)) if nps_vals else None,
                "median_wall_ms": int(statistics.median(wall_vals)) if wall_vals else 0,
                "mean_wall_ms": round(statistics.mean(wall_vals), 1) if wall_vals else 0.0,
                "best_move_agreement_vs_validation_pct": round(
                    100.0 * best_matches / len(pos_metrics), 1
                ),
                "median_abs_cp_diff_vs_validation": (
                    int(statistics.median(cp_diffs)) if cp_diffs else None
                ),
                "mates_detected": f"{mate_correct}/2",
            }

    # 3. Sample bounded real games (1 per mode: bullet, blitz, rapid, moderate length 24-50 plies)
    sample_game_ids: dict[str, list[int]] = {}
    with Session(db_engine) as session:
        for tc in ("bullet", "blitz", "rapid"):
            ids = list(
                session.scalars(
                    select(Game.id)
                    .where(
                        Game.analysis_eligible.is_(True),
                        Game.rules == "chess",
                        Game.time_class == tc,
                        Game.ply_count >= 20,
                        Game.ply_count <= 50,
                    )
                    .order_by(Game.ply_count.asc(), Game.id.asc())
                    .limit(games_per_mode)
                )
            )
            sample_game_ids[tc] = ids

    flat_game_ids = [gid for gids in sample_game_ids.values() for gid in gids]
    game_budget_table: dict[str, Any] = {}
    paired_stats: dict[str, int] = {
        "paired_checks": 0,
        "negative_losses": 0,
        "contradictions": 0,
    }

    # Benchmark profiles on the first sampled game (quick, standard, deep — without writing to prod DB if temp_db)
    if flat_game_ids:
        with StockfishEngine(
            settings.stockfish_path,
            threads=1,
            hash_mb=settings.stockfish_hash_mb,
            show_wdl=True,
        ) as eng:
            # Run quick & standard on all sampled games; deep on 1 game to stay bounded
            for pname in profile_list:
                target_ids = flat_game_ids if pname in ("quick", "standard") else flat_game_ids[:1]
                summaries = []
                for gid in target_ids:
                    s = analyze_game(
                        bench_db,
                        eng,
                        gid,
                        profile_name=pname,
                        paired_root_enabled=True,
                        reset_strategy=settings.stockfish_reset_strategy,
                        adaptive_config=AdaptiveConfig(enabled=False),
                        use_cache=False,
                    )
                    summaries.append(s)

                total_plies = sum(s.total_plies for s in summaries)
                total_wall_ms = sum(s.total_wall_time_ms for s in summaries)
                ms_per_ply = round(total_wall_ms / total_plies, 1) if total_plies else 0.0
                # Extrapolate for 1'115 eligible games (~62.7 avg plies/game = 70,000 plies)
                est_1115_1w_min = round((ms_per_ply * 70_000) / 60_000.0, 1)
                game_budget_table[pname] = {
                    "games_benchmarked": len(summaries),
                    "total_plies": total_plies,
                    "total_wall_ms": total_wall_ms,
                    "ms_per_ply_paired": ms_per_ply,
                    "est_40move_80ply_game_s": round((ms_per_ply * 80) / 1000.0, 1),
                    "est_full_1115_games_1worker_min": est_1115_1w_min,
                    "time_capped_positions": sum(s.time_capped_count for s in summaries),
                }

    # 4. Single-worker vs Multi-worker scaling + Cache effect on the sampled games (quick profile)
    scaling_result: dict[str, Any] = {}
    if len(flat_game_ids) >= 2:
        # Single-worker cold (no cache)
        t0 = time.monotonic()
        with StockfishEngine(
            settings.stockfish_path,
            threads=1,
            hash_mb=settings.stockfish_hash_mb,
            show_wdl=True,
        ) as eng:
            for gid in flat_game_ids:
                analyze_game(
                    bench_db,
                    eng,
                    gid,
                    profile_name="quick",
                    paired_root_enabled=True,
                    reset_strategy=settings.stockfish_reset_strategy,
                    adaptive_config=AdaptiveConfig(enabled=False),
                    use_cache=True,
                )
        t_single_cold_ms = int(round((time.monotonic() - t0) * 1000))

        # Single-worker warm cache (exact same games -> cache hit!)
        t1 = time.monotonic()
        cache_hits = 0
        with StockfishEngine(
            settings.stockfish_path,
            threads=1,
            hash_mb=settings.stockfish_hash_mb,
            show_wdl=True,
        ) as eng:
            for gid in flat_game_ids:
                s = analyze_game(
                    bench_db,
                    eng,
                    gid,
                    profile_name="quick",
                    paired_root_enabled=True,
                    reset_strategy=settings.stockfish_reset_strategy,
                    adaptive_config=AdaptiveConfig(enabled=False),
                    use_cache=True,
                )
                cache_hits += s.cache_hits_count
        t_single_cached_ms = int(round((time.monotonic() - t1) * 1000))

        # Multi-worker cold (no cache) on the exact same game set
        def _run_one(gid: int) -> int:
            with StockfishEngine(
                settings.stockfish_path,
                threads=1,
                hash_mb=settings.stockfish_hash_mb,
                show_wdl=True,
            ) as w_eng:
                s = analyze_game(
                    bench_db,
                    w_eng,
                    gid,
                    profile_name="quick",
                    paired_root_enabled=True,
                    reset_strategy=settings.stockfish_reset_strategy,
                    adaptive_config=AdaptiveConfig(enabled=False),
                    use_cache=False,
                )
                return s.total_wall_time_ms

        t2 = time.monotonic()
        with ThreadPoolExecutor(max_workers=multi_workers) as pool:
            list(pool.map(_run_one, flat_game_ids))
        t_multi_cold_ms = int(round((time.monotonic() - t2) * 1000))

        scaling_result = {
            "games_tested": len(flat_game_ids),
            "profile": "quick",
            "single_worker_cold_ms": t_single_cold_ms,
            "multi_worker_cold_ms": t_multi_cold_ms,
            "multi_workers": multi_workers,
            "multi_worker_speedup_x": (
                round(t_single_cold_ms / t_multi_cold_ms, 2) if t_multi_cold_ms > 0 else None
            ),
            "single_worker_cached_ms": t_single_cached_ms,
            "cache_hits": cache_hits,
            "cache_speedup_x": (
                round(t_single_cold_ms / max(1, t_single_cached_ms), 1)
            ),
        }

    # Inspect paired-root diagnostics from the benchmark DB
    with Session(bench_db) as session:
        from chesslab.db.models import Evaluation

        paired_rows = list(
            session.scalars(
                select(Evaluation).where(
                    Evaluation.search_type == "root_played_restricted"
                )
            )
        )
        paired_stats["paired_checks"] = len(paired_rows)
        paired_stats["negative_losses"] = sum(1 for r in paired_rows if r.is_negative_loss)
        paired_stats["contradictions"] = sum(
            1 for r in paired_rows if r.contradiction_detected
        )

    # macOS ru_maxrss is in bytes
    rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    python_peak_rss_mb = round(rss_bytes / (1024 * 1024), 1)

    return {
        "engine_fingerprint": {
            "engine_name": fp_dict["engine_name"],
            "binary_path": fp_dict["binary_path"],
            "binary_sha256": fp_dict["binary_sha256"],
            "nnue_file": fp_dict["nnue_file"],
            "nnue_embedded": fp_dict["nnue_embedded"],
            "platform_arch": fp_dict["platform_arch"],
        },
        "cold_tt_reproducibility": cold_tt,
        "curated_positions_sweep": curated_results,
        "sampled_real_games": sample_game_ids,
        "game_budget_table": game_budget_table,
        "worker_scaling_and_cache": scaling_result,
        "paired_root_diagnostics": paired_stats,
        "python_process_peak_rss_mb": python_peak_rss_mb,
    }
