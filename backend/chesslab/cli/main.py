"""Local CLI for ChessLab (Phase 1 Data Acquisition + Phase 2 Stockfish Analysis Core).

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
"""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from chesslab.config import Settings, load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import AnalysisRun, Evaluation
from chesslab.db.session import create_db_engine, get_sqlite_pragmas
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.benchmark import run_empirical_benchmark
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.uci_engine import StockfishEngine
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

        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
