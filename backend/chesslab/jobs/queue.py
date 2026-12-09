"""SQLite-backed persistent job queue with atomic claims, leases, retries, and idempotency."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from chesslab.db.models import (
    AnalysisRun,
    Evaluation,
    Game,
    Job,
    PositionCache,
    utc_now_iso,
)
from chesslab.db.session import begin_immediate
from chesslab.engine.profiles import get_search_profile
from chesslab.engine.types import InvalidPositionError

logger = logging.getLogger(__name__)


def _iso_after(base: datetime, seconds: int) -> str:
    return (base + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_now(now_utc: datetime | None = None) -> str:
    dt = now_utc or datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_analysis_idempotency_key(
    *,
    game_id: int,
    profile_name: str,
    paired_root_enabled: bool,
    reset_strategy: str,
    adaptive_enabled: bool,
) -> str:
    return (
        f"analyze:game={game_id}:profile={profile_name}:"
        f"paired={int(paired_root_enabled)}:rst={reset_strategy}:adapt={int(adaptive_enabled)}"
    )


def enqueue_analysis_job(
    db_engine: Engine,
    game_id: int,
    *,
    profile_name: str = "standard",
    priority: int = 100,
    paired_root_enabled: bool = True,
    reset_strategy: str = "ucinewgame",
    adaptive_enabled: bool = True,
    use_cache: bool = True,
    max_attempts: int = 3,
) -> tuple[int, bool]:
    """Idempotently enqueue a game analysis job.

    Returns (job_id, created). If an active (`queued`/`running`) job with the same
    idempotency key exists, returns `(existing_job.id, False)`.
    """
    profile = get_search_profile(profile_name)
    idem_key = build_analysis_idempotency_key(
        game_id=game_id,
        profile_name=profile.name,
        paired_root_enabled=paired_root_enabled,
        reset_strategy=reset_strategy,
        adaptive_enabled=adaptive_enabled,
    )

    payload = {
        "game_id": game_id,
        "profile_name": profile.name,
        "paired_root_enabled": paired_root_enabled,
        "reset_strategy": reset_strategy,
        "adaptive_enabled": adaptive_enabled,
        "use_cache": use_cache,
    }

    with begin_immediate(db_engine) as session:
        game = session.get(Game, game_id)
        if game is None:
            raise InvalidPositionError(f"Game id={game_id} not found")
        if not game.analysis_eligible or game.rules != "chess":
            raise InvalidPositionError(
                f"Game id={game_id} is not eligible for Analysis Engine V1 "
                f"(reason={game.ineligible_reason!r})"
            )

        existing = session.scalar(
            select(Job).where(
                Job.idempotency_key == idem_key,
                Job.status.in_(("queued", "running")),
            )
        )
        if existing is not None:
            return existing.id, False

        now = utc_now_iso()
        job = Job(
            job_type="analyze_game",
            idempotency_key=idem_key,
            game_id=game_id,
            priority=priority,
            status="queued",
            payload_json=json.dumps(payload, sort_keys=True, ensure_ascii=False),
            attempt_count=0,
            max_attempts=max_attempts,
            run_after_utc=now,
            progress_done=0,
            progress_total=game.ply_count,
            created_at_utc=now,
            updated_at_utc=now,
        )
        session.add(job)
        try:
            session.flush()
            return job.id, True
        except IntegrityError:
            session.rollback()
            existing = session.scalar(
                select(Job).where(
                    Job.idempotency_key == idem_key,
                    Job.status.in_(("queued", "running")),
                )
            )
            if existing is not None:
                return existing.id, False
            raise


def enqueue_batch_games(
    db_engine: Engine,
    *,
    limit: int = 10,
    time_class: str | None = None,
    profile_name: str = "standard",
    priority: int = 100,
    unanalyzed_only: bool = True,
    paired_root_enabled: bool = True,
    reset_strategy: str = "ucinewgame",
    adaptive_enabled: bool = True,
    use_cache: bool = True,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """Enqueue up to `limit` eligible games (never implicitly enqueues the full history)."""
    with Session(db_engine) as session:
        q = (
            select(Game.id)
            .where(Game.analysis_eligible.is_(True), Game.rules == "chess")
            .order_by(Game.ended_at_utc.desc(), Game.id.desc())
        )
        if time_class:
            q = q.where(Game.time_class == time_class.strip().lower())
        if unanalyzed_only:
            analyzed_subq = (
                select(AnalysisRun.game_id)
                .where(AnalysisRun.status == "completed")
                .distinct()
            )
            q = q.where(Game.id.not_in(analyzed_subq))
        game_ids = list(session.scalars(q.limit(limit)))

    created_ids: list[int] = []
    existing_ids: list[int] = []
    for gid in game_ids:
        job_id, created = enqueue_analysis_job(
            db_engine,
            gid,
            profile_name=profile_name,
            priority=priority,
            paired_root_enabled=paired_root_enabled,
            reset_strategy=reset_strategy,
            adaptive_enabled=adaptive_enabled,
            use_cache=use_cache,
            max_attempts=max_attempts,
        )
        if created:
            created_ids.append(job_id)
        else:
            existing_ids.append(job_id)

    return {
        "requested_limit": limit,
        "matched_games": len(game_ids),
        "jobs_created": len(created_ids),
        "jobs_already_active": len(existing_ids),
        "created_job_ids": created_ids,
        "existing_job_ids": existing_ids,
    }


def recover_stale_jobs(
    db_engine: Engine, *, now_utc: datetime | None = None
) -> dict[str, int]:
    """Recover orphaned `running` jobs whose lease has expired."""
    now_dt = now_utc or datetime.now(timezone.utc)
    now_str = _iso_now(now_dt)
    requeued = 0
    failed = 0

    with begin_immediate(db_engine) as session:
        stale_jobs = list(
            session.scalars(
                select(Job).where(
                    Job.status == "running",
                    Job.lease_expires_at_utc.is_not(None),
                    Job.lease_expires_at_utc < now_str,
                )
            )
        )
        for job in stale_jobs:
            if job.attempt_count < job.max_attempts:
                backoff_s = min(300, 15 * (2 ** max(0, job.attempt_count - 1)))
                job.status = "queued"
                job.worker_id = None
                job.locked_at_utc = None
                job.lease_expires_at_utc = None
                job.run_after_utc = _iso_after(now_dt, backoff_s)
                job.last_error = "Recovered after worker lease expiration"
                job.updated_at_utc = now_str
                requeued += 1
            else:
                job.status = "failed"
                job.worker_id = None
                job.lease_expires_at_utc = None
                job.finished_at_utc = now_str
                job.last_error = "Exceeded max_attempts after worker lease expiration"
                job.updated_at_utc = now_str
                failed += 1

    if requeued or failed:
        logger.warning(
            "Recovered stale jobs",
            extra={"requeued": requeued, "failed": failed},
        )
    return {"requeued": requeued, "failed": failed}


def claim_next_job(
    db_engine: Engine,
    worker_id: str,
    *,
    lease_seconds: int = 120,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Atomically claim the highest-priority ready job using BEGIN IMMEDIATE."""
    now_dt = now_utc or datetime.now(timezone.utc)
    now_str = _iso_now(now_dt)
    lease_until = _iso_after(now_dt, lease_seconds)

    with begin_immediate(db_engine) as session:
        job = session.scalar(
            select(Job)
            .where(Job.status == "queued", Job.run_after_utc <= now_str)
            .order_by(Job.priority.asc(), Job.id.asc())
            .limit(1)
        )
        if job is None:
            return None

        job.status = "running"
        job.worker_id = worker_id
        job.locked_at_utc = now_str
        job.heartbeat_at_utc = now_str
        job.lease_expires_at_utc = lease_until
        job.attempt_count += 1
        job.updated_at_utc = now_str

        return {
            "id": job.id,
            "job_type": job.job_type,
            "game_id": job.game_id,
            "payload": json.loads(job.payload_json),
            "attempt_count": job.attempt_count,
            "max_attempts": job.max_attempts,
            "analysis_run_id": job.analysis_run_id,
        }


def heartbeat_job(
    db_engine: Engine,
    job_id: int,
    worker_id: str,
    *,
    lease_seconds: int = 120,
    progress_done: int | None = None,
    progress_total: int | None = None,
    analysis_run_id: int | None = None,
    now_utc: datetime | None = None,
) -> bool:
    """Renew lease and update progress ONLY if `worker_id` still owns this running job."""
    now_dt = now_utc or datetime.now(timezone.utc)
    now_str = _iso_now(now_dt)
    lease_until = _iso_after(now_dt, lease_seconds)

    with begin_immediate(db_engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.status != "running" or job.worker_id != worker_id:
            return False
        job.heartbeat_at_utc = now_str
        job.lease_expires_at_utc = lease_until
        job.updated_at_utc = now_str
        if progress_done is not None:
            job.progress_done = progress_done
        if progress_total is not None:
            job.progress_total = progress_total
        if analysis_run_id is not None:
            job.analysis_run_id = analysis_run_id
        return True


def complete_job(
    db_engine: Engine,
    job_id: int,
    worker_id: str,
    *,
    analysis_run_id: int,
    progress_done: int,
    progress_total: int,
) -> bool:
    """Mark job completed ONLY if `worker_id` still owns the lease."""
    now_str = utc_now_iso()
    with begin_immediate(db_engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.status != "running" or job.worker_id != worker_id:
            return False
        job.status = "completed"
        job.analysis_run_id = analysis_run_id
        job.progress_done = progress_done
        job.progress_total = progress_total
        job.lease_expires_at_utc = None
        job.last_error = None
        job.updated_at_utc = now_str
        job.finished_at_utc = now_str
        return True


def fail_or_retry_job(
    db_engine: Engine,
    job_id: int,
    worker_id: str,
    *,
    error_message: str,
    analysis_run_id: int | None = None,
    force_requeue_immediate: bool = False,
) -> str:
    """Requeue with backoff if attempts remain, else transition to `failed`."""
    now_dt = datetime.now(timezone.utc)
    now_str = _iso_now(now_dt)

    with begin_immediate(db_engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.worker_id != worker_id:
            return "ignored"
        if analysis_run_id is not None:
            job.analysis_run_id = analysis_run_id
        job.last_error = error_message
        job.updated_at_utc = now_str
        job.worker_id = None
        job.lease_expires_at_utc = None

        if force_requeue_immediate:
            job.status = "queued"
            job.attempt_count = max(0, job.attempt_count - 1)
            job.run_after_utc = now_str
            return "requeued"

        if job.attempt_count < job.max_attempts:
            backoff_s = min(600, 30 * (2 ** max(0, job.attempt_count - 1)))
            job.status = "queued"
            job.run_after_utc = _iso_after(now_dt, backoff_s)
            return "requeued"

        job.status = "failed"
        job.finished_at_utc = now_str
        return "failed"


def requeue_failed_jobs(
    db_engine: Engine, *, job_ids: list[int] | None = None
) -> dict[str, Any]:
    """Reset failed jobs back to `queued` so they can be retried."""
    now_str = utc_now_iso()
    requeued_ids: list[int] = []
    with begin_immediate(db_engine) as session:
        q = select(Job).where(Job.status == "failed")
        if job_ids:
            q = q.where(Job.id.in_(job_ids))
        for job in session.scalars(q):
            job.status = "queued"
            job.attempt_count = 0
            job.worker_id = None
            job.locked_at_utc = None
            job.lease_expires_at_utc = None
            job.run_after_utc = now_str
            job.finished_at_utc = None
            job.updated_at_utc = now_str
            requeued_ids.append(job.id)
    return {"requeued_count": len(requeued_ids), "requeued_job_ids": requeued_ids}


def get_analysis_progress(db_engine: Engine) -> dict[str, Any]:
    """Return queue counts, running jobs, completed runs, evaluations, and cache stats."""
    with Session(db_engine) as session:
        jobs_by_status = dict(
            session.execute(
                select(Job.status, func.count(Job.id)).group_by(Job.status)
            ).all()
        )
        running_jobs = [
            {
                "id": j.id,
                "game_id": j.game_id,
                "worker_id": j.worker_id,
                "progress_done": j.progress_done,
                "progress_total": j.progress_total,
                "attempt_count": j.attempt_count,
                "lease_expires_at_utc": j.lease_expires_at_utc,
            }
            for j in session.scalars(
                select(Job).where(Job.status == "running").order_by(Job.id.asc())
            )
        ]
        runs_by_status = dict(
            session.execute(
                select(AnalysisRun.status, func.count(AnalysisRun.id)).group_by(
                    AnalysisRun.status
                )
            ).all()
        )
        preferred_runs = (
            session.scalar(
                select(func.count(AnalysisRun.id)).where(
                    AnalysisRun.is_preferred.is_(True)
                )
            )
            or 0
        )
        total_evals = session.scalar(select(func.count(Evaluation.id))) or 0
        cache_entries = session.scalar(select(func.count(PositionCache.cache_key))) or 0
        cache_total_hits = (
            session.scalar(select(func.coalesce(func.sum(PositionCache.hit_count), 0)))
            or 0
        )

    return {
        "jobs_by_status": jobs_by_status,
        "running_jobs": running_jobs,
        "analysis_runs_by_status": runs_by_status,
        "preferred_analysis_runs": preferred_runs,
        "total_evaluations": total_evals,
        "position_cache": {
            "entries": cache_entries,
            "total_hits": cache_total_hits,
        },
    }
