"""Local CLI for ChessLab (Phase 1 Data Acquisition + Phase 2 Stockfish Analysis Core + Phase 3 Classification & Accuracy).

Phase 1 Commands:
  db-init            Initialize / migrate SQLite (WAL) database via Alembic
  fetch-profile      Fetch player profile and rating statistics snapshot
  import-full        Run full historical import across all monthly archives
  sync               Run incremental sync with conservative historical revalidation
  status             Show local database counts, archive sync state, and recent runs
  quality-report     Generate detailed data-quality and raw-vs-normalized deviation report

Phase 2 Commands:
  engine-info        Inspect Stockfish binary, SHA-256, NNUE, compiler, and UCI options
  analyze-game       Analyze a single eligible game synchronously
  enqueue-games      Enqueue specific or N unanalyzed eligible games into SQLite jobs
  worker-start       Start N x 1-thread Stockfish job worker pool
  analysis-progress  Show job queue progress, runs, evaluations, and cache stats
  retry-failed       Requeue failed analysis jobs
  show-analysis      Display stored Layer-1 evaluations for a game
  benchmark          Run bounded empirical Stockfish benchmark

Phase 3 Commands:
  list-models             List available Layer-2 evaluation models & config fingerprints
  classify-game           Classify a single analyzed game using stored Layer-1 data
  classify-games          Classify multiple analyzed games across one or more models
  compare-models          Compare multiple evaluation models on the same game
  show-accuracy           Show per-player game accuracy (all 4 methods + Chess.com ref)
  explain-classification  Explain a single ply's classification with full provenance
  list-uncertain          List uncertain or insufficient_data classifications
"""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from chesslab.benchmark.dataset import build_benchmark_dataset_manifest
from chesslab.benchmark.runner import evaluate_curated_fixtures
from chesslab.config import Settings, load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import AnalysisRun, ClassificationRun, Evaluation, Game, GameAccuracy
from chesslab.db.session import create_db_engine, get_sqlite_pragmas
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.benchmark import run_empirical_benchmark
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.uci_engine import StockfishEngine
from chesslab.evaluation.classifier import (
    classify_analyzed_games,
    classify_game,
    compare_models_for_game,
    explain_move_classification,
    list_uncertain_or_missing,
)
from chesslab.evaluation.models import get_evaluation_model, list_evaluation_models
from chesslab.evaluation.production_v1 import PRODUCTION_CONFIG_V1
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.quality_report import build_import_status, build_quality_report
from chesslab.ingestion.sync_service import SyncService
from chesslab.jobs.queue import (
    enqueue_analysis_job,
    enqueue_batch_games,
    get_analysis_progress,
    requeue_failed_jobs,
)
from chesslab.jobs.worker import AnalysisWorkerPool
from chesslab.logging_config import configure_logging


def _build_client(settings: Settings) -> ChessComClient:
    return ChessComClient(
        base_url=settings.chesscom_api_base_url,
        user_agent=settings.chesscom_user_agent,
        timeout_seconds=settings.chesscom_request_timeout_seconds,
        min_request_interval_seconds=settings.chesscom_min_request_interval_seconds,
        max_retries=settings.chesscom_max_retries,
        backoff_base_seconds=settings.chesscom_backoff_base_seconds,
        backoff_max_seconds=settings.chesscom_backoff_max_seconds,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chesslab",
        description="ChessLab CLI — Data Acquisition (Phase 1) & Stockfish Analysis Core (Phase 2)",
    )
    parser.add_argument("--db-url", default=None, help="Override DATABASE_URL")
    parser.add_argument("--env-file", default=".env", help="Optional path to .env file")
    parser.add_argument("--log-level", default=None, help="Override log level")
    parser.add_argument("--log-format", choices=("json", "text"), default=None)

    sub = parser.add_subparsers(dest="command", required=True)

    # Phase 1 commands
    sub.add_parser("db-init", help="Initialize or migrate the SQLite WAL database")

    p_profile = sub.add_parser("fetch-profile", help="Fetch Chess.com profile and stats")
    p_profile.add_argument("--username", default=None)
    p_profile.add_argument("--force", action="store_true")

    p_full = sub.add_parser("import-full", help="Run full historical import")
    p_full.add_argument("--username", default=None)
    p_full.add_argument("--force-revalidate", action="store_true")
    p_full.add_argument("--months", default=None)

    p_sync = sub.add_parser("sync", help="Run incremental sync")
    p_sync.add_argument("--username", default=None)
    p_sync.add_argument("--force-revalidate", action="store_true")
    p_sync.add_argument("--months", default=None)

    p_status = sub.add_parser("status", help="Show local import status")
    p_status.add_argument("--username", default=None)

    sub.add_parser("quality-report", help="Generate Phase 1 data quality report")

    # Phase 2 commands
    p_eng = sub.add_parser("engine-info", help="Show Stockfish version, SHA-256, NNUE, and UCI options")
    p_eng.add_argument("--bench", action="store_true", help="Also run `stockfish bench 16 1 13`")

    p_ana = sub.add_parser("analyze-game", help="Analyze a single eligible game synchronously")
    p_ana.add_argument("--game-id", type=int, required=True)
    p_ana.add_argument(
        "--profile",
        choices=("quick", "standard", "deep", "validation"),
        default=None,
    )
    p_ana.add_argument("--reset-strategy", default=None)
    p_ana.add_argument("--no-paired-root", action="store_true")
    p_ana.add_argument("--no-adaptive", action="store_true")
    p_ana.add_argument("--no-cache", action="store_true")

    p_enq = sub.add_parser("enqueue-games", help="Enqueue eligible games into persistent jobs queue")
    p_enq.add_argument("--game-id", type=int, action="append", default=None)
    p_enq.add_argument("--limit", type=int, default=5)
    p_enq.add_argument("--time-class", choices=("bullet", "blitz", "rapid"), default=None)
    p_enq.add_argument(
        "--profile",
        choices=("quick", "standard", "deep", "validation"),
        default=None,
    )
    p_enq.add_argument("--priority", type=int, default=100)
    p_enq.add_argument("--include-analyzed", action="store_true")

    p_wrk = sub.add_parser("worker-start", help="Start N x 1-thread Stockfish job worker pool")
    p_wrk.add_argument("--workers", type=int, default=None)
    p_wrk.add_argument("--once", action="store_true", help="Drain queued jobs and exit cleanly")
    p_wrk.add_argument("--poll-interval", type=float, default=1.0)

    sub.add_parser("analysis-progress", help="Show job queue, runs, evaluations, and cache stats")

    p_retry = sub.add_parser("retry-failed", help="Requeue failed analysis jobs")
    p_retry.add_argument("--job-id", type=int, action="append", default=None)

    p_show = sub.add_parser("show-analysis", help="Show stored Layer-1 evaluations for a game")
    p_show.add_argument("--game-id", type=int, required=True)
    p_show.add_argument("--run-id", type=int, default=None)
    p_show.add_argument("--limit-plies", type=int, default=20)

    p_bench = sub.add_parser("benchmark", help="Run bounded empirical Stockfish benchmark")
    p_bench.add_argument("--profiles", default="quick,standard,deep")
    p_bench.add_argument("--games-per-mode", type=int, default=1)
    p_bench.add_argument("--workers", type=int, default=2)

    # Phase 3: Classification & Accuracy commands
    sub.add_parser("list-models", help="List available Layer-2 evaluation models")

    p_cg = sub.add_parser("classify-game", help="Classify a single analyzed game")
    p_cg.add_argument("--game-id", type=int, required=True)
    p_cg.add_argument("--model", default="model_d_hybrid")
    p_cg.add_argument("--analysis-run-id", type=int, default=None)
    p_cg.add_argument("--enqueue-follow-up", action="store_true")

    p_cgs = sub.add_parser("classify-games", help="Classify multiple analyzed games")
    p_cgs.add_argument("--models", default="model_a_cpl,model_b_lichess,model_c_wdl,model_d_hybrid")
    p_cgs.add_argument("--game-id", type=int, action="append", default=None)
    p_cgs.add_argument("--limit", type=int, default=None)
    p_cgs.add_argument("--enqueue-follow-up", action="store_true")

    p_cmp = sub.add_parser("compare-models", help="Compare multiple models on the same game")
    p_cmp.add_argument("--game-id", type=int, required=True)
    p_cmp.add_argument("--models", default="model_a_cpl,model_b_lichess,model_c_wdl,model_d_hybrid")
    p_cmp.add_argument("--analysis-run-id", type=int, default=None)

    p_acc = sub.add_parser("show-accuracy", help="Show per-player accuracy for a classified game")
    p_acc.add_argument("--game-id", type=int, required=True)
    p_acc.add_argument("--model", default="model_d_hybrid")

    p_exp = sub.add_parser("explain-classification", help="Explain classification of a single ply")
    p_exp.add_argument("--game-id", type=int, required=True)
    p_exp.add_argument("--ply", type=int, required=True)
    p_exp.add_argument("--model", default="model_d_hybrid")
    p_exp.add_argument("--classification-run-id", type=int, default=None)

    p_unc = sub.add_parser("list-uncertain", help="List uncertain or insufficient_data classifications")
    p_unc.add_argument("--game-id", type=int, default=None)
    p_unc.add_argument("--model", default=None)
    p_unc.add_argument("--limit", type=int, default=50)

    # Phase 4: Benchmark & Validation commands
    p_bds = sub.add_parser("benchmark-dataset", help="Generate versioned anti-leakage benchmark dataset manifest")
    p_bds.add_argument("--seed", type=int, default=20261212)
    p_bds.add_argument("--output", default="benchmarks/manifests/dataset_v1_manifest.json")

    p_bcur = sub.add_parser("benchmark-curated", help="Run non-circular validation on curated test positions")
    p_bcur.add_argument("--fixture", default="benchmarks/fixtures/curated_positions_v1.json")
    p_bcur.add_argument("--model", default="model_d_hybrid")

    sub.add_parser("show-production-config", help="Show frozen Production Evaluation Config V1")

    return parser


def _parse_months_arg(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    parts = {item.strip() for item in raw.split(",") if item.strip()}
    return parts or None


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    overrides: dict[str, str] = {}
    if args.db_url:
        overrides["DATABASE_URL"] = args.db_url
    if args.log_level:
        overrides["CHESSLAB_LOG_LEVEL"] = args.log_level
    if args.log_format:
        overrides["CHESSLAB_LOG_FORMAT"] = args.log_format

    settings = load_settings(env_file=args.env_file, overrides=overrides)
    configure_logging(level=settings.log_level, log_format=settings.log_format)

    if args.command == "show-production-config":
        print(json.dumps(PRODUCTION_CONFIG_V1.to_dict(), indent=2, ensure_ascii=False))
        return 0

    if args.command == "benchmark-curated":
        from pathlib import Path

        res = evaluate_curated_fixtures(Path(args.fixture), get_evaluation_model(args.model))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["passed_cases"] == res["total_cases"] else 1

    if args.command == "list-models":
        models_out = [
            {
                "model_id": cfg.model_id,
                "model_name": cfg.model_name,
                "model_version": cfg.model_version,
                "scale_type": cfg.scale_type,
                "config_fingerprint": cfg.config_fingerprint,
                "thresholds": cfg.thresholds,
                "parameters": cfg.parameters,
                "description": cfg.description,
            }
            for cfg in list_evaluation_models()
        ]
        print(json.dumps({"models": models_out}, indent=2, ensure_ascii=False))
        return 0

    if args.command == "engine-info":
        with StockfishEngine(
            settings.stockfish_path,
            threads=settings.stockfish_threads_per_worker,
            hash_mb=settings.stockfish_hash_mb,
            show_wdl=True,
            syzygy_path=settings.syzygy_path,
        ) as eng:
            info = eng.fingerprint.to_dict()
        if args.bench:
            proc = subprocess.run(
                [settings.stockfish_path, "bench", "16", "1", "13"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            tail = [l for l in (proc.stdout + "\n" + proc.stderr).splitlines() if l.strip()][-6:]
            info["bench_16_1_13"] = tail
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0

    if args.command == "db-init":
        upgrade_database(settings.database_url)
        engine = create_db_engine(
            settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
        )
        try:
            pragmas = get_sqlite_pragmas(engine)
        finally:
            engine.dispose()
        print(
            json.dumps(
                {
                    "command": "db-init",
                    "status": "ok",
                    "database_url": settings.database_url,
                    "sqlite_pragmas": pragmas,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    upgrade_database(settings.database_url)
    engine = create_db_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )

    try:
        if args.command == "status":
            print(json.dumps(build_import_status(engine, username=args.username), indent=2, ensure_ascii=False))
            return 0

        if args.command == "quality-report":
            print(json.dumps(build_quality_report(engine), indent=2, ensure_ascii=False))
            return 0

        if args.command == "analysis-progress":
            print(json.dumps(get_analysis_progress(engine), indent=2, ensure_ascii=False))
            return 0

        if args.command == "retry-failed":
            print(json.dumps(requeue_failed_jobs(engine, job_ids=args.job_id), indent=2, ensure_ascii=False))
            return 0

        if args.command == "enqueue-games":
            prof = args.profile or settings.stockfish_default_profile
            if args.game_id:
                results = []
                for gid in args.game_id:
                    jid, created = enqueue_analysis_job(
                        engine,
                        gid,
                        profile_name=prof,
                        priority=args.priority,
                        reset_strategy=settings.stockfish_reset_strategy,
                        max_attempts=settings.worker_max_attempts,
                    )
                    results.append({"game_id": gid, "job_id": jid, "created": created})
                print(json.dumps({"enqueued": results}, indent=2, ensure_ascii=False))
                return 0
            batch = enqueue_batch_games(
                engine,
                limit=args.limit,
                time_class=args.time_class,
                profile_name=prof,
                priority=args.priority,
                unanalyzed_only=not args.include_analyzed,
                reset_strategy=settings.stockfish_reset_strategy,
                max_attempts=settings.worker_max_attempts,
            )
            print(json.dumps(batch, indent=2, ensure_ascii=False))
            return 0

        if args.command == "worker-start":
            pool = AnalysisWorkerPool(
                engine,
                settings,
                num_workers=args.workers,
                poll_interval_seconds=args.poll_interval,
            )
            stats = pool.run(run_once=args.once, install_signal_handlers=True)
            print(json.dumps(stats.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "analyze-game":
            prof = args.profile or settings.stockfish_default_profile
            rst = args.reset_strategy or settings.stockfish_reset_strategy
            with StockfishEngine(
                settings.stockfish_path,
                threads=settings.stockfish_threads_per_worker,
                hash_mb=settings.stockfish_hash_mb,
                show_wdl=True,
                syzygy_path=settings.syzygy_path,
            ) as uci_eng:
                summary = analyze_game(
                    engine,
                    uci_eng,
                    args.game_id,
                    profile_name=prof,
                    paired_root_enabled=not args.no_paired_root,
                    reset_strategy=rst,
                    adaptive_config=AdaptiveConfig(enabled=not args.no_adaptive),
                    use_cache=not args.no_cache,
                )
            print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "show-analysis":
            with Session(engine) as session:
                if args.run_id is not None:
                    run = session.get(AnalysisRun, args.run_id)
                else:
                    run = session.scalar(
                        select(AnalysisRun)
                        .where(AnalysisRun.game_id == args.game_id)
                        .order_by(AnalysisRun.is_preferred.desc(), AnalysisRun.id.desc())
                        .limit(1)
                    )
                if run is None:
                    print(json.dumps({"game_id": args.game_id, "analysis_run": None}, indent=2))
                    return 0
                evals = list(
                    session.scalars(
                        select(Evaluation)
                        .where(
                            Evaluation.analysis_run_id == run.id,
                            Evaluation.ply <= args.limit_plies,
                        )
                        .order_by(
                            Evaluation.ply.asc(),
                            Evaluation.escalation_level.asc(),
                            Evaluation.search_type.asc(),
                            Evaluation.multipv_rank.asc(),
                        )
                    )
                )
                out = {
                    "analysis_run": {
                        "id": run.id,
                        "game_id": run.game_id,
                        "status": run.status,
                        "is_preferred": run.is_preferred,
                        "search_profile": run.search_profile,
                        "node_budget": run.node_budget,
                        "reset_strategy": run.reset_strategy,
                        "plies_completed": run.plies_completed,
                        "total_plies_target": run.total_plies_target,
                        "escalations_count": run.escalations_count,
                        "cache_hits_count": run.cache_hits_count,
                        "time_capped_count": run.time_capped_count,
                        "total_wall_time_ms": run.total_wall_time_ms,
                    },
                    "evaluations": [
                        {
                            "ply": e.ply,
                            "search_type": e.search_type,
                            "esc_level": e.escalation_level,
                            "esc_trigger": e.escalation_trigger,
                            "multipv": e.multipv_rank,
                            "played": e.played_move_uci,
                            "best": e.best_move_uci,
                            "score_type": e.score_type,
                            "white_cp": e.white_score_cp,
                            "white_mate": e.white_score_mate,
                            "mover_cp": e.mover_score_cp,
                            "mover_mate": e.mover_score_mate,
                            "white_wdl": [e.white_wdl_win, e.white_wdl_draw, e.white_wdl_loss],
                            "raw_cp_delta_mover": e.raw_cp_delta_mover,
                            "is_negative_loss": e.is_negative_loss,
                            "contradiction": e.contradiction_detected,
                            "depth": e.depth_reached,
                            "nodes": e.nodes_searched,
                            "stop_reason": e.stop_reason,
                            "cache_hit": e.cache_hit,
                        }
                        for e in evals
                    ],
                }
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0

        if args.command == "benchmark":
            prof_list = [p.strip() for p in args.profiles.split(",") if p.strip()]
            res = run_empirical_benchmark(
                engine,
                settings,
                profiles=prof_list,
                games_per_mode=args.games_per_mode,
                multi_workers=args.workers,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        with _build_client(settings) as client:
            service = SyncService(engine, client, settings)

            if args.command == "fetch-profile":
                print(
                    json.dumps(
                        service.fetch_profile_and_stats(
                            args.username, force_revalidate=args.force
                        ),
                        indent=2,
                        ensure_ascii=False,
                    )
                )
                return 0

            if args.command == "import-full":
                summary = service.sync_games(
                    args.username,
                    mode="full",
                    force_revalidate=args.force_revalidate,
                    months_filter=_parse_months_arg(args.months),
                )
                print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
                return 0 if summary.status == "completed" else 1

            if args.command == "sync":
                summary = service.sync_games(
                    args.username,
                    mode="incremental",
                    force_revalidate=args.force_revalidate,
                    months_filter=_parse_months_arg(args.months),
                )
                print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
                return 0 if summary.status == "completed" else 1

        if args.command == "classify-game":
            summary = classify_game(
                engine,
                args.game_id,
                model_name=args.model,
                analysis_run_id=args.analysis_run_id,
                enqueue_follow_up=args.enqueue_follow_up,
            )
            print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "classify-games":
            model_list = [m.strip() for m in args.models.split(",") if m.strip()]
            summaries = classify_analyzed_games(
                engine,
                model_names=model_list,
                game_ids=args.game_id,
                limit=args.limit,
                enqueue_follow_up=args.enqueue_follow_up,
            )
            print(
                json.dumps(
                    {"count": len(summaries), "runs": [s.to_dict() for s in summaries]},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0

        if args.command == "compare-models":
            model_list = [m.strip() for m in args.models.split(",") if m.strip()]
            report = compare_models_for_game(
                engine,
                args.game_id,
                model_names=model_list,
                analysis_run_id=args.analysis_run_id,
            )
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0

        if args.command == "show-accuracy":
            with Session(engine) as session:
                game = session.get(Game, args.game_id)
                if game is None:
                    print(json.dumps({"error": f"Game id={args.game_id} not found"}, indent=2))
                    return 1
                crun = session.scalar(
                    select(ClassificationRun)
                    .where(
                        ClassificationRun.game_id == args.game_id,
                        ClassificationRun.model_name == args.model,
                    )
                    .order_by(ClassificationRun.id.desc())
                )
                if crun is None:
                    print(
                        json.dumps(
                            {
                                "error": (
                                    f"No ClassificationRun for game_id={args.game_id}, "
                                    f"model={args.model!r}. Run classify-game first."
                                )
                            },
                            indent=2,
                        )
                    )
                    return 1
                accs = list(
                    session.scalars(
                        select(GameAccuracy)
                        .where(GameAccuracy.classification_run_id == crun.id)
                        .order_by(GameAccuracy.side.asc(), GameAccuracy.aggregation_method.asc())
                    )
                )
                out = {
                    "game_id": game.id,
                    "classification_run_id": crun.id,
                    "analysis_run_id": crun.analysis_run_id,
                    "model": f"{crun.model_name}@{crun.model_version}",
                    "status": crun.status,
                    "is_complete_game": crun.is_complete_game,
                    "coverage_pct": crun.coverage_pct,
                    "chesscom_accuracy_reference": (
                        {
                            "white": game.chesscom_accuracy_white,
                            "black": game.chesscom_accuracy_black,
                        }
                        if game.chesscom_accuracy_white is not None
                        or game.chesscom_accuracy_black is not None
                        else None
                    ),
                    "accuracies": [
                        {
                            "side": a.side,
                            "aggregation_method": a.aggregation_method,
                            "accuracy_value": a.accuracy_value,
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
                        for a in accs
                    ],
                }
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0

        if args.command == "explain-classification":
            explanation = explain_move_classification(
                engine,
                args.game_id,
                args.ply,
                model_name=args.model,
                classification_run_id=args.classification_run_id,
            )
            print(json.dumps(explanation, indent=2, ensure_ascii=False))
            return 0

        if args.command == "benchmark-dataset":
            from pathlib import Path

            manifest = build_benchmark_dataset_manifest(
                engine,
                seed=args.seed,
                output_path=Path(args.output) if args.output else None,
            )
            print(
                json.dumps(
                    {
                        "manifest_sha256": manifest["manifest_sha256"],
                        "output": args.output,
                        "anti_leakage": manifest["anti_leakage"],
                        "splits": manifest["splits"],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0

        if args.command == "list-uncertain":
            items = list_uncertain_or_missing(
                engine,
                game_id=args.game_id,
                model_name=args.model,
                limit=args.limit,
            )
            print(json.dumps({"count": len(items), "items": items}, indent=2, ensure_ascii=False))
            return 0

        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
