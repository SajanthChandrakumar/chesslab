"""Multi-worker pool running N independent single-thread Stockfish subprocesses."""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import Engine

from chesslab.config.settings import Settings
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.types import EngineProtocol
from chesslab.engine.uci_engine import StockfishEngine
from chesslab.jobs.queue import (
    claim_next_job,
    complete_job,
    fail_or_retry_job,
    heartbeat_job,
    recover_stale_jobs,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WorkerPoolStats:
    workers: int
    jobs_completed: int = 0
    jobs_failed: int = 0
    jobs_requeued: int = 0
    stale_recovered: int = 0
    stopped_gracefully: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "workers": self.workers,
            "jobs_completed": self.jobs_completed,
            "jobs_failed": self.jobs_failed,
            "jobs_requeued": self.jobs_requeued,
            "stale_recovered": self.stale_recovered,
            "stopped_gracefully": self.stopped_gracefully,
        }


class AnalysisWorkerPool:
    """Runs N concurrent worker slots, each backed by its own Threads=1 Stockfish process."""

    def __init__(
        self,
        db_engine: Engine,
        settings: Settings,
        *,
        num_workers: int | None = None,
        lease_seconds: int | None = None,
        poll_interval_seconds: float = 0.5,
        engine_factory: Callable[[], EngineProtocol] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.db_engine = db_engine
        self.settings = settings
        self.num_workers = max(1, int(num_workers or settings.stockfish_workers))
        self.lease_seconds = int(lease_seconds or settings.worker_lease_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self._engine_factory = engine_factory or self._default_engine_factory
        self._stop_event = stop_event or threading.Event()
        self._stats_lock = threading.Lock()
        self._stats = WorkerPoolStats(workers=self.num_workers)

    def _default_engine_factory(self) -> StockfishEngine:
        return StockfishEngine(
            self.settings.stockfish_path,
            threads=self.settings.stockfish_threads_per_worker,
            hash_mb=self.settings.stockfish_hash_mb,
            show_wdl=True,
            syzygy_path=self.settings.syzygy_path,
        )

    def request_stop(self) -> None:
        self._stop_event.set()

    def _worker_loop(self, slot_index: int, *, run_once: bool) -> None:
        worker_id = f"worker-pid{os.getpid()}-slot{slot_index}"
        uci_engine = self._engine_factory()
        try:
            uci_engine.start()
            while not self._stop_event.is_set():
                job = claim_next_job(
                    self.db_engine,
                    worker_id,
                    lease_seconds=self.lease_seconds,
                )
                if job is None:
                    if run_once:
                        break
                    self._stop_event.wait(self.poll_interval_seconds)
                    continue

                self._execute_job(worker_id, uci_engine, job)
        finally:
            try:
                uci_engine.close()
            except Exception as exc:
                logger.warning(
                    "Error while closing worker engine",
                    extra={"worker_id": worker_id, "error": str(exc)},
                )

    def _execute_job(
        self, worker_id: str, uci_engine: EngineProtocol, job: dict[str, Any]
    ) -> None:
        job_id = int(job["id"])
        payload = job["payload"]
        game_id = int(payload["game_id"])
        profile_name = str(payload.get("profile_name", self.settings.stockfish_default_profile))
        paired_root = bool(payload.get("paired_root_enabled", True))
        reset_strategy = str(payload.get("reset_strategy", self.settings.stockfish_reset_strategy))
        adaptive_enabled = bool(payload.get("adaptive_enabled", True))
        use_cache = bool(payload.get("use_cache", True))
        resume_run_id = job.get("analysis_run_id")

        lease_lost = False
        last_run_id: int | None = resume_run_id

        def _on_progress(run_id: int, done: int, total: int) -> None:
            nonlocal lease_lost, last_run_id
            last_run_id = run_id
            ok = heartbeat_job(
                self.db_engine,
                job_id,
                worker_id,
                lease_seconds=self.lease_seconds,
                progress_done=done,
                progress_total=total,
                analysis_run_id=run_id,
            )
            if not ok:
                lease_lost = True

        def _should_stop() -> bool:
            return self._stop_event.is_set() or lease_lost

        try:
            summary = analyze_game(
                self.db_engine,
                uci_engine,
                game_id,
                profile_name=profile_name,
                paired_root_enabled=paired_root,
                reset_strategy=reset_strategy,
                adaptive_config=AdaptiveConfig(enabled=adaptive_enabled),
                use_cache=use_cache,
                resume_run_id=resume_run_id,
                on_ply_progress=_on_progress,
                should_stop=_should_stop,
            )
            last_run_id = summary.analysis_run_id

            if summary.status == "interrupted":
                if not lease_lost:
                    fail_or_retry_job(
                        self.db_engine,
                        job_id,
                        worker_id,
                        error_message="Interrupted by graceful worker shutdown",
                        analysis_run_id=summary.analysis_run_id,
                        force_requeue_immediate=True,
                    )
                    with self._stats_lock:
                        self._stats.jobs_requeued += 1
                return

            committed = complete_job(
                self.db_engine,
                job_id,
                worker_id,
                analysis_run_id=summary.analysis_run_id,
                progress_done=summary.plies_completed,
                progress_total=summary.total_plies,
            )
            if committed:
                with self._stats_lock:
                    self._stats.jobs_completed += 1
        except Exception as exc:
            logger.error(
                "Worker job execution failed",
                extra={"worker_id": worker_id, "job_id": job_id, "game_id": game_id, "error": str(exc)},
            )
            outcome = fail_or_retry_job(
                self.db_engine,
                job_id,
                worker_id,
                error_message=f"{type(exc).__name__}: {exc}",
                analysis_run_id=last_run_id,
            )
            with self._stats_lock:
                if outcome == "requeued":
                    self._stats.jobs_requeued += 1
                elif outcome == "failed":
                    self._stats.jobs_failed += 1

    def run(self, *, run_once: bool = True, install_signal_handlers: bool = False) -> WorkerPoolStats:
        """Start worker slots, recover stale leases first, and shut down cleanly."""
        recovered = recover_stale_jobs(self.db_engine)
        self._stats.stale_recovered = recovered["requeued"] + recovered["failed"]

        prev_sigint = None
        prev_sigterm = None
        if install_signal_handlers and threading.current_thread() is threading.main_thread():
            def _handle_sig(_signum: int, _frame: Any) -> None:
                logger.info("Received shutdown signal; stopping worker pool gracefully")
                self.request_stop()

            prev_sigint = signal.signal(signal.SIGINT, _handle_sig)
            prev_sigterm = signal.signal(signal.SIGTERM, _handle_sig)

        try:
            with ThreadPoolExecutor(
                max_workers=self.num_workers, thread_name_prefix="chesslab-worker"
            ) as executor:
                futures = [
                    executor.submit(self._worker_loop, idx + 1, run_once=run_once)
                    for idx in range(self.num_workers)
                ]
                for fut in futures:
                    fut.result()
        finally:
            if prev_sigint is not None:
                signal.signal(signal.SIGINT, prev_sigint)
            if prev_sigterm is not None:
                signal.signal(signal.SIGTERM, prev_sigterm)

        return self._stats
