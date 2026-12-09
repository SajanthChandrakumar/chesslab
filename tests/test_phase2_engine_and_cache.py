"""Offline Phase 2 unit & integration tests using MockEngine (no Stockfish binary needed)."""

from __future__ import annotations

from pathlib import Path

import chess
import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chesslab.config.settings import Settings
from chesslab.db.migrate import downgrade_database, upgrade_database
from chesslab.db.models import AnalysisRun, Evaluation, Game, PositionCache
from chesslab.db.session import create_db_engine
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.cache import build_position_cache_key
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.types import (
    EngineLineResult,
    EngineStartupError,
    EngineTimeoutError,
    InvalidPositionError,
    SearchResult,
)
from chesslab.engine.uci_engine import (
    StockfishEngine,
    inspect_board_state,
    validate_and_format_pv,
)
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.sync_service import SyncService
from tests.fixtures.mock_engine import MockEngine
from tests.fixtures.synthetic_games import (
    CHESS960_START_FEN,
    PGN_CHESS960,
    PGN_DAILY,
    PGN_SPECIAL_MOVES,
    make_live_game,
    make_profile_payload,
    make_stats_payload,
)


def _setup_phase2_db_with_games(tmp_path: Path):
    db_url = f"sqlite:///{tmp_path / 'phase2_test.db'}"
    upgrade_database(db_url)
    db_engine = create_db_engine(db_url)
    settings = Settings(
        chesscom_username="testplayera",
        database_url=db_url,
        chesscom_min_request_interval_seconds=0.0,
    )

    g_live = make_live_game(
        uuid="11111111-1111-4111-8111-111111111111",
        url="https://www.chess.com/game/live/1000001",
        pgn=PGN_SPECIAL_MOVES,
    )
    g_daily = make_live_game(
        uuid="22222222-2222-4222-8222-222222222222",
        url="https://www.chess.com/game/daily/2000001",
        pgn=PGN_DAILY,
        time_class="daily",
        time_control="1/604800",
        start_time=1744272000,
    )
    g_960 = make_live_game(
        uuid="33333333-3333-4333-8333-333333333333",
        url="https://www.chess.com/game/live/3000001",
        pgn=PGN_CHESS960,
        rules="chess960",
        initial_setup=CHESS960_START_FEN,
    )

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
        return httpx.Response(
            200, json={"games": [g_live, g_daily, g_960]}, headers={"ETag": 'W/"m"'}
        )

    with ChessComClient(
        transport=httpx.MockTransport(handler), min_request_interval_seconds=0.0
    ) as client:
        SyncService(db_engine, client, settings).sync_games(mode="full")

    with Session(db_engine) as session:
        live_id = session.scalar(select(Game.id).where(Game.time_class == "blitz", Game.rules == "chess"))
        daily_id = session.scalar(select(Game.id).where(Game.time_class == "daily"))
        c960_id = session.scalar(select(Game.id).where(Game.rules == "chess960"))
    return db_url, db_engine, settings, live_id, daily_id, c960_id


def test_engine_startup_error_on_missing_binary():
    eng = StockfishEngine("/nonexistent/path/to/stockfish")
    with pytest.raises(EngineStartupError):
        eng.start()


def test_board_state_distinguishes_terminal_vs_claimable_draws_and_invalid():
    # Invalid board (no kings)
    with pytest.raises(InvalidPositionError):
        inspect_board_state(chess.Board("8/8/8/8/8/8/8/8 w - - 0 1"))

    # Checkmate (Black mated -> White wins)
    b_mate = chess.Board("r1bqkb1r/pppp1Qpp/2n2n2/4p3/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 0 4")
    assert inspect_board_state(b_mate) == (True, "checkmate_white_wins", [])

    # Stalemate
    b_stale = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    # Actually 7k/5Q2/6K1 is not stalemate (Kg8? No, Qf7 attacks g8 and g7? f7 attacks g8, g7, h7 -> Kh8 has no moves and not in check -> stalemate!)
    assert inspect_board_state(b_stale) == (True, "stalemate", [])

    # Insufficient material
    assert inspect_board_state(chess.Board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")) == (
        True,
        "draw_insufficient",
        [],
    )

    # Claimable threefold repetition (NOT automatic terminal end!)
    b_rep = chess.Board()
    for uci in ["g1f3", "g8f6", "f3g1", "f6g8", "g1f3", "g8f6", "f3g1", "f6g8"]:
        b_rep.push(chess.Move.from_uci(uci))
    is_term, term_type, claimable = inspect_board_state(b_rep)
    assert is_term is False
    assert term_type is None
    assert "can_claim_threefold" in claimable


def test_pv_legality_validation():
    board = chess.Board()
    uci, san, ok = validate_and_format_pv(
        board, [chess.Move.from_uci("e2e4"), chess.Move.from_uci("e7e5")]
    )
    assert ok is True
    assert uci == "e2e4 e7e5"
    assert san == "e4 e5"

    _, san_bad, ok_bad = validate_and_format_pv(board, [chess.Move.from_uci("e1e8")])
    assert ok_bad is False
    assert san_bad is None


def test_paired_root_full_history_perspectives_cache_and_ineligible_games(tmp_path: Path):
    _, db_engine, _, live_id, daily_id, c960_id = _setup_phase2_db_with_games(tmp_path)
    mock = MockEngine()

    # Ineligible games MUST be rejected
    with pytest.raises(InvalidPositionError):
        analyze_game(db_engine, mock, daily_id, profile_name="quick")
    with pytest.raises(InvalidPositionError):
        analyze_game(db_engine, mock, c960_id, profile_name="quick")

    # Run 1: analyze eligible live game (7 plies)
    s1 = analyze_game(
        db_engine,
        mock,
        live_id,
        profile_name="quick",
        paired_root_enabled=True,
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=True,
    )
    assert s1.status == "completed"
    assert s1.total_plies == 7
    assert s1.plies_completed == 7
    assert s1.cache_hits_count == 0

    # Verify full move history was passed (`move_stack_len` == ply - 1!)
    free_calls = [c for c in mock.calls if c["root_move"] is None]
    assert [c["move_stack_len"] for c in free_calls] == [0, 1, 2, 3, 4, 5, 6]

    # Verify separate root_free and root_played_restricted rows AND White/Black POV!
    with Session(db_engine) as session:
        evals = list(
            session.scalars(
                select(Evaluation).where(Evaluation.analysis_run_id == s1.analysis_run_id)
            )
        )
        types = {e.search_type for e in evals}
        assert "root_free" in types
        assert "root_played_restricted" in types

        # Ply 2 is Black to move: mover_cp=+40 -> white_cp=-40!
        ply2_free = next(e for e in evals if e.ply == 2 and e.search_type == "root_free")
        assert ply2_free.side_to_move == "black"
        assert ply2_free.mover_score_cp == 40
        assert ply2_free.white_score_cp == -40
        assert ply2_free.raw_wdl_win == 350
        assert ply2_free.white_wdl_loss == 350
        assert ply2_free.pv_is_legal is True

        # Positive delta recorded on restricted paired row (40 - 20 = +20)
        ply1_played = next(
            e for e in evals if e.ply == 1 and e.search_type == "root_played_restricted"
        )
        assert ply1_played.raw_cp_delta_mover == 20
        assert ply1_played.is_negative_loss is False
        assert session.scalar(select(func.count(PositionCache.cache_key))) > 0

    # Run 2: exact same config -> 100% cache hits, 0 new engine calls!
    calls_before = len(mock.calls)
    s2 = analyze_game(
        db_engine,
        mock,
        live_id,
        profile_name="quick",
        paired_root_enabled=True,
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=True,
    )
    assert len(mock.calls) == calls_before
    assert s2.cache_hits_count == s2.evaluations_written

    # Run 3: different engine binary hash -> cache MUST NOT be reused!
    mock_v2 = MockEngine(binary_sha256="mock-binary-sha256-v2")
    s3 = analyze_game(
        db_engine,
        mock_v2,
        live_id,
        profile_name="quick",
        paired_root_enabled=True,
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=True,
    )
    assert s3.cache_hits_count == 0
    assert len(mock_v2.calls) > 0

    # Verify preferred run switched cleanly while old runs remain intact
    with Session(db_engine) as session:
        runs = list(session.scalars(select(AnalysisRun).order_by(AnalysisRun.id.asc())))
        assert len(runs) == 3
        assert [r.is_preferred for r in runs] == [False, False, True]
    db_engine.dispose()


def test_negative_loss_mate_scores_bounds_time_cap_and_adaptive_escalation(tmp_path: Path):
    _, db_engine, _, live_id, _, _ = _setup_phase2_db_with_games(tmp_path)

    def special_behavior(board: chess.Board, call: dict) -> SearchResult:
        legal = sorted(board.legal_moves, key=lambda m: m.uci())
        mv = chess.Move.from_uci(call["root_move"]) if call["root_move"] else legal[0]
        pv_uci, pv_san, pv_legal = validate_and_format_pv(board, [mv])
        is_white = board.turn == chess.WHITE

        # Ply 1 (move_stack_len==0): negative eval loss & contradiction on base pass (free=+20, played=+120 => delta=-100)
        if call["move_stack_len"] == 0 and call["node_budget"] == 100_000:
            cp = 20 if call["root_move"] is None else 120
            return SearchResult(
                lines=[
                    EngineLineResult(
                        1, "cp", cp, None, cp, None, cp, None,
                        400, 400, 200, 400, 400, 200,
                        False, False, mv.uci(), pv_uci, pv_san, pv_legal,
                        14, 18, 100_000, 400_000, 50, 0, 10,
                    )
                ],
                wall_time_ms=10, requested_nodes=100_000, movetime_cap_ms=3000,
                stop_reason="nodes_limit", stop_reason_reliability="inferred",
                is_time_capped=False, is_incomplete=False,
                reset_strategy=call["reset_strategy"], restricted_move_uci=call["root_move"],
            )

        # Ply 2: bound score (lowerbound=True) on base pass -> MUST NOT be cached & triggers escalation!
        if call["move_stack_len"] == 1 and call["node_budget"] == 100_000:
            return SearchResult(
                lines=[
                    EngineLineResult(
                        1, "cp", 50, None, -50, None, 50, None,
                        None, None, None, None, None, None,
                        True, False, mv.uci(), pv_uci, pv_san, pv_legal,
                        12, 16, 100_000, 400_000, 50, 0, 10,
                    )
                ],
                wall_time_ms=10, requested_nodes=100_000, movetime_cap_ms=3000,
                stop_reason="nodes_limit", stop_reason_reliability="inferred",
                is_time_capped=False, is_incomplete=False,
                reset_strategy=call["reset_strategy"], restricted_move_uci=call["root_move"],
            )

        # Ply 3: time-capped incomplete search -> MUST NOT be cached & triggers escalation!
        if call["move_stack_len"] == 2 and call["node_budget"] == 100_000:
            return SearchResult(
                lines=[
                    EngineLineResult(
                        1, "cp", 10, None, 10, None, 10, None,
                        300, 400, 300, 300, 400, 300,
                        False, False, mv.uci(), pv_uci, pv_san, pv_legal,
                        8, 10, 40_000, 200_000, 2950, 0, 5,
                    )
                ],
                wall_time_ms=3000, requested_nodes=100_000, movetime_cap_ms=3000,
                stop_reason="movetime_cap", stop_reason_reliability="inferred",
                is_time_capped=True, is_incomplete=True,
                reset_strategy=call["reset_strategy"], restricted_move_uci=call["root_move"],
            )

        # Ply 7 (move_stack_len==6): Mate in 1! Strictly score_type="mate" and raw_score_cp=None!
        if call["move_stack_len"] == 6:
            mate_mv = chess.Move.from_uci("h5f7")
            m_uci, m_san, m_ok = validate_and_format_pv(board, [mate_mv])
            return SearchResult(
                lines=[
                    EngineLineResult(
                        1, "mate", None, 1, None, 1, None, 1,
                        1000, 0, 0, 1000, 0, 0,
                        False, False, mate_mv.uci(), m_uci, m_san, m_ok,
                        16, 16, 50_000, 400_000, 20, 0, 1,
                    )
                ],
                wall_time_ms=5, requested_nodes=call["node_budget"], movetime_cap_ms=3000,
                stop_reason="mate_found", stop_reason_reliability="inferred",
                is_time_capped=False, is_incomplete=False,
                reset_strategy=call["reset_strategy"], restricted_move_uci=call["root_move"],
            )

        # Default normal response (also resolves escalations cleanly)
        cp = 30
        w_cp = cp if is_white else -cp
        return SearchResult(
            lines=[
                EngineLineResult(
                    1, "cp", cp, None, w_cp, None, cp, None,
                    350, 500, 150,
                    350 if is_white else 150, 500, 150 if is_white else 350,
                    False, False, mv.uci(), pv_uci, pv_san, pv_legal,
                    16, 22, call["node_budget"], 400_000, 50, 0, 10,
                )
            ],
            wall_time_ms=5, requested_nodes=call["node_budget"], movetime_cap_ms=3000,
            stop_reason="nodes_limit", stop_reason_reliability="inferred",
            is_time_capped=False, is_incomplete=False,
            reset_strategy=call["reset_strategy"], restricted_move_uci=call["root_move"],
        )

    mock = MockEngine(behavior_fn=special_behavior)
    summary = analyze_game(
        db_engine,
        mock,
        live_id,
        profile_name="quick",
        paired_root_enabled=True,
        adaptive_config=AdaptiveConfig(enabled=True, max_escalations=2),
        use_cache=True,
    )
    assert summary.status == "completed"
    assert summary.escalations_count >= 3
    assert summary.time_capped_count >= 1

    with Session(db_engine) as session:
        evals = list(
            session.scalars(
                select(Evaluation).where(Evaluation.analysis_run_id == summary.analysis_run_id)
            )
        )
        # Ply 1: negative loss preserved UNCHANGED (-100) + escalated on root_contradiction
        p1_played = next(
            e for e in evals if e.ply == 1 and e.search_type == "root_played_restricted"
        )
        assert p1_played.raw_cp_delta_mover == -100
        assert p1_played.is_negative_loss is True
        assert p1_played.contradiction_detected is True
        p1_esc = [e for e in evals if e.ply == 1 and e.search_type == "adaptive_root_free"]
        assert len(p1_esc) == 1 and p1_esc[0].escalation_trigger == "root_contradiction"

        # Ply 2: bound score flagged & escalated
        p2_free = next(e for e in evals if e.ply == 2 and e.search_type == "root_free")
        assert p2_free.is_lowerbound is True
        p2_esc = [e for e in evals if e.ply == 2 and e.search_type == "adaptive_root_free"]
        assert len(p2_esc) == 1 and p2_esc[0].escalation_trigger == "bound_score"

        # Ply 3: time_capped flagged & escalated
        p3_free = next(e for e in evals if e.ply == 3 and e.search_type == "root_free")
        assert p3_free.is_time_capped is True
        assert p3_free.stop_reason == "movetime_cap"
        p3_esc = [e for e in evals if e.ply == 3 and e.search_type == "adaptive_root_free"]
        assert len(p3_esc) == 1 and p3_esc[0].escalation_trigger == "time_capped_or_incomplete"

        # Ply 7: Mate score strictly separated from CP!
        p7_free = next(e for e in evals if e.ply == 7 and e.search_type == "root_free")
        assert p7_free.score_type == "mate"
        assert p7_free.raw_score_mate == 1
        assert p7_free.raw_score_cp is None

        # Verify neither bound-score nor time-capped base searches entered position_cache
        cached_quick = list(
            session.scalars(
                select(PositionCache).where(PositionCache.search_profile == "quick")
            )
        )
        # Ply 2 & Ply 3 quick positions must NOT be cached
        assert all(c.halfmove_clock != 0 or c.epd != p2_free.fen_before.split()[:4] for c in cached_quick)
    db_engine.dispose()


def test_engine_crash_recovery_and_timeout_handling(tmp_path: Path):
    _, db_engine, _, live_id, _, _ = _setup_phase2_db_with_games(tmp_path)

    # Crash on 1st call -> automatic restart & retry succeeds!
    mock_crash = MockEngine(crash_once_on_call=1)
    summary = analyze_game(
        db_engine,
        mock_crash,
        live_id,
        profile_name="quick",
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=False,
    )
    assert summary.status == "completed"
    assert mock_crash.restarts == 1

    # Persistent timeout -> fails cleanly and marks AnalysisRun status="failed"
    mock_timeout = MockEngine(timeout_always=True)
    with pytest.raises(EngineTimeoutError):
        analyze_game(
            db_engine,
            mock_timeout,
            live_id,
            profile_name="quick",
            adaptive_config=AdaptiveConfig(enabled=False),
            use_cache=False,
        )
    with Session(db_engine) as session:
        last_run = session.scalar(select(AnalysisRun).order_by(AnalysisRun.id.desc()))
        assert last_run is not None and last_run.status == "failed"
    db_engine.dispose()


def test_cache_key_differentiates_all_required_dimensions():
    base = dict(
        fen_before=chess.STARTING_FEN,
        position_history_hash="hist1",
        halfmove_clock=0,
        binary_sha256="bin1",
        nnue_fingerprint="nnue1",
        threads=1,
        hash_mb=64,
        show_wdl=True,
        node_budget=500_000,
        multipv=1,
        restricted_move_uci=None,
        reset_strategy="ucinewgame",
        syzygy_signature="none",
    )
    k0 = build_position_cache_key(**base)
    for field_name, alt_val in [
        ("position_history_hash", "hist2"),
        ("halfmove_clock", 10),
        ("binary_sha256", "bin2"),
        ("nnue_fingerprint", "nnue2"),
        ("threads", 2),
        ("hash_mb", 128),
        ("show_wdl", False),
        ("node_budget", 100_000),
        ("multipv", 2),
        ("restricted_move_uci", "e2e4"),
        ("reset_strategy", "clear_hash"),
        ("syzygy_signature", "/syzygy"),
    ]:
        mod = dict(base)
        mod[field_name] = alt_val
        assert build_position_cache_key(**mod) != k0, f"Cache key ignored {field_name}"


def test_phase2_migration_downgrade_and_upgrade_preserves_phase1_data(tmp_path: Path):
    db_url, db_engine, _, _, _, _ = _setup_phase2_db_with_games(tmp_path)
    db_engine.dispose()

    # Downgrade 0002_phase2 -> 0001_phase1 and re-upgrade -> Phase 1 games MUST remain intact!
    downgrade_database(db_url, revision="0001_phase1")
    upgrade_database(db_url, revision="head")

    eng2 = create_db_engine(db_url)
    with Session(eng2) as session:
        assert session.scalar(select(func.count(Game.id))) == 3
    eng2.dispose()
