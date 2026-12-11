"""Integration tests for Phase 3 persistence, Alembic migration, incomplete-game
accuracy, model versioning, idempotent reclassification, and CLI commands.
"""

from __future__ import annotations

import json
from pathlib import Path

import chess
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chesslab.cli.main import main as cli_main
from chesslab.db.migrate import downgrade_database, upgrade_database
from chesslab.db.models import (
    AnalysisRun,
    ClassificationRun,
    Evaluation,
    Game,
    GameAccuracy,
    Job,
    Move,
    MoveClassification,
    Player,
)
from chesslab.db.session import create_db_engine
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.types import EngineFingerprintData, EngineLineResult, SearchResult
from chesslab.evaluation.classifier import (
    classify_game,
    compare_models_for_game,
    explain_move_classification,
    list_uncertain_or_missing,
)
from chesslab.evaluation.models import ModelDChessLabHybrid


class _FakeEngine:
    """Deterministic in-memory mock UCI engine for Phase 3 persistence tests."""

    def __init__(self, default_cp: int = 35) -> None:
        self.default_cp = default_cp
        self.threads = 1
        self.hash_mb = 64
        self.show_wdl = True
        self.syzygy_signature = "none"
        self.fingerprint = EngineFingerprintData(
            fingerprint_key="fake-engine-phase3-fp",
            engine_name="FakeStockfish",
            engine_version="19-mock",
            binary_path="/mock/stockfish",
            binary_sha256="a" * 64,
            nnue_file="nn-mock.nnue",
            nnue_embedded=True,
            nnue_sha256="b" * 64,
            platform_arch="arm64-mock",
            compiler_info="mock",
            supported_options={"Threads": {}, "Hash": {}, "UCI_ShowWDL": {}},
        )

    def start(self) -> None:
        return None

    def close(self) -> None:
        return None

    def restart(self) -> None:
        return None

    def analyze_position(
        self,
        board: chess.Board,
        *,
        node_budget: int,
        movetime_cap_ms: int,
        multipv: int = 1,
        root_move: chess.Move | None = None,
        reset_strategy: str = "ucinewgame",
    ) -> SearchResult:
        legal = list(board.legal_moves)
        chosen = root_move if root_move is not None else legal[0]
        cp = self.default_cp if root_move is None else self.default_cp - 40
        white_cp = cp if board.turn == chess.WHITE else -cp
        rw, rd, rl = (350, 500, 150) if root_move is None else (280, 500, 220)
        ww, wd, wl = (rw, rd, rl) if board.turn == chess.WHITE else (rl, rd, rw)
        line = EngineLineResult(
            multipv_rank=1,
            best_move_uci=chosen.uci(),
            score_type="cp",
            raw_score_cp=cp,
            raw_score_mate=None,
            white_score_cp=white_cp,
            white_score_mate=None,
            mover_score_cp=cp,
            mover_score_mate=None,
            raw_wdl_win=rw,
            raw_wdl_draw=rd,
            raw_wdl_loss=rl,
            white_wdl_win=ww,
            white_wdl_draw=wd,
            white_wdl_loss=wl,
            is_lowerbound=False,
            is_upperbound=False,
            pv_uci=chosen.uci(),
            pv_san=board.san(chosen),
            pv_is_legal=True,
            depth=16,
            seldepth=22,
            nodes=node_budget,
            nps=1_000_000,
            engine_time_ms=100,
            tbhits=0,
            hashfull=10,
        )
        return SearchResult(
            lines=(line,),
            requested_nodes=node_budget,
            movetime_cap_ms=movetime_cap_ms,
            wall_time_ms=100,
            reset_strategy=reset_strategy,
            restricted_move_uci=root_move.uci() if root_move is not None else None,
            stop_reason="nodes_limit",
            stop_reason_reliability="exact",
            is_time_capped=False,
            is_incomplete=False,
            is_terminal=False,
            terminal_type=None,
            claimable_draw_flags=(),
            cache_hit=False,
        )


def _seed_game_with_moves(engine, *, moves_uci: list[str]) -> int:
    with Session(engine) as session:
        p_white = Player(
            source="chesscom",
            player_key="uuid:w1",
            identity_source="uuid",
            username_current="WhiteP",
            username_lower="whitep",
            is_primary_user=True,
        )
        p_black = Player(
            source="chesscom",
            player_key="uuid:b1",
            identity_source="uuid",
            username_current="BlackP",
            username_lower="blackp",
            is_primary_user=False,
        )
        session.add_all([p_white, p_black])
        session.flush()

        board = chess.Board()
        game = Game(
            source="chesscom",
            source_game_key="uuid:phase3-test-game",
            identity_source="uuid",
            white_player_id=p_white.id,
            black_player_id=p_black.id,
            white_username_at_game="WhiteP",
            black_username_at_game="BlackP",
            white_result_raw="win",
            black_result_raw="resigned",
            termination_normalized="resigned",
            rules="chess",
            time_class="blitz",
            time_control_raw="300",
            rated=True,
            start_time_source="pgn",
            initial_setup_fen=chess.STARTING_FEN,
            ply_count=len(moves_uci),
            clock_semantics="live",
            parse_status="ok",
            analysis_eligible=True,
            raw_json="{}",
            raw_json_sha256="0" * 64,
        )
        session.add(game)
        session.flush()

        for ply_idx, uci in enumerate(moves_uci, start=1):
            mv = chess.Move.from_uci(uci)
            fen_before = board.fen()
            epd_before = " ".join(fen_before.split()[:4])
            san = board.san(mv)
            legal_cnt = board.legal_moves.count()
            is_cap = board.is_capture(mv)
            is_ep = board.is_en_passant(mv)
            is_castle = board.is_castling(mv)
            side = "white" if board.turn == chess.WHITE else "black"
            fullmove = board.fullmove_number
            halfmove = board.halfmove_clock
            board.push(mv)
            session.add(
                Move(
                    game_id=game.id,
                    ply=ply_idx,
                    fullmove_number=fullmove,
                    side_to_move=side,
                    san=san,
                    uci=uci,
                    fen_before=fen_before,
                    fen_after=board.fen(),
                    epd_before=epd_before,
                    position_history_hash=f"hist-{ply_idx}",
                    halfmove_clock_before=halfmove,
                    legal_moves_count=legal_cnt,
                    is_capture=is_cap,
                    is_check=board.is_check(),
                    is_checkmate=board.is_checkmate(),
                    is_castling=is_castle,
                    is_en_passant=is_ep,
                    promotion_piece=chess.piece_symbol(mv.promotion) if mv.promotion else None,
                )
            )
        session.commit()
        return game.id


FakeUciEngine = _FakeEngine


def _setup_analyzed_game(tmp_path: Path, *, pgn_moves: list[str] | None = None):
    db_url = f"sqlite:///{tmp_path / 'phase3.db'}"
    upgrade_database(db_url)
    engine = create_db_engine(db_url)
    moves = pgn_moves or [
        "e2e4", "e7e5",
        "g1f3", "b8c6",
        "f1b5", "a7a6",
        "b5a4", "g8f6",
        "e1g1", "f8e7",
    ]
    game_id = _seed_game_with_moves(engine, moves_uci=moves)
    fake_engine = FakeUciEngine(default_cp=35)
    summary = analyze_game(
        engine,
        fake_engine,
        game_id,
        profile_name="quick",
        adaptive_config=AdaptiveConfig(enabled=False),
        use_cache=False,
    )
    return db_url, engine, game_id, summary.analysis_run_id


def test_migration_upgrade_downgrade_roundtrip_preserves_phase1_and_phase2_data(tmp_path: Path):
    db_url = f"sqlite:///{tmp_path / 'mig_roundtrip.db'}"

    # Upgrade to Phase 2 first and seed Phase 1 + Phase 2 rows
    upgrade_database(db_url, revision="0002_phase2")
    engine = create_db_engine(db_url)
    try:
        game_id = _seed_game_with_moves(engine, moves_uci=["e2e4", "e7e5", "g1f3", "b8c6"])
        fake_engine = FakeUciEngine(default_cp=20)
        analyze_game(
            engine,
            fake_engine,
            game_id,
            profile_name="quick",
            adaptive_config=AdaptiveConfig(enabled=False),
            use_cache=False,
        )
        with Session(engine) as session:
            games_before = session.scalar(select(func.count(Game.id)))
            moves_before = session.scalar(select(func.count(Move.id)))
            evals_before = session.scalar(select(func.count(Evaluation.id)))
    finally:
        engine.dispose()

    # Upgrade to Phase 3 -> downgrade to Phase 2 -> upgrade back to Phase 3
    upgrade_database(db_url, revision="0003_phase3")
    downgrade_database(db_url, revision="0002_phase2")
    upgrade_database(db_url, revision="0003_phase3")

    engine2 = create_db_engine(db_url)
    try:
        with Session(engine2) as session:
            assert session.scalar(select(func.count(Game.id))) == games_before
            assert session.scalar(select(func.count(Move.id))) == moves_before
            assert session.scalar(select(func.count(Evaluation.id))) == evals_before
            assert session.scalar(select(func.count(ClassificationRun.id))) == 0
    finally:
        engine2.dispose()


def test_model_versioning_idempotency_and_layer1_immutability(tmp_path: Path):
    _, engine, game_id, run_id = _setup_analyzed_game(tmp_path)
    try:
        with Session(engine) as session:
            evals_snapshot_before = [
                (e.id, e.mover_score_cp, e.raw_cp_delta_mover, e.raw_wdl_win)
                for e in session.scalars(select(Evaluation).order_by(Evaluation.id.asc()))
            ]

        # Classify with all 4 models independently on the same AnalysisRun
        s_a = classify_game(engine, game_id, model_name="model_a_cpl")
        s_b = classify_game(engine, game_id, model_name="model_b_lichess")
        s_c = classify_game(engine, game_id, model_name="model_c_wdl")
        s_d = classify_game(engine, game_id, model_name="model_d_hybrid")

        assert len({s_a.classification_run_id, s_b.classification_run_id, s_c.classification_run_id, s_d.classification_run_id}) == 4
        assert all(not s.reused_existing for s in (s_a, s_b, s_c, s_d))
        assert all(s.is_complete_game is True and s.coverage_pct == 100.0 for s in (s_a, s_b, s_c, s_d))

        # Idempotent reclassification with identical model & config -> reuses existing run!
        s_d_again = classify_game(engine, game_id, model_name="model_d_hybrid")
        assert s_d_again.reused_existing is True
        assert s_d_again.classification_run_id == s_d.classification_run_id

        # Changed threshold config -> new config_fingerprint -> new ClassificationRun (never overwrites!)
        custom_model = ModelDChessLabHybrid(mistake_lt=18.0)
        s_d_custom = classify_game(engine, game_id, model_override=custom_model)
        assert s_d_custom.reused_existing is False
        assert s_d_custom.classification_run_id != s_d.classification_run_id
        assert s_d_custom.config_fingerprint != s_d.config_fingerprint

        # Verify Layer-1 Evaluation rows are 100% untouched!
        with Session(engine) as session:
            evals_snapshot_after = [
                (e.id, e.mover_score_cp, e.raw_cp_delta_mover, e.raw_wdl_win)
                for e in session.scalars(select(Evaluation).order_by(Evaluation.id.asc()))
            ]
            assert evals_snapshot_after == evals_snapshot_before
            # 5 ClassificationRuns, 10 moves each = 50 MoveClassifications, 8 GameAccuracies each = 40
            assert session.scalar(select(func.count(ClassificationRun.id))) == 5
            assert session.scalar(select(func.count(MoveClassification.id))) == 50
            assert session.scalar(select(func.count(GameAccuracy.id))) == 40
    finally:
        engine.dispose()


def test_incomplete_game_accuracy_and_follow_up_job_enqueue(tmp_path: Path):
    _, engine, game_id, run_id = _setup_analyzed_game(tmp_path)
    try:
        # Simulate a partially analyzed game: delete evaluations for plies 7..10 and mark run partial
        with Session(engine) as session:
            run = session.get(AnalysisRun, run_id)
            assert run is not None
            run.status = "interrupted"
            run.plies_completed = 6
            for ev in session.scalars(select(Evaluation).where(Evaluation.ply >= 7)):
                session.delete(ev)
            session.commit()

        summary = classify_game(
            engine,
            game_id,
            model_name="model_d_hybrid",
            analysis_run_id=run_id,
            enqueue_follow_up=True,
        )
        assert summary.status == "partial"
        assert summary.is_complete_game is False
        assert summary.insufficient_plies == 4
        assert summary.coverage_pct == 60.0
        assert summary.follow_up_job_id is not None

        # Verify all GameAccuracy rows explicitly flag `is_complete_game = False` & track excluded counts
        assert len(summary.accuracies) == 8  # 2 sides x 4 methods
        for acc in summary.accuracies:
            assert acc["is_complete_game"] is False
            assert acc["excluded_insufficient_plies"] == 2  # 2 white + 2 black missing

        # Verify follow-up job was persisted in SQLite `jobs` queue
        with Session(engine) as session:
            job = session.get(Job, summary.follow_up_job_id)
            assert job is not None
            assert job.game_id == game_id
            assert job.status == "queued"

        uncertain_rows = list_uncertain_or_missing(engine, game_id=game_id)
        assert len(uncertain_rows) == 4
        assert all(r["quality_status"] == "insufficient_data" for r in uncertain_rows)
    finally:
        engine.dispose()


def test_phase3_cli_commands_end_to_end(tmp_path: Path, capsys):
    db_url, engine, game_id, _ = _setup_analyzed_game(tmp_path)
    engine.dispose()

    # 1. list-models
    assert cli_main(["--db-url", db_url, "list-models"]) == 0
    out_models = json.loads(capsys.readouterr().out)
    names = {m["model_name"] for m in out_models["models"]}
    assert {"model_a_cpl", "model_b_lichess", "model_c_wdl", "model_d_hybrid"}.issubset(names)

    # 2. classify-game
    assert cli_main(["--db-url", db_url, "classify-game", "--game-id", str(game_id), "--model", "model_d_hybrid"]) == 0
    out_cg = json.loads(capsys.readouterr().out)
    assert out_cg["game_id"] == game_id
    assert out_cg["is_complete_game"] is True

    # 3. classify-games
    assert cli_main(["--db-url", db_url, "classify-games", "--models", "model_a_cpl,model_b_lichess"]) == 0
    out_cgs = json.loads(capsys.readouterr().out)
    assert out_cgs["count"] == 2

    # 4. compare-models
    assert cli_main(["--db-url", db_url, "compare-models", "--game-id", str(game_id)]) == 0
    out_cmp = json.loads(capsys.readouterr().out)
    assert set(out_cmp["models"].keys()) == {"model_a_cpl", "model_b_lichess", "model_c_wdl", "model_d_hybrid"}

    # 5. show-accuracy
    assert cli_main(["--db-url", db_url, "show-accuracy", "--game-id", str(game_id), "--model", "model_d_hybrid"]) == 0
    out_acc = json.loads(capsys.readouterr().out)
    assert len(out_acc["accuracies"]) == 8

    # 6. explain-classification
    assert cli_main(["--db-url", db_url, "explain-classification", "--game-id", str(game_id), "--ply", "1", "--model", "model_d_hybrid"]) == 0
    out_exp = json.loads(capsys.readouterr().out)
    assert out_exp["ply"] == 1
    assert len(out_exp["used_evaluation_ids"]) >= 1

    # 7. list-uncertain
    assert cli_main(["--db-url", db_url, "list-uncertain", "--game-id", str(game_id)]) == 0
    out_unc = json.loads(capsys.readouterr().out)
    assert out_unc["count"] == 0
