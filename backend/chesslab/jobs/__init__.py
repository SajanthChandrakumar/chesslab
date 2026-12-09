"""Persistent SQLite job queue and N x 1-thread Stockfish worker pool (Phase 2)."""

from chesslab.jobs.queue import (
    claim_next_job,
    complete_job,
    enqueue_analysis_job,
    enqueue_batch_games,
    fail_or_retry_job,
    get_analysis_progress,
    heartbeat_job,
    recover_stale_jobs,
    requeue_failed_jobs,
)
from chesslab.jobs.worker import AnalysisWorkerPool

__all__ = [
    "AnalysisWorkerPool",
    "claim_next_job",
    "complete_job",
    "enqueue_analysis_job",
    "enqueue_batch_games",
    "fail_or_retry_job",
    "get_analysis_progress",
    "heartbeat_job",
    "recover_stale_jobs",
    "requeue_failed_jobs",
]
