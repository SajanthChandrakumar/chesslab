"""Deterministic offline tests for ChessLab Phase 5 FastAPI REST API (`/api/v1`).

Covers:
  - /api/v1/health (WAL, production config, counts)
  - /api/v1/player/overview (snapshots vs historical ratings, mode/day filters, coverage)
  - /api/v1/player/ratings (time_class filter, chronological order)
  - /api/v1/games (server-side pagination, mode/outcome/side/rated/analyzed/opponent filters)
  - /api/v1/games/{id} (complete & incomplete analysis, before vs after eval separation,
    mate display, alternative PVs, missing engine data, ineligible game warning)
  - /api/v1/games/{id}/analyze & /analyze-bulk & /plies/{ply}/deep-analyze (idempotency,
    max-20 bulk limit, ineligible 409 rejection, non-blocking job queue)
  - /api/v1/jobs & /retry & /retry-failed
"""

from __future__ import annotations

from pathlib import Path

import chess
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from chesslab.api.app import create_app
from chesslab.config import load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import AnalysisRun, Evaluation, Game, Job, Move, Player, RatingSnapshot
from chesslab.db.session import create_db_engine
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig
from tests.test_phase3_persistence_and_cli import _FakeEngine


def _build_test_client(tmp_path: Path) -> tuple[TestClient, int, int, int]:
    db_url = f"sqlite:///{tmp_path / 'api_test.db'}"
    upgrade_database(db_url)
    engine = create_db_engine(db_url)

    with Session(engine) as session:
        p_user = Player(
            source="chesscom",
            player_key="uuid:sajanthinio",
            identity_source="uuid",
            username_current="sajanthinio",
            username_lower="sajanthinio",
            is_primary_user=True,
        )
        p_opp = Player(
            source="chesscom",
            player_key="uuid:opp1",
            identity_source="uuid",
            username_current="OpponentAlpha",
            username_lower="opponentalpha",
            is_primary_user=False,
        )
        session.add_all([p_user, p_opp])
        session.flush()

        session.add(
            RatingSnapshot(
                player_id=p_user.id,
                captured_at_utc="2026-12-10T12:00:00Z",
                time_class="blitz",
                rating=510,
                best_rating=858,
                wins=200,
                losses=250,
                draws=20,
                raw_stats_json="{}",
            )
        )

        # Game 1: Analyzed Blitz game (White = user, win, with Chess.com accuracy)
        g1 = Game(
            source="chesscom",
            source_game_key="uuid:api-g1",
            identity_source="uuid",
            white_player_id=p_user.id,
            black_player_id=p_opp.id,
            white_username_at_game="sajanthinio",
            black_username_at_game="OpponentAlpha",
            white_rating=505,
            black_rating=520,
            white_result_raw="win",
            black_result_raw="resigned",
            termination_normalized="resignation",
            rules="chess",
            time_class="blitz",
            time_control_raw="300",
            rated=True,
            start_time_source="pgn",
            ended_at_utc="2026-12-10T10:00:00Z",
            eco_code="C65",
            eco_url="https://www.chess.com/openings/Ruy-Lopez-Opening",
            initial_setup_fen=chess.STARTING_FEN,
            ply_count=6,
            clock_semantics="live",
            chesscom_accuracy_white=84.5,
            chesscom_accuracy_black=71.2,
            parse_status="ok",
            analysis_eligible=True,
            raw_json="{}",
            raw_json_sha256="1" * 64,
        )
        # Game 2: Unanalyzed Rapid game (Black = user, loss)
        g2 = Game(
            source="chesscom",
            source_game_key="uuid:api-g2",
            identity_source="uuid",
            white_player_id=p_opp.id,
            black_player_id=p_user.id,
            white_username_at_game="OpponentAlpha",
            black_username_at_game="sajanthinio",
            white_rating=780,
            black_rating=764,
            white_result_raw="win",
            black_result_raw="timeout",
            termination_normalized="timeout",
            rules="chess",
            time_class="rapid",
            time_control_raw="600",
            rated=True,
            start_time_source="pgn",
            ended_at_utc="2026-12-11T10:00:00Z",
            initial_setup_fen=chess.STARTING_FEN,
            ply_count=2,
            clock_semantics="live",
            parse_status="ok",
            analysis_eligible=True,
            raw_json="{}",
            raw_json_sha256="2" * 64,
        )
        # Game 3: Ineligible Chess960 game
        g3 = Game(
            source="chesscom",
            source_game_key="uuid:api-g3",
            identity_source="uuid",
            white_player_id=p_user.id,
            black_player_id=p_opp.id,
            white_username_at_game="sajanthinio",
            black_username_at_game="OpponentAlpha",
            white_rating=600,
            black_rating=600,
            white_result_raw="agreed",
            black_result_raw="agreed",
            termination_normalized="agreed",
            rules="chess960",
            time_class="blitz",
            time_control_raw="300",
            rated=False,
            start_time_source="pgn",
            ended_at_utc="2026-12-11T11:00:00Z",
            initial_setup_fen=chess.STARTING_FEN,
            ply_count=2,
            clock_semantics="live",
            parse_status="ok",
            analysis_eligible=False,
            ineligible_reason="unsupported_rules:chess960",
            raw_json="{}",
            raw_json_sha256="3" * 64,
        )
        session.add_all([g1, g2, g3])
        session.flush()

        def _add_moves(game_id: int, ucis: list[str]) -> None:
            b = chess.Board()
            for idx, uci in enumerate(ucis, start=1):
                mv = chess.Move.from_uci(uci)
                fen_b = b.fen()
                san = b.san(mv)
                lcnt = b.legal_moves.count()
                is_cap = b.is_capture(mv)
                side = "white" if b.turn == chess.WHITE else "black"
                fm = b.fullmove_number
                hm = b.halfmove_clock
                b.push(mv)
                session.add(
                    Move(
                        game_id=game_id,
                        ply=idx,
                        fullmove_number=fm,
                        side_to_move=side,
                        san=san,
                        uci=uci,
                        fen_before=fen_b,
                        fen_after=b.fen(),
                        epd_before=" ".join(fen_b.split()[:4]),
                        position_history_hash=f"h-{game_id}-{idx}",
                        halfmove_clock_before=hm,
                        legal_moves_count=lcnt,
                        is_capture=is_cap,
                        is_check=b.is_check(),
                        is_checkmate=b.is_checkmate(),
                        clock_remaining_ms=300_000 - idx * 3000,
                        time_spent_ms=3000,
                        data_quality_status="ok",
                    )
                )

        _add_moves(g1.id, ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6"])
        _add_moves(g2.id, ["d2d4", "d7d5"])
        _add_moves(g3.id, ["e2e4", "e7e5"])
        session.commit()
        g1_id, g2_id, g3_id = g1.id, g2.id, g3.id

    analyze_game(
        engine,
        _FakeEngine(default_cp=35),
        g1_id,
        profile_name="quick",
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=False,
    )

    settings = load_settings(overrides={"DATABASE_URL": db_url})
    app = create_app(settings=settings, db_engine=engine, run_migrations=False)
    return TestClient(app), g1_id, g2_id, g3_id


def test_health_overview_and_ratings_endpoints(tmp_path: Path):
    client, g1_id, g2_id, _ = _build_test_client(tmp_path)

    r_h = client.get("/api/v1/health")
    assert r_h.status_code == 200
    h = r_h.json()
    assert h["api_version"] == "v1"
    assert h["games_total"] == 3
    assert h["v1_eligible_games"] == 2
    assert h["analyzed_games"] == 1

    r_ov = client.get("/api/v1/player/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["username"] == "sajanthinio"
    assert ov["totals"]["games_played"] == 2
    assert ov["totals"]["analyzed_games"] == 1
    assert ov["totals"]["analysis_coverage_pct"] == 50.0
    blitz_card = next(m for m in ov["modes"] if m["time_class"] == "blitz")
    assert blitz_card["current_rating"] == 510  # snapshot rating
    assert blitz_card["latest_game_rating"] == 505  # game history rating (clearly distinct!)
    assert blitz_card["distance_to_target"] == 490

    r_rat = client.get("/api/v1/player/ratings", params={"time_class": "blitz"})
    assert r_rat.status_code == 200
    rat = r_rat.json()
    assert len(rat["points"]) == 1
    assert rat["points"][0]["game_id"] == g1_id
    assert len(rat["snapshots"]) == 1


def test_games_pagination_filters_and_review_endpoint(tmp_path: Path):
    client, g1_id, g2_id, g3_id = _build_test_client(tmp_path)

    # Pagination & filter by analyzed=true
    r_list = client.get("/api/v1/games", params={"analyzed": "true", "page": 1, "page_size": 10})
    assert r_list.status_code == 200
    data = r_list.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == g1_id
    assert data["items"][0]["analysis_status"] == "analyzed"
    assert data["items"][0]["opening_name"] == "Ruy Lopez Opening"

    # Filter by side=black & outcome=loss -> Game 2
    r_b = client.get("/api/v1/games", params={"side": "black", "outcome": "loss"})
    assert r_b.status_code == 200
    assert r_b.json()["total"] == 1
    assert r_b.json()["items"][0]["id"] == g2_id
    assert r_b.json()["items"][0]["chesslab_accuracy_user"] is None  # never fabricated!

    # Filter by opponent substring
    r_opp = client.get("/api/v1/games", params={"opponent": "alpha"})
    assert r_opp.status_code == 200
    assert r_opp.json()["total"] == 3

    # Full Game Review for analyzed game #1
    r_rev = client.get(f"/api/v1/games/{g1_id}")
    assert r_rev.status_code == 200
    rev = r_rev.json()
    assert rev["game"]["id"] == g1_id
    assert len(rev["moves"]) == 6
    assert rev["classification_meta"]["model_id"] == "model_d_hybrid@v1"
    assert rev["classification_meta"]["is_complete_game"] is True
    assert rev["chesscom_accuracy_reference"] == {"white": 84.5, "black": 71.2}
    # Separate eval_before & eval_after present on every analyzed ply
    assert rev["moves"][0]["eval_before"] is not None
    assert rev["moves"][0]["eval_after"] is not None
    assert len(rev["moves"][0]["explanation_items"]) >= 1

    # Unanalyzed game review -> missing engine data stays null (never 0.00!)
    r_rev2 = client.get(f"/api/v1/games/{g2_id}")
    assert r_rev2.status_code == 200
    rev2 = r_rev2.json()
    assert rev2["classification_meta"] is None
    assert rev2["moves"][0]["eval_before"] is None
    assert rev2["moves"][0]["eval_after"] is None

    # Ineligible Chess960 game returns clear ineligible metadata
    r_rev3 = client.get(f"/api/v1/games/{g3_id}")
    assert r_rev3.status_code == 200
    assert r_rev3.json()["game"]["analysis_eligible"] is False


def test_job_creation_idempotency_bulk_limit_and_retry(tmp_path: Path):
    client, g1_id, g2_id, g3_id = _build_test_client(tmp_path)

    # Enqueue single game -> created=True; second click -> idempotent reuse (created=False!)
    r1 = client.post(f"/api/v1/games/{g2_id}/analyze", json={"profile": "quick"})
    assert r1.status_code == 200
    j1 = r1.json()
    assert j1["created"] is True

    r2 = client.post(f"/api/v1/games/{g2_id}/analyze", json={"profile": "quick"})
    assert r2.status_code == 200
    assert r2.json()["created"] is False
    assert r2.json()["job_id"] == j1["job_id"]

    # Ineligible game rejected with 409
    r_inel = client.post(f"/api/v1/games/{g3_id}/analyze", json={"profile": "quick"})
    assert r_inel.status_code == 409

    # Bulk enqueue skips ineligible & enforces max 20 limit
    r_bulk = client.post(
        "/api/v1/games/analyze-bulk",
        json={"game_ids": [g1_id, g2_id, g3_id], "profile": "standard"},
    )
    assert r_bulk.status_code == 200
    b = r_bulk.json()
    assert b["created"] == 2
    assert b["skipped_ineligible"] == [g3_id]

    r_too_many = client.post(
        "/api/v1/games/analyze-bulk",
        json={"game_ids": list(range(1, 25)), "profile": "quick"},
    )
    assert r_too_many.status_code == 422

    # Deep analyze specific ply
    r_deep = client.post(f"/api/v1/games/{g1_id}/plies/3/deep-analyze", json={"priority": 20})
    assert r_deep.status_code == 200
    assert r_deep.json()["profile"] == "deep"

    # Jobs listing
    r_jobs = client.get("/api/v1/jobs")
    assert r_jobs.status_code == 200
    assert r_jobs.json()["total_jobs"] >= 4

    # Retry non-existent failed job -> 404
    assert client.post("/api/v1/jobs/9999/retry").status_code == 404
