"""Versioned FastAPI REST API (`/api/v1`) for ChessLab Phase 5 Game Review Interface.

Guarantees:
  - No blocking Stockfish searches inside HTTP requests (all analysis goes through SQLite `jobs`).
  - No direct DB access from frontend; strict server-side filtering & pagination.
  - Restricted local CORS origins (configurable via `CHESSLAB_CORS_ORIGINS`).
  - Safe JSON error responses without internal stacktrace leaks.
  - Clear separation of before-move free-root vs after-move played evaluations.
  - Deterministic, evidence-backed explanations purely from stored Layer-1/2 data (no LLM API).
"""

from __future__ import annotations

import json
import math
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import chess
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, and_, desc, func, or_, select
from sqlalchemy.orm import Session

from chesslab.api.schemas import (
    AccuracyDetailItem,
    AnalyzeBulkRequest,
    AnalyzeGameRequest,
    BulkEnqueueResponse,
    DeepAnalyzePlyRequest,
    EnqueueJobResponse,
    EvalPointSchema,
    GameReviewResponse,
    GameSummaryItem,
    HealthResponse,
    JobItem,
    JobsListResponse,
    ModeRatingCard,
    MoveReviewItem,
    OverviewResponse,
    PaginatedGamesResponse,
    RatingHistoryResponse,
    RatingPoint,
    SyncTriggerRequest,
    SyncTriggerResponse,
)
from chesslab.config import Settings, load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import (
    AnalysisRun,
    ClassificationRun,
    Evaluation,
    Game,
    GameAccuracy,
    ImportRun,
    Job,
    Move,
    MoveClassification,
    Player,
    RatingSnapshot,
)
from chesslab.db.session import create_db_engine, get_sqlite_pragmas
from chesslab.evaluation.classifier import _select_ply_evaluations, _snapshot_from_orm, classify_game
from chesslab.evaluation.models import eval_to_white_win_pct
from chesslab.evaluation.production_v1 import PRODUCTION_CONFIG_V1
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.sync_service import SyncService
from chesslab.jobs.queue import enqueue_analysis_job, requeue_failed_jobs

DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]

DRAW_RESULTS = frozenset(
    {"agreed", "stalemate", "repetition", "insufficient", "50move", "timevsinsufficient"}
)


def _outcome_for_side(game: Game, side: Literal["white", "black"]) -> Literal["win", "loss", "draw"]:
    raw = (game.white_result_raw if side == "white" else game.black_result_raw).lower()
    if raw == "win":
        return "win"
    if raw in DRAW_RESULTS:
        return "draw"
    return "loss"


def _opening_name_from_eco_url(eco_url: str | None) -> str | None:
    if not eco_url:
        return None
    slug = eco_url.rstrip("/").split("/")[-1]
    if not slug:
        return None
    return unquote(slug).replace("-", " ").strip() or None


def _resolve_primary_player(session: Session, fallback_username: str) -> Player | None:
    player = session.scalar(select(Player).where(Player.is_primary_user.is_(True)))
    if player is not None:
        return player
    return session.scalar(
        select(Player).where(Player.username_lower == fallback_username.lower())
    )


def _format_eval_label(score_type: str | None, white_cp: int | None, white_mate: int | None) -> str:
    if score_type == "mate" and white_mate is not None:
        return f"M{white_mate}" if white_mate > 0 else f"-M{abs(white_mate)}"
    if score_type == "terminal_mate":
        return "Matt"
    if score_type == "terminal_draw":
        return "0.00 (Remis)"
    if score_type == "cp" and white_cp is not None:
        return f"{white_cp / 100.0:+.2f}"
    return "n/a"


def _build_evidence_explanations(
    *,
    mv: Move,
    mc: MoveClassification | None,
    best_move_san: str | None,
    eval_before: EvalPointSchema | None,
    eval_after: EvalPointSchema | None,
    special_flags: list[str],
    uncertainty_reasons: list[str],
) -> list[str]:
    """Deterministic, evidence-backed explanation bullets purely from stored Layer-1/2 data.

    Zero LLM API, zero unverified tactical motif claims (pins/forks/etc. belong to Phase 7).
    """
    items: list[str] = []
    if mc is None:
        items.append("Keine Engine-Analyse für diesen Halbzug gespeichert.")
        return items

    if mc.basic_quality == "forced":
        items.append(f"Einziger legaler Zug ({mv.san}) — keine Zugwahl möglich.")
        return items

    if mc.quality_status == "insufficient_data":
        reasons = ", ".join(uncertainty_reasons) if uncertainty_reasons else "fehlende Engine-Daten"
        items.append(f"Unzureichende Engine-Daten ({reasons}) — keine zuverlässige Bewertung.")
        return items

    if eval_before is not None and eval_after is not None:
        b_lbl = _format_eval_label(eval_before.score_type, eval_before.white_cp, eval_before.white_mate)
        a_lbl = _format_eval_label(eval_after.score_type, eval_after.white_cp, eval_after.white_mate)
        items.append(f"Stellungsbewertung (Weiss-POV): {b_lbl} → {a_lbl}.")

    if mc.clamped_model_loss is not None and mc.raw_model_loss is not None:
        if mc.is_negative_loss:
            items.append(
                f"Roher Modellverlust {mc.raw_model_loss:+.2f} PP (negatives Suchdelta unverändert gespeichert; geklemmt 0.00 PP)."
            )
        else:
            items.append(f"Modellierter Expected-Score-Verlust: {mc.clamped_model_loss:.2f} Prozentpunkte.")

    if best_move_san and best_move_san != mv.san and mc.basic_quality in ("inaccuracy", "mistake", "blunder"):
        items.append(f"Beste Engine-Alternative aus derselben Ausgangsstellung: {best_move_san}.")

    if "missed_mate" in special_flags:
        items.append(f"Verpasste Mattchance: {mc.mate_transition_rationale}")
    if "allows_mate" in special_flags:
        items.append(f"Zugelassener Mattangriff: {mc.mate_transition_rationale}")
    if "missed_win" in special_flags:
        items.append("Konkrete Gewinn- oder Bestrafungschance laut Engine-Delta nicht genutzt.")
    if "brilliant_candidate" in special_flags:
        items.append("Kandidat für Figurenopfer (Brett- und PV-verifiziert; Status: Kandidat).")
    if "great_candidate" in special_flags:
        items.append("Kandidat für einzigen guten Zug (MultiPV-2-Abstand belegt; Status: Kandidat).")
    if "book_move" in special_flags:
        items.append("Verifizierter Eröffnungszug innerhalb des Book-Blunder-Guards.")

    if mc.quality_status == "uncertain":
        reasons = ", ".join(uncertainty_reasons) if uncertainty_reasons else "Suchinstabilität"
        items.append(f"Unsichere Bewertung ({reasons}) — tiefere Nachanalyse empfohlen.")

    return items


def _build_game_summary(
    game: Game,
    *,
    primary_player_id: int | None,
    preferred_run: AnalysisRun | None,
    active_job: Job | None,
    crun: ClassificationRun | None,
    acc_map: dict[str, GameAccuracy],
) -> GameSummaryItem:
    user_side: Literal["white", "black"] = (
        "white"
        if (primary_player_id is None or game.white_player_id == primary_player_id)
        else "black"
    )
    opp_name = game.black_username_at_game if user_side == "white" else game.white_username_at_game
    u_rat = game.white_rating if user_side == "white" else game.black_rating
    o_rat = game.black_rating if user_side == "white" else game.white_rating

    if not game.analysis_eligible:
        a_status: Literal["analyzed", "queued", "running", "failed", "not_analyzed", "ineligible"] = "ineligible"
    elif preferred_run is not None and preferred_run.status == "completed":
        a_status = "analyzed"
    elif active_job is not None and active_job.status in ("queued", "running"):
        a_status = active_job.status  # type: ignore[assignment]
    elif active_job is not None and active_job.status == "failed":
        a_status = "failed"
    else:
        a_status = "not_analyzed"

    acc_w = acc_map.get("white").accuracy_value if "white" in acc_map else None
    acc_b = acc_map.get("black").accuracy_value if "black" in acc_map else None
    acc_u = acc_w if user_side == "white" else acc_b
    cc_u = game.chesscom_accuracy_white if user_side == "white" else game.chesscom_accuracy_black

    return GameSummaryItem(
        id=game.id,
        external_url=game.external_url,
        time_class=game.time_class,
        time_control_raw=game.time_control_raw,
        rules=game.rules,
        rated=game.rated,
        ended_at_utc=game.ended_at_utc,
        user_side=user_side,
        opponent_username=opp_name,
        user_rating=u_rat,
        opponent_rating=o_rat,
        white_username=game.white_username_at_game,
        black_username=game.black_username_at_game,
        white_rating=game.white_rating,
        black_rating=game.black_rating,
        outcome_for_user=_outcome_for_side(game, user_side),
        termination_normalized=game.termination_normalized,
        ply_count=game.ply_count,
        eco_code=game.eco_code,
        opening_name=_opening_name_from_eco_url(game.eco_url),
        analysis_eligible=game.analysis_eligible,
        ineligible_reason=game.ineligible_reason,
        analysis_status=a_status,
        analysis_run_id=preferred_run.id if preferred_run else None,
        analysis_profile=preferred_run.search_profile if preferred_run else None,
        chesslab_accuracy_white=round(acc_w, 2) if acc_w is not None else None,
        chesslab_accuracy_black=round(acc_b, 2) if acc_b is not None else None,
        chesslab_accuracy_user=round(acc_u, 2) if acc_u is not None else None,
        chesslab_accuracy_method=(
            PRODUCTION_CONFIG_V1.primary_accuracy_method if (acc_w is not None or acc_b is not None) else None
        ),
        chesslab_is_complete=crun.is_complete_game if crun is not None else None,
        chesscom_accuracy_white=game.chesscom_accuracy_white,
        chesscom_accuracy_black=game.chesscom_accuracy_black,
        chesscom_accuracy_user=cc_u,
    )


def _hydrate_game_summaries(
    session: Session,
    games: list[Game],
    primary_player_id: int | None,
) -> list[GameSummaryItem]:
    if not games:
        return []
    gids = [g.id for g in games]

    # Latest completed AnalysisRun per game (prefer `is_preferred`, else newest completed)
    runs = list(
        session.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.game_id.in_(gids), AnalysisRun.status == "completed")
            .order_by(AnalysisRun.is_preferred.desc(), AnalysisRun.id.desc())
        )
    )
    run_by_game: dict[int, AnalysisRun] = {}
    for r in runs:
        run_by_game.setdefault(r.game_id, r)

    # Latest non-completed Job per game
    jobs = list(
        session.scalars(
            select(Job)
            .where(Job.game_id.in_(gids))
            .order_by(Job.id.desc())
        )
    )
    job_by_game: dict[int, Job] = {}
    for j in jobs:
        if j.game_id is not None:
            job_by_game.setdefault(j.game_id, j)

    # Latest ClassificationRun for PRODUCTION_CONFIG_V1 model per game
    prod_model_name = PRODUCTION_CONFIG_V1.classification_model_name
    cruns = list(
        session.scalars(
            select(ClassificationRun)
            .where(
                ClassificationRun.game_id.in_(gids),
                ClassificationRun.model_name == prod_model_name,
            )
            .order_by(ClassificationRun.id.desc())
        )
    )
    crun_by_game: dict[int, ClassificationRun] = {}
    for cr in cruns:
        crun_by_game.setdefault(cr.game_id, cr)

    crun_ids = [cr.id for cr in crun_by_game.values()]
    acc_by_crun: dict[int, dict[str, GameAccuracy]] = {}
    if crun_ids:
        accs = list(
            session.scalars(
                select(GameAccuracy).where(
                    GameAccuracy.classification_run_id.in_(crun_ids),
                    GameAccuracy.aggregation_method == PRODUCTION_CONFIG_V1.primary_accuracy_method,
                )
            )
        )
        for a in accs:
            acc_by_crun.setdefault(a.classification_run_id, {})[a.side] = a

    out: list[GameSummaryItem] = []
    for g in games:
        cr = crun_by_game.get(g.id)
        out.append(
            _build_game_summary(
                g,
                primary_player_id=primary_player_id,
                preferred_run=run_by_game.get(g.id),
                active_job=job_by_game.get(g.id),
                crun=cr,
                acc_map=acc_by_crun.get(cr.id, {}) if cr else {},
            )
        )
    return out


def create_app(
    *,
    settings: Settings | None = None,
    db_engine: Engine | None = None,
    run_migrations: bool = True,
) -> FastAPI:
    """Create and configure the ChessLab FastAPI application."""
    cfg = settings or load_settings()
    if run_migrations:
        upgrade_database(cfg.database_url)
    engine = db_engine or create_db_engine(
        cfg.database_url, busy_timeout_ms=cfg.sqlite_busy_timeout_ms
    )

    cors_raw = os.getenv("CHESSLAB_CORS_ORIGINS", "")
    cors_origins = (
        [o.strip() for o in cors_raw.split(",") if o.strip()]
        if cors_raw.strip()
        else list(DEFAULT_CORS_ORIGINS)
    )

    app = FastAPI(
        title="ChessLab API",
        version="0.5.0",
        description="Self-hosted ChessLab REST API (`/api/v1`) for Game Review, History, and Job Queue.",
    )
    app.state.settings = cfg
    app.state.db_engine = engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Any, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/api/v1/health", response_model=HealthResponse)
    def get_health() -> HealthResponse:
        pragmas = get_sqlite_pragmas(engine)
        sf_path = cfg.stockfish_path
        sf_exists = Path(sf_path).is_file() or shutil.which(sf_path) is not None
        with Session(engine) as session:
            games_total = session.scalar(select(func.count(Game.id))) or 0
            v1_eligible = (
                session.scalar(
                    select(func.count(Game.id)).where(Game.analysis_eligible.is_(True))
                )
                or 0
            )
            analyzed_games = (
                session.scalar(
                    select(func.count(func.distinct(AnalysisRun.game_id))).where(
                        AnalysisRun.status == "completed"
                    )
                )
                or 0
            )
            j_queued = (
                session.scalar(select(func.count(Job.id)).where(Job.status == "queued")) or 0
            )
            j_running = (
                session.scalar(select(func.count(Job.id)).where(Job.status == "running")) or 0
            )
            j_failed = (
                session.scalar(select(func.count(Job.id)).where(Job.status == "failed")) or 0
            )
        return HealthResponse(
            status="ok" if sf_exists else "degraded",
            sqlite_journal_mode=str(pragmas.get("journal_mode")) if pragmas.get("journal_mode") else None,
            sqlite_foreign_keys=int(pragmas["foreign_keys"]) if pragmas.get("foreign_keys") is not None else None,
            stockfish_configured_path=sf_path,
            stockfish_binary_exists=sf_exists,
            production_config_version=PRODUCTION_CONFIG_V1.config_version,
            production_model_id=f"{PRODUCTION_CONFIG_V1.classification_model_name}@{PRODUCTION_CONFIG_V1.classification_model_version}",
            games_total=games_total,
            v1_eligible_games=v1_eligible,
            analyzed_games=analyzed_games,
            jobs_queued=j_queued,
            jobs_running=j_running,
            jobs_failed=j_failed,
        )

    @app.get("/api/v1/player/overview", response_model=OverviewResponse)
    def get_player_overview(
        time_class: Literal["bullet", "blitz", "rapid"] | None = Query(default=None),
        days: int | None = Query(default=None, ge=1, le=3650),
    ) -> OverviewResponse:
        cutoff_iso: str | None = None
        if days is not None:
            cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )

        with Session(engine) as session:
            player = _resolve_primary_player(session, cfg.chesscom_username)
            primary_id = player.id if player else None
            username = player.username_current if player else cfg.chesscom_username

            # Current rating snapshots (explicitly separate from historical game ratings!)
            latest_snaps: dict[str, RatingSnapshot] = {}
            if primary_id is not None:
                snaps = list(
                    session.scalars(
                        select(RatingSnapshot)
                        .where(RatingSnapshot.player_id == primary_id)
                        .order_by(RatingSnapshot.captured_at_utc.desc(), RatingSnapshot.id.desc())
                    )
                )
                for sn in snaps:
                    latest_snaps.setdefault(sn.time_class, sn)

            # Query V1-eligible games within optional filters
            stmt = select(Game).where(
                Game.analysis_eligible.is_(True),
                Game.time_class.in_(("bullet", "blitz", "rapid")),
            )
            if time_class is not None:
                stmt = stmt.where(Game.time_class == time_class)
            if cutoff_iso is not None:
                stmt = stmt.where(Game.ended_at_utc >= cutoff_iso)
            games = list(session.scalars(stmt.order_by(Game.ended_at_utc.desc(), Game.id.desc())))

            analyzed_game_ids = set(
                session.scalars(
                    select(AnalysisRun.game_id)
                    .where(AnalysisRun.status == "completed")
                    .distinct()
                )
            )

            modes_to_build: tuple[Literal["bullet", "blitz", "rapid"], ...] = (
                (time_class,) if time_class else ("bullet", "blitz", "rapid")
            )
            mode_cards: list[ModeRatingCard] = []
            tot_w = tot_l = tot_d = tot_analyzed = 0

            for mode in modes_to_build:
                mgames = [g for g in games if g.time_class == mode]
                w = l = d = ana = 0
                latest_game_rat: int | None = None
                latest_game_ts: str | None = None
                for g in mgames:
                    uside: Literal["white", "black"] = (
                        "white" if (primary_id is None or g.white_player_id == primary_id) else "black"
                    )
                    outc = _outcome_for_side(g, uside)
                    if outc == "win":
                        w += 1
                    elif outc == "loss":
                        l += 1
                    else:
                        d += 1
                    if g.id in analyzed_game_ids:
                        ana += 1
                    if latest_game_rat is None:
                        latest_game_rat = g.white_rating if uside == "white" else g.black_rating
                        latest_game_ts = g.ended_at_utc
                tot_w += w
                tot_l += l
                tot_d += d
                tot_analyzed += ana

                snap = latest_snaps.get(mode)
                cur_rat = snap.rating if snap else latest_game_rat
                dist = (1000 - cur_rat) if cur_rat is not None else None
                prog = round(min(100.0, max(0.0, (cur_rat / 1000.0) * 100.0)), 1) if cur_rat is not None else None

                mode_cards.append(
                    ModeRatingCard(
                        time_class=mode,
                        current_rating=cur_rat,
                        best_rating=snap.best_rating if snap else None,
                        snapshot_captured_at_utc=snap.captured_at_utc if snap else None,
                        latest_game_rating=latest_game_rat,
                        latest_game_ended_at_utc=latest_game_ts,
                        target_elo=1000,
                        distance_to_target=dist,
                        progress_pct=prog,
                        games_played=len(mgames),
                        wins=w,
                        losses=l,
                        draws=d,
                        analyzed_games=ana,
                    )
                )

            last_sync = session.scalar(
                select(ImportRun.finished_at_utc)
                .where(ImportRun.status == "completed")
                .order_by(ImportRun.id.desc())
                .limit(1)
            )
            active_jobs = {
                st: (session.scalar(select(func.count(Job.id)).where(Job.status == st)) or 0)
                for st in ("queued", "running", "completed", "failed")
            }
            recent_summaries = _hydrate_game_summaries(session, games[:10], primary_id)

        total_played = len(games)
        cov_pct = round(100.0 * tot_analyzed / float(total_played), 2) if total_played > 0 else 0.0
        return OverviewResponse(
            username=username,
            target_elo=1000,
            filters={"time_class": time_class, "days": days},
            modes=mode_cards,
            totals={
                "games_played": total_played,
                "wins": tot_w,
                "losses": tot_l,
                "draws": tot_d,
                "analyzed_games": tot_analyzed,
                "analysis_coverage_pct": cov_pct,
            },
            last_successful_sync_utc=last_sync,
            active_jobs=active_jobs,
            recent_games=recent_summaries,
            production_config=PRODUCTION_CONFIG_V1.to_dict(),
        )

    @app.get("/api/v1/player/ratings", response_model=RatingHistoryResponse)
    def get_rating_history(
        time_class: Literal["bullet", "blitz", "rapid"] | None = Query(default=None),
        days: int | None = Query(default=None, ge=1, le=3650),
    ) -> RatingHistoryResponse:
        cutoff_iso: str | None = None
        if days is not None:
            cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        with Session(engine) as session:
            player = _resolve_primary_player(session, cfg.chesscom_username)
            primary_id = player.id if player else None
            username = player.username_current if player else cfg.chesscom_username

            stmt = select(Game).where(
                Game.analysis_eligible.is_(True),
                Game.time_class.in_(("bullet", "blitz", "rapid")),
                Game.ended_at_utc.is_not(None),
            )
            if time_class is not None:
                stmt = stmt.where(Game.time_class == time_class)
            if cutoff_iso is not None:
                stmt = stmt.where(Game.ended_at_utc >= cutoff_iso)
            games = list(session.scalars(stmt.order_by(Game.ended_at_utc.asc(), Game.id.asc())))

            points: list[RatingPoint] = []
            for g in games:
                uside: Literal["white", "black"] = (
                    "white" if (primary_id is None or g.white_player_id == primary_id) else "black"
                )
                rat = g.white_rating if uside == "white" else g.black_rating
                if rat is None or not g.ended_at_utc:
                    continue
                points.append(
                    RatingPoint(
                        game_id=g.id,
                        ended_at_utc=g.ended_at_utc,
                        time_class=g.time_class,
                        rating=rat,
                        outcome=_outcome_for_side(g, uside),
                    )
                )

            snaps_out: list[dict[str, Any]] = []
            if primary_id is not None:
                sn_stmt = select(RatingSnapshot).where(RatingSnapshot.player_id == primary_id)
                if time_class is not None:
                    sn_stmt = sn_stmt.where(RatingSnapshot.time_class == time_class)
                for sn in session.scalars(sn_stmt.order_by(RatingSnapshot.captured_at_utc.asc())):
                    snaps_out.append(
                        {
                            "time_class": sn.time_class,
                            "rating": sn.rating,
                            "best_rating": sn.best_rating,
                            "captured_at_utc": sn.captured_at_utc,
                            "source": "rating_snapshot",
                        }
                    )

        return RatingHistoryResponse(
            username=username,
            time_class=time_class,
            days=days,
            points=points,
            snapshots=snaps_out,
        )

    @app.get("/api/v1/games", response_model=PaginatedGamesResponse)
    def list_games(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        time_class: str | None = Query(default=None),
        outcome: Literal["win", "loss", "draw"] | None = Query(default=None),
        side: Literal["white", "black"] | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        rated: bool | None = Query(default=None),
        analyzed: bool | None = Query(default=None),
        opponent: str | None = Query(default=None, max_length=128),
    ) -> PaginatedGamesResponse:
        with Session(engine) as session:
            player = _resolve_primary_player(session, cfg.chesscom_username)
            primary_id = player.id if player else None

            conditions: list[Any] = []
            if time_class:
                conditions.append(Game.time_class == time_class)
            if rated is not None:
                conditions.append(Game.rated.is_(rated))
            if date_from:
                conditions.append(Game.ended_at_utc >= date_from)
            if date_to:
                dt_end = f"{date_to}T23:59:59Z" if len(date_to) == 10 else date_to
                conditions.append(Game.ended_at_utc <= dt_end)

            if primary_id is not None:
                if side == "white":
                    conditions.append(Game.white_player_id == primary_id)
                elif side == "black":
                    conditions.append(Game.black_player_id == primary_id)

                if opponent and opponent.strip():
                    pat = f"%{opponent.strip().lower()}%"
                    conditions.append(
                        or_(
                            and_(
                                Game.white_player_id == primary_id,
                                func.lower(Game.black_username_at_game).like(pat),
                            ),
                            and_(
                                Game.black_player_id == primary_id,
                                func.lower(Game.white_username_at_game).like(pat),
                            ),
                        )
                    )

                if outcome == "win":
                    conditions.append(
                        or_(
                            and_(Game.white_player_id == primary_id, Game.white_result_raw == "win"),
                            and_(Game.black_player_id == primary_id, Game.black_result_raw == "win"),
                        )
                    )
                elif outcome == "draw":
                    conditions.append(
                        or_(
                            and_(Game.white_player_id == primary_id, Game.white_result_raw.in_(DRAW_RESULTS)),
                            and_(Game.black_player_id == primary_id, Game.black_result_raw.in_(DRAW_RESULTS)),
                        )
                    )
                elif outcome == "loss":
                    conditions.append(
                        or_(
                            and_(
                                Game.white_player_id == primary_id,
                                Game.white_result_raw != "win",
                                ~Game.white_result_raw.in_(DRAW_RESULTS),
                            ),
                            and_(
                                Game.black_player_id == primary_id,
                                Game.black_result_raw != "win",
                                ~Game.black_result_raw.in_(DRAW_RESULTS),
                            ),
                        )
                    )
            elif opponent and opponent.strip():
                pat = f"%{opponent.strip().lower()}%"
                conditions.append(
                    or_(
                        func.lower(Game.white_username_at_game).like(pat),
                        func.lower(Game.black_username_at_game).like(pat),
                    )
                )

            if analyzed is not None:
                analyzed_subq = select(AnalysisRun.game_id).where(AnalysisRun.status == "completed")
                if analyzed:
                    conditions.append(Game.id.in_(analyzed_subq))
                else:
                    conditions.append(~Game.id.in_(analyzed_subq))

            count_stmt = select(func.count(Game.id))
            list_stmt = select(Game)
            if conditions:
                count_stmt = count_stmt.where(*conditions)
                list_stmt = list_stmt.where(*conditions)

            total = session.scalar(count_stmt) or 0
            total_pages = max(1, math.ceil(total / float(page_size))) if total > 0 else 1
            offset = (page - 1) * page_size

            page_games = list(
                session.scalars(
                    list_stmt.order_by(desc(Game.ended_at_utc), desc(Game.id))
                    .offset(offset)
                    .limit(page_size)
                )
            )
            items = _hydrate_game_summaries(session, page_games, primary_id)

        return PaginatedGamesResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=items,
        )

    @app.get("/api/v1/games/{game_id}", response_model=GameReviewResponse)
    def get_game_review(
        game_id: int,
        analysis_run_id: int | None = Query(default=None),
    ) -> GameReviewResponse:
        with Session(engine) as session:
            game = session.get(Game, game_id)
            if game is None:
                raise HTTPException(status_code=404, detail=f"Game id={game_id} not found")
            player = _resolve_primary_player(session, cfg.chesscom_username)
            primary_id = player.id if player else None

            if analysis_run_id is not None:
                run = session.get(AnalysisRun, analysis_run_id)
                if run is None or run.game_id != game_id:
                    raise HTTPException(
                        status_code=404,
                        detail=f"AnalysisRun id={analysis_run_id} not found for game_id={game_id}",
                    )
            else:
                run = session.scalar(
                    select(AnalysisRun)
                    .where(AnalysisRun.game_id == game_id, AnalysisRun.status == "completed")
                    .order_by(AnalysisRun.is_preferred.desc(), AnalysisRun.id.desc())
                )
                if run is None:
                    run = session.scalar(
                        select(AnalysisRun)
                        .where(AnalysisRun.game_id == game_id)
                        .order_by(AnalysisRun.id.desc())
                    )
            run_id = run.id if run is not None else None

        # If a Layer-1 AnalysisRun exists, ensure Layer-2 ClassificationRun exists under PRODUCTION_CONFIG_V1
        # (purely in-memory over stored evaluations — NEVER invokes Stockfish!)
        crun_id: int | None = None
        if run_id is not None:
            cls_summary = classify_game(
                engine,
                game_id,
                model_override=PRODUCTION_CONFIG_V1.build_model(),
                analysis_run_id=run_id,
                accuracy_policy=PRODUCTION_CONFIG_V1.build_accuracy_policy(),
            )
            crun_id = cls_summary.classification_run_id

        with Session(engine) as session:
            game = session.get(Game, game_id)
            assert game is not None
            player = _resolve_primary_player(session, cfg.chesscom_username)
            primary_id = player.id if player else None
            summary = _hydrate_game_summaries(session, [game], primary_id)[0]

            moves = list(
                session.scalars(
                    select(Move).where(Move.game_id == game_id).order_by(Move.ply.asc())
                )
            )
            run = session.get(AnalysisRun, run_id) if run_id is not None else None
            crun = session.get(ClassificationRun, crun_id) if crun_id is not None else None

            evals_by_ply: dict[int, list[Evaluation]] = {}
            if run is not None:
                for ev in session.scalars(
                    select(Evaluation)
                    .where(Evaluation.analysis_run_id == run.id)
                    .order_by(Evaluation.ply.asc(), Evaluation.escalation_level.asc(), Evaluation.multipv_rank.asc())
                ):
                    evals_by_ply.setdefault(ev.ply, []).append(ev)

            mc_by_ply: dict[int, MoveClassification] = {}
            accs_out: list[AccuracyDetailItem] = []
            if crun is not None:
                for mc in session.scalars(
                    select(MoveClassification)
                    .where(MoveClassification.classification_run_id == crun.id)
                    .order_by(MoveClassification.ply.asc())
                ):
                    mc_by_ply[mc.ply] = mc
                for ga in session.scalars(
                    select(GameAccuracy)
                    .where(GameAccuracy.classification_run_id == crun.id)
                    .order_by(GameAccuracy.side.asc(), GameAccuracy.aggregation_method.asc())
                ):
                    accs_out.append(
                        AccuracyDetailItem(
                            side=ga.side,  # type: ignore[arg-type]
                            aggregation_method=ga.aggregation_method,
                            accuracy_value=round(ga.accuracy_value, 2) if ga.accuracy_value is not None else None,
                            total_player_plies=ga.total_player_plies,
                            evaluable_plies=ga.evaluable_plies,
                            included_plies=ga.included_plies,
                            excluded_forced_plies=ga.excluded_forced_plies,
                            excluded_book_plies=ga.excluded_book_plies,
                            excluded_uncertain_plies=ga.excluded_uncertain_plies,
                            excluded_insufficient_plies=ga.excluded_insufficient_plies,
                            mate_plies=ga.mate_plies,
                            coverage_pct=ga.coverage_pct,
                            is_complete_game=ga.is_complete_game,
                            meets_min_moves=ga.meets_min_moves,
                        )
                    )

            move_items: list[MoveReviewItem] = []
            critical_plies: list[int] = []
            user_blunders: list[int] = []
            user_mistakes: list[int] = []

            for mv in moves:
                ply_evals = evals_by_ply.get(mv.ply, [])
                snaps = [_snapshot_from_orm(e) for e in ply_evals]
                free_ev, played_ev, _, _, _ = _select_ply_evaluations(snaps)
                eff_played = played_ev
                if eff_played is None and free_ev is not None:
                    if free_ev.best_move_uci == mv.uci or mv.legal_moves_count == 1:
                        eff_played = free_ev

                def _to_eval_pt(ev: Any) -> EvalPointSchema | None:
                    if ev is None:
                        return None
                    return EvalPointSchema(
                        score_type=ev.score_type,
                        white_cp=ev.white_score_cp,
                        white_mate=ev.white_score_mate,
                        mover_cp=ev.mover_score_cp,
                        mover_mate=ev.mover_score_mate,
                        white_win_pct=round(eval_to_white_win_pct(ev), 2)
                        if eval_to_white_win_pct(ev) is not None
                        else None,
                        is_lowerbound=ev.is_lowerbound,
                        is_upperbound=ev.is_upperbound,
                        depth=ev.depth_reached,
                        nodes=ev.nodes_searched,
                        search_profile=ev.search_profile,
                        is_time_capped=ev.is_time_capped,
                        is_incomplete=ev.is_incomplete,
                    )

                eval_before = _to_eval_pt(free_ev)
                eval_after = _to_eval_pt(eff_played)
                # Executed checkmate directly on the board: terminal win for mover after the move
                if mv.is_checkmate:
                    eval_after = EvalPointSchema(
                        score_type="terminal_mate",
                        white_cp=None,
                        white_mate=0,
                        white_win_pct=100.0 if mv.side_to_move == "white" else 0.0,
                    )

                best_uci = free_ev.best_move_uci if free_ev else None
                best_san: str | None = None
                if best_uci:
                    try:
                        b = chess.Board(mv.fen_before)
                        bm = chess.Move.from_uci(best_uci)
                        if bm in b.legal_moves:
                            best_san = b.san(bm)
                    except ValueError:
                        best_san = None

                best_pv_uci = free_ev.pv_uci.split() if (free_ev and free_ev.pv_uci) else []
                best_pv_san = free_ev.pv_san.split() if (free_ev and free_ev.pv_san) else []
                played_pv_uci = eff_played.pv_uci.split() if (eff_played and eff_played.pv_uci) else []
                played_pv_san = eff_played.pv_san.split() if (eff_played and eff_played.pv_san) else []

                mc = mc_by_ply.get(mv.ply)
                unc_reasons = json.loads(mc.uncertainty_reasons_json) if mc else []
                sm_dict = json.loads(mc.special_moves_json) if mc else {}
                active_flags = sm_dict.get("active_flags", [])
                det_map = sm_dict.get("determinability", {})

                is_critical = bool(
                    mc is not None
                    and (
                        mc.basic_quality in ("mistake", "blunder")
                        or "missed_mate" in active_flags
                        or "allows_mate" in active_flags
                        or "brilliant_candidate" in active_flags
                        or "great_candidate" in active_flags
                    )
                )
                if is_critical:
                    critical_plies.append(mv.ply)
                if mc is not None and mv.side_to_move == summary.user_side:
                    if mc.basic_quality == "blunder":
                        user_blunders.append(mv.ply)
                    elif mc.basic_quality == "mistake":
                        user_mistakes.append(mv.ply)

                expl_items = _build_evidence_explanations(
                    mv=mv,
                    mc=mc,
                    best_move_san=best_san,
                    eval_before=eval_before,
                    eval_after=eval_after,
                    special_flags=active_flags,
                    uncertainty_reasons=unc_reasons,
                )

                move_items.append(
                    MoveReviewItem(
                        move_id=mv.id,
                        ply=mv.ply,
                        fullmove_number=mv.fullmove_number,
                        side_to_move=mv.side_to_move,  # type: ignore[arg-type]
                        san=mv.san,
                        uci=mv.uci,
                        fen_before=mv.fen_before,
                        fen_after=mv.fen_after,
                        legal_moves_count=mv.legal_moves_count,
                        is_capture=mv.is_capture,
                        is_check=mv.is_check,
                        is_checkmate=mv.is_checkmate,
                        is_castling=mv.is_castling,
                        is_en_passant=mv.is_en_passant,
                        promotion_piece=mv.promotion_piece,
                        clock_raw=mv.clock_raw,
                        clock_remaining_ms=mv.clock_remaining_ms,
                        time_spent_ms=mv.time_spent_ms,
                        clock_quality_status=mv.data_quality_status,
                        eval_before=eval_before,
                        eval_after=eval_after,
                        best_move_uci=best_uci,
                        best_move_san=best_san,
                        best_pv_uci=best_pv_uci,
                        best_pv_san=best_pv_san,
                        played_pv_uci=played_pv_uci,
                        played_pv_san=played_pv_san,
                        pv_is_legal=free_ev.pv_is_legal if free_ev else True,
                        basic_quality=mc.basic_quality if mc else None,
                        quality_status=mc.quality_status if mc else None,
                        uncertainty_reasons=unc_reasons,
                        raw_cp_loss=mc.raw_cp_loss if mc else None,
                        raw_win_pct_loss=mc.raw_win_pct_loss if mc else None,
                        clamped_model_loss=mc.clamped_model_loss if mc else None,
                        is_negative_loss=mc.is_negative_loss if mc else False,
                        move_accuracy=round(mc.move_accuracy, 2) if (mc and mc.move_accuracy is not None) else None,
                        mate_transition_type=mc.mate_transition_type if mc else None,
                        special_flags=active_flags,
                        special_determinability=det_map,
                        explanation=mc.explanation if mc else None,
                        explanation_items=expl_items,
                        is_critical_moment=is_critical,
                    )
                )

            primary_method = PRODUCTION_CONFIG_V1.primary_accuracy_method
            prim_w = next(
                (a.accuracy_value for a in accs_out if a.side == "white" and a.aggregation_method == primary_method),
                None,
            )
            prim_b = next(
                (a.accuracy_value for a in accs_out if a.side == "black" and a.aggregation_method == primary_method),
                None,
            )

            analysis_meta: dict[str, Any] = (
                {
                    "analysis_run_id": run.id,
                    "status": run.status,
                    "search_profile": run.search_profile,
                    "node_budget": run.node_budget,
                    "paired_root_enabled": run.paired_root_enabled,
                    "adaptive_enabled": run.adaptive_enabled,
                    "plies_completed": run.plies_completed,
                    "total_plies_target": run.total_plies_target,
                    "escalations_count": run.escalations_count,
                    "time_capped_count": run.time_capped_count,
                    "analysis_version": run.analysis_version,
                }
                if run is not None
                else {"status": "not_analyzed"}
            )
            classification_meta: dict[str, Any] | None = (
                {
                    "classification_run_id": crun.id,
                    "model_id": f"{crun.model_name}@{crun.model_version}",
                    "config_fingerprint": crun.config_fingerprint,
                    "production_config_version": PRODUCTION_CONFIG_V1.config_version,
                    "status": crun.status,
                    "is_complete_game": crun.is_complete_game,
                    "coverage_pct": crun.coverage_pct,
                    "ok_plies": crun.ok_plies,
                    "uncertain_plies": crun.uncertain_plies,
                    "insufficient_plies": crun.insufficient_plies,
                }
                if crun is not None
                else None
            )
            cc_ref = (
                {
                    "white": game.chesscom_accuracy_white,
                    "black": game.chesscom_accuracy_black,
                }
                if (game.chesscom_accuracy_white is not None or game.chesscom_accuracy_black is not None)
                else None
            )

        return GameReviewResponse(
            game=summary,
            initial_setup_fen=game.initial_setup_fen,
            clock_semantics=game.clock_semantics,
            analysis_meta=analysis_meta,
            classification_meta=classification_meta,
            accuracies=accs_out,
            primary_accuracy_white=prim_w,
            primary_accuracy_black=prim_b,
            primary_accuracy_method=primary_method,
            accuracy_disclaimer=(
                "ChessLab Accuracy ist ein eigenes experimentelles Bewertungsmodell "
                f"({PRODUCTION_CONFIG_V1.classification_model_name}@{PRODUCTION_CONFIG_V1.classification_model_version}, "
                f"{primary_method} mit Floor {PRODUCTION_CONFIG_V1.harmonic_floor}) — "
                "keine Reproduktion der proprietären Chess.com-Formel."
            ),
            chesscom_accuracy_reference=cc_ref,
            moves=move_items,
            critical_plies=critical_plies,
            user_blunder_plies=user_blunders,
            user_mistake_plies=user_mistakes,
        )

    @app.post("/api/v1/games/{game_id}/analyze", response_model=EnqueueJobResponse)
    def post_analyze_game(game_id: int, req: AnalyzeGameRequest) -> EnqueueJobResponse:
        with Session(engine) as session:
            game = session.get(Game, game_id)
            if game is None:
                raise HTTPException(status_code=404, detail=f"Game id={game_id} not found")
            if not game.analysis_eligible or game.rules != "chess":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Game id={game_id} is not eligible for V1 analysis "
                        f"(rules={game.rules}, time_class={game.time_class}, reason={game.ineligible_reason})."
                    ),
                )
        job_id, created = enqueue_analysis_job(
            engine,
            game_id,
            profile_name=req.profile,
            priority=req.priority,
            paired_root_enabled=True,
            reset_strategy=cfg.stockfish_reset_strategy,
            adaptive_enabled=req.adaptive_enabled,
            use_cache=True,
        )
        return EnqueueJobResponse(
            job_id=job_id,
            game_id=game_id,
            created=created,
            profile=req.profile,
            status="queued",
        )

    @app.post("/api/v1/games/analyze-bulk", response_model=BulkEnqueueResponse)
    def post_analyze_bulk(req: AnalyzeBulkRequest) -> BulkEnqueueResponse:
        unique_ids = list(dict.fromkeys(req.game_ids))
        skipped: list[int] = []
        jobs_out: list[EnqueueJobResponse] = []
        created_cnt = reused_cnt = 0

        with Session(engine) as session:
            games_map = {
                g.id: g
                for g in session.scalars(select(Game).where(Game.id.in_(unique_ids)))
            }

        for gid in unique_ids:
            g = games_map.get(gid)
            if g is None or not g.analysis_eligible or g.rules != "chess":
                skipped.append(gid)
                continue
            job_id, created = enqueue_analysis_job(
                engine,
                gid,
                profile_name=req.profile,
                priority=req.priority,
                paired_root_enabled=True,
                reset_strategy=cfg.stockfish_reset_strategy,
                adaptive_enabled=req.adaptive_enabled,
                use_cache=True,
            )
            if created:
                created_cnt += 1
            else:
                reused_cnt += 1
            jobs_out.append(
                EnqueueJobResponse(
                    job_id=job_id,
                    game_id=gid,
                    created=created,
                    profile=req.profile,
                    status="queued",
                )
            )
        return BulkEnqueueResponse(
            requested=len(unique_ids),
            created=created_cnt,
            reused_existing=reused_cnt,
            skipped_ineligible=skipped,
            jobs=jobs_out,
        )

    @app.post("/api/v1/games/{game_id}/plies/{ply}/deep-analyze", response_model=EnqueueJobResponse)
    def post_deep_analyze_ply(
        game_id: int, ply: int, req: DeepAnalyzePlyRequest
    ) -> EnqueueJobResponse:
        """Enqueue a non-blocking deeper (`deep`) analysis job for a game/position."""
        with Session(engine) as session:
            game = session.get(Game, game_id)
            if game is None:
                raise HTTPException(status_code=404, detail=f"Game id={game_id} not found")
            if not game.analysis_eligible:
                raise HTTPException(status_code=409, detail=f"Game id={game_id} is not V1-eligible")
            mv = session.scalar(
                select(Move).where(Move.game_id == game_id, Move.ply == ply)
            )
            if mv is None:
                raise HTTPException(status_code=404, detail=f"Ply {ply} not found in game id={game_id}")

        job_id, created = enqueue_analysis_job(
            engine,
            game_id,
            profile_name="deep",
            priority=req.priority,
            paired_root_enabled=True,
            reset_strategy=cfg.stockfish_reset_strategy,
            adaptive_enabled=True,
            use_cache=True,
        )
        return EnqueueJobResponse(
            job_id=job_id,
            game_id=game_id,
            created=created,
            profile="deep",
            status="queued",
        )

    @app.get("/api/v1/jobs", response_model=JobsListResponse)
    def list_jobs(
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> JobsListResponse:
        with Session(engine) as session:
            counts: dict[str, int] = {}
            for st, cnt in session.execute(
                select(Job.status, func.count(Job.id)).group_by(Job.status)
            ).all():
                counts[str(st)] = int(cnt)
            stmt = select(Job).order_by(Job.id.desc()).limit(limit)
            if status:
                stmt = stmt.where(Job.status == status)
            rows = list(session.scalars(stmt))

        items: list[JobItem] = []
        for j in rows:
            try:
                payload = json.loads(j.payload_json)
            except json.JSONDecodeError:
                payload = {}
            items.append(
                JobItem(
                    id=j.id,
                    job_type=j.job_type,
                    game_id=j.game_id,
                    status=j.status,
                    priority=j.priority,
                    attempt_count=j.attempt_count,
                    max_attempts=j.max_attempts,
                    progress_done=j.progress_done,
                    progress_total=j.progress_total,
                    analysis_run_id=j.analysis_run_id,
                    profile_name=payload.get("profile_name"),
                    worker_id=j.worker_id,
                    last_error=j.last_error,
                    created_at_utc=j.created_at_utc,
                    updated_at_utc=j.updated_at_utc,
                    finished_at_utc=j.finished_at_utc,
                )
            )
        return JobsListResponse(
            counts_by_status=counts,
            total_jobs=sum(counts.values()),
            items=items,
        )

    @app.post("/api/v1/jobs/{job_id}/retry")
    def post_retry_job(job_id: int) -> dict[str, Any]:
        res = requeue_failed_jobs(engine, job_ids=[job_id])
        if res.get("requeued", 0) == 0:
            raise HTTPException(
                status_code=404,
                detail=f"Failed job id={job_id} not found or not in failed state.",
            )
        return res

    @app.post("/api/v1/jobs/retry-failed")
    def post_retry_all_failed() -> dict[str, Any]:
        return requeue_failed_jobs(engine)

    @app.post("/api/v1/sync", response_model=SyncTriggerResponse)
    def post_trigger_sync(req: SyncTriggerRequest) -> SyncTriggerResponse:
        uname = (req.username or cfg.chesscom_username).strip()
        try:
            with ChessComClient(
                base_url=cfg.chesscom_api_base_url,
                user_agent=cfg.chesscom_user_agent,
                timeout_seconds=cfg.chesscom_request_timeout_seconds,
                min_request_interval_seconds=cfg.chesscom_min_request_interval_seconds,
                max_retries=cfg.chesscom_max_retries,
                backoff_base_seconds=cfg.chesscom_backoff_base_seconds,
            ) as client:
                svc = SyncService(engine, client, cfg)
                svc.fetch_profile_and_stats(uname)
                summary = svc.sync_games(uname, mode=req.mode)
            return SyncTriggerResponse(
                status=summary.status,
                username=uname,
                mode=req.mode,
                summary=summary.to_dict(),
            )
        except Exception as exc:
            return SyncTriggerResponse(
                status="error",
                username=uname,
                mode=req.mode,
                error=f"{type(exc).__name__}: {exc}",
            )

    return app


def get_default_app() -> FastAPI:
    """ASGI factory entrypoint for `uvicorn chesslab.api.app:get_default_app --factory`."""
    return create_app()
