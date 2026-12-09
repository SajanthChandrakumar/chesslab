"""Offline tests for persistent SQLite job queue, concurrent workers, recovery,
resume of interrupted games, and graceful shutdown.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chesslab.config.settings import Settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import AnalysisRun, Evaluation, Game, Job
from chesslab.db.session import begin_immediate, create_db_engine
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.sync_service import SyncService
from chesslab.jobs.queue import (
    claim_next_job,
    enqueue_analysis_job,
    enqueue_batch_games,
    get_analysis_progress,
    recover_stale_jobs,
    requeue_failed_jobs,
)
from chesslab.jobs.worker import AnalysisWorkerPool
from tests.fixtures.mock_engine import MockEngine
from tests.fixtures.synthetic_games import (
    PGN_CASTLING_EP_PROMO,
    PGN_SPECIAL_MOVES,
    make_live_game,
    make_profile_payload,
    make_stats_payload,
)


def _setup_multi_game_db(tmp_path: Path):
    db_url = f"sqlite:///{tmp_path / 'worker_test.db'}"
    upgrade_database(db_url)
    db_engine = create_db_engine(db_url)
    settings = Settings(
        chesscom_username="testplayera",
        database_url=db_url,
        chesscom_min_request_interval_seconds=0.0,
        stockfish_workers=2,
        worker_lease_seconds=60,
    )

    games = [
        make_live_game(
            uuid=f"11111111-1111-4111-8111-11111111110{i}",
            url=f"https://www.chess.com/game/live/10000{i}",
            pgn=PGN_SPECIAL_MOVES if i % 2 == 0 else PGN_CASTLING_EP_PROMO,
            end_time=1715342520 + i * 100,
        )
        for i in range(1, 5)
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/testplayera"):
            return httpx.Response(200, json=make_profile_payload(), headers={"ETag": 'W/"p"'})
        if req.url.path.endswith("/stats"):
            return httpx.Response(200, json=make_stats_payload(), headers={"ETag": 'W/"s"'})
        if req.url.path.endswith("/archives"):
            return httpx.Response(
                200,
                json={"archives": ["https://api.chess.com/pub/player/testplayera/games/2025/05"]},
                headers={"ETag": 'W/"a"'},
            )
        return httpx.Response(200, json={"games": games}, headers={"ETag": 'W/"m"'})

    with ChessComClient(
        transport=httpx.MockTransport(handler), min_request_interval_seconds=0.0
    ) as client:
        SyncService(db_engine, client, settings).sync_games(mode="full")

    with Session(db_engine) as session:
        gids = list(session.scalars(select(Game.id).order_by(Game.id.asc())))
    return db_engine, settings, gids


def test_job_idempotency_priority_and_concurrent_workers(tmp_path: Path):
    db_engine, settings, gids = _setup_multi_game_db(tmp_path)

    # Idempotent enqueue: duplicate active enqueue returns SAME job ID with created=False
    j1, created1 = enqueue_analysis_job(db_engine, gids[0], profile_name="quick", priority=50)
    j1_dup, created_dup = enqueue_analysis_job(db_engine, gids[0], profile_name="quick", priority=50)
    assert created1 is True
    assert created_dup is False
    assert j1 == j1_dup

    # Enqueue remaining 3 games
    batch = enqueue_batch_games(db_engine, limit=10, profile_name="quick")
    assert batch["jobs_created"] == 3
    assert batch["jobs_already_active"] == 1

    # Run 2 concurrent workers with MockEngine factory
    created_engines: list[MockEngine] = []

    def factory() -> MockEngine:
        eng = MockEngine()
        created_engines.append(eng)
        return eng

    pool = AnalysisWorkerPool(db_engine, settings, num_workers=2, engine_factory=factory)
    stats = pool.run(run_once=True)
    assert stats.jobs_completed == 4
    assert stats.jobs_failed == 0
    # Verify ALL worker engines were closed cleanly (no orphan processes)
    assert len(created_engines) == 2
    assert all(e.closed for e in created_engines)

    progress = get_analysis_progress(db_engine)
    assert progress["jobs_by_status"].get("completed") == 4
    assert progress["preferred_analysis_runs"] == 4
    db_engine.dispose()


def test_stale_job_lease_recovery_and_retry_failed(tmp_path: Path):
    db_engine, _, gids = _setup_multi_game_db(tmp_path)
    j_id, _ = enqueue_analysis_job(db_engine, gids[0], profile_name="quick", max_attempts=2)

    t0 = datetime.now(timezone.utc) + timedelta(seconds=5)
    claimed = claim_next_job(db_engine, "dead-worker-1", lease_seconds=30, now_utc=t0)
    assert claimed is not None and claimed["id"] == j_id
    assert claimed["attempt_count"] == 1

    # Lease expires -> recover_stale_jobs requeues job (attempt 1 < max 2)
    rec1 = recover_stale_jobs(db_engine, now_utc=t0 + timedelta(seconds=45))
    assert rec1 == {"requeued": 1, "failed": 0}

    # Claim again (attempt 2 == max 2) and let lease expire again -> transitions to failed
    claimed2 = claim_next_job(
        db_engine, "dead-worker-2", lease_seconds=30, now_utc=t0 + timedelta(seconds=120)
    )
    assert claimed2 is not None and claimed2["attempt_count"] == 2
    rec2 = recover_stale_jobs(db_engine, now_utc=t0 + timedelta(seconds=200))
    assert rec2 == {"requeued": 0, "failed": 1}

    # Manual retry-failed resets job back to queued
    retried = requeue_failed_jobs(db_engine, job_ids=[j_id])
    assert retried["requeued_count"] == 1
    with Session(db_engine) as session:
        job = session.get(Job, j_id)
        assert job is not None and job.status == "queued" and job.attempt_count == 0
    db_engine.dispose()


def test_resume_interrupted_game_and_graceful_worker_shutdown(tmp_path: Path):
    db_engine, settings, gids = _setup_multi_game_db(tmp_path)
    mock = MockEngine()

    # Stop after ply 3 of a 7-ply game
    stop_after = {"count": 0}

    def stop_at_3() -> bool:
        return stop_after["count"] >= 3

    def on_prog(_run_id: int, done: int, _total: int) -> None:
        stop_after["count"] = done

    s_partial = analyze_game(
        db_engine,
        mock,
        gids[0],
        profile_name="quick",
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=False,
        on_ply_progress=on_prog,
        should_stop=stop_at_3,
    )
    assert s_partial.status == "interrupted"
    assert s_partial.plies_completed == 3

    # Resume the exact same AnalysisRun -> completes plies 4..7 with zero duplicate evaluations!
    s_resumed = analyze_game(
        db_engine,
        mock,
        gids[0],
        profile_name="quick",
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=False,
        resume_run_id=s_partial.analysis_run_id,
    )
    assert s_resumed.status == "completed"
    assert s_resumed.analysis_run_id == s_partial.analysis_run_id
    assert s_resumed.plies_completed == s_resumed.total_plies == 16

    with Session(db_engine) as session:
        free_plies = list(
            session.scalars(
                select(Evaluation.ply).where(
                    Evaluation.analysis_run_id == s_resumed.analysis_run_id,
                    Evaluation.search_type == "root_free",
                )
            )
        )
        assert sorted(free_plies) == list(range(1, 17))

    # Graceful shutdown of worker pool with pre-set stop_event leaves queued job untouched
    j_id, _ = enqueue_analysis_job(db_engine, gids[1], profile_name="quick")
    stop_ev = threading.Event()
    stop_ev.set()
    pool = AnalysisWorkerPool(
        db_engine, settings, num_workers=1, engine_factory=MockEngine, stop_event=stop_ev
    )
    stats = pool.run(run_once=True)
    assert stats.stopped_gracefully is True
    assert stats.jobs_completed == 0
    with Session(db_engine) as session:
        job = session.get(Job, j_id)
        assert job is not None and job.status == "queued"
    db_engine.dispose()
