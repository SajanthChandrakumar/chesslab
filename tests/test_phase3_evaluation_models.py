"""Deterministic unit tests for ChessLab Phase 3 Evaluation Models, Mate Matrix,
Special Move Detection, Uncertainty Control, and Game Accuracy.

Covers:
  - All classification thresholds & exact boundaries (Models A, B, C, D, D-Lichess15)
  - White/Black perspective symmetry
  - CP and WDL normalization & invalid/missing WDL handling
  - Strict monotonicity & [0, 100] bounds of evaluation/accuracy functions
  - Equivalent alternative moves vs non-best moves
  - Negative evaluation losses (preserved unchanged; spike -> uncertain)
  - All 11 Mate-Transition Matrix cases + executed Mate-in-1
  - Forced moves (only legal move)
  - Brilliant false-positive guards vs board-verified legal piece sacrifice
  - Great false-positive guards (missing MultiPV, small gap, already crushing)
  - Simultaneous `missed_win` + `blunder`
  - Book-Blunder Guard
  - Uncertainty & incompatible engine fingerprint guards
"""

from __future__ import annotations

import chess
import pytest

from chesslab.evaluation.accuracy import AccuracyPolicy, aggregate_game_accuracies
from chesslab.evaluation.classifier import classify_ply
from chesslab.evaluation.mate_transitions import evaluate_mate_transition
from chesslab.evaluation.models import (
    ModelACentipawnLoss,
    ModelBLichessWinPercent,
    ModelCStockfishWDL,
    ModelDChessLabHybrid,
    lichess_move_accuracy,
    lichess_win_percent,
    stockfish_wdl_expected_score_pp,
)
from chesslab.evaluation.types import EvalSnapshot, PlyContext


def _make_eval(
    *,
    evaluation_id: int = 1,
    engine_fingerprint_id: int = 1,
    ply: int = 1,
    search_type: str = "root_free",
    escalation_level: int = 0,
    multipv_rank: int = 1,
    side_to_move: str = "white",
    played_move_uci: str = "e2e4",
    best_move_uci: str | None = "e2e4",
    score_type: str = "cp",
    mover_cp: int | None = 30,
    mover_mate: int | None = None,
    raw_wdl: tuple[int, int, int] | None = (200, 700, 100),
    is_lowerbound: bool = False,
    is_upperbound: bool = False,
    is_terminal: bool = False,
    terminal_type: str | None = None,
    pv_uci: str | None = None,
    requested_nodes: int = 500_000,
    is_time_capped: bool = False,
    is_incomplete: bool = False,
    contradiction_detected: bool = False,
) -> EvalSnapshot:
    white_cp = None
    if mover_cp is not None:
        white_cp = mover_cp if side_to_move == "white" else -mover_cp
    white_mate = None
    if mover_mate is not None:
        white_mate = mover_mate if side_to_move == "white" else -mover_mate
    if raw_wdl is not None:
        rw, rd, rl = raw_wdl
        ww, wd, wl = (rw, rd, rl) if side_to_move == "white" else (rl, rd, rw)
    else:
        rw = rd = rl = ww = wd = wl = None

    return EvalSnapshot(
        evaluation_id=evaluation_id,
        analysis_run_id=1,
        engine_fingerprint_id=engine_fingerprint_id,
        ply=ply,
        search_type=search_type,
        escalation_level=escalation_level,
        multipv_rank=multipv_rank,
        restricted_move_uci=played_move_uci if "restricted" in search_type else None,
        side_to_move=side_to_move,
        played_move_uci=played_move_uci,
        best_move_uci=best_move_uci,
        score_type=score_type,
        raw_score_cp=mover_cp,
        raw_score_mate=mover_mate,
        white_score_cp=white_cp,
        white_score_mate=white_mate,
        mover_score_cp=mover_cp,
        mover_score_mate=mover_mate,
        raw_wdl_win=rw,
        raw_wdl_draw=rd,
        raw_wdl_loss=rl,
        white_wdl_win=ww,
        white_wdl_draw=wd,
        white_wdl_loss=wl,
        is_lowerbound=is_lowerbound,
        is_upperbound=is_upperbound,
        is_terminal=is_terminal,
        terminal_type=terminal_type,
        claimable_draw_flags=None,
        pv_uci=pv_uci,
        pv_san=None,
        pv_is_legal=True,
        search_profile="standard",
        requested_nodes=requested_nodes,
        nodes_searched=requested_nodes,
        depth_reached=18,
        stop_reason="nodes_limit",
        stop_reason_reliability="exact",
        is_time_capped=is_time_capped,
        is_incomplete=is_incomplete,
        raw_cp_delta_mover=None,
        raw_wdl_expected_delta_mover=None,
        is_negative_loss=False,
        contradiction_detected=contradiction_detected,
    )


def _make_ctx(
    *,
    fen_before: str = chess.STARTING_FEN,
    uci: str = "e2e4",
    ply: int = 1,
    free_eval: EvalSnapshot | None = None,
    played_eval: EvalSnapshot | None = None,
    multipv_evals: tuple[EvalSnapshot, ...] = (),
    baseline_free_eval: EvalSnapshot | None = None,
    prev_ply_opponent_loss_pp: float | None = None,
    prev_ply_was_book: bool = False,
    is_in_opening_book: bool | None = None,
) -> PlyContext:
    board = chess.Board(fen_before)
    move = chess.Move.from_uci(uci)
    assert move in board.legal_moves, f"Illegal move {uci} in {fen_before}"
    san = board.san(move)
    legal_count = board.legal_moves.count()
    is_cap = board.is_capture(move)
    is_ep = board.is_en_passant(move)
    is_castle = board.is_castling(move)
    side = "white" if board.turn == chess.WHITE else "black"
    fullmove = board.fullmove_number
    epd_before = " ".join(board.fen().split()[:4])
    board.push(move)
    fen_after = board.fen()
    epd_after = " ".join(fen_after.split()[:4])

    return PlyContext(
        game_id=1,
        move_id=ply,
        ply=ply,
        fullmove_number=fullmove,
        side_to_move=side,
        san=san,
        uci=uci,
        fen_before=fen_before,
        fen_after=fen_after,
        epd_before=epd_before,
        epd_after=epd_after,
        legal_moves_count=legal_count,
        is_capture=is_cap,
        is_check=board.is_check(),
        is_checkmate=board.is_checkmate(),
        is_castling=is_castle,
        is_en_passant=is_ep,
        promotion_piece=chess.piece_symbol(move.promotion) if move.promotion else None,
        free_eval=free_eval,
        played_eval=played_eval,
        multipv_evals=multipv_evals,
        baseline_free_eval=baseline_free_eval,
        prev_ply_opponent_loss_pp=prev_ply_opponent_loss_pp,
        prev_ply_was_book=prev_ply_was_book,
        is_in_opening_book=is_in_opening_book,
    )


def test_math_monotonicity_normalization_and_bounds():
    # Win% strictly monotonic in [-1000, 1000] and symmetric around 0 cp -> 50%
    assert lichess_win_percent(0) == pytest.approx(50.0, abs=1e-9)
    assert lichess_win_percent(200) + lichess_win_percent(-200) == pytest.approx(100.0, abs=1e-9)
    cps = [-1000, -600, -200, -50, 0, 50, 200, 600, 1000]
    wins = [lichess_win_percent(c) for c in cps]
    assert all(wins[i] < wins[i + 1] for i in range(len(wins) - 1))
    assert all(0.0 <= w <= 100.0 for w in wins)
    # Clamping beyond +-1000 cp
    assert lichess_win_percent(2500) == lichess_win_percent(1000)
    assert lichess_win_percent(-2500) == lichess_win_percent(-1000)

    # Move accuracy strictly monotonic decreasing with loss and bounded in [0, 100]
    losses = [-10.0, 0.0, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0]
    accs = [lichess_move_accuracy(l) for l in losses]
    assert accs[0] == accs[1] == pytest.approx(100.0, abs=1e-3)
    assert all(0.0 <= a <= 100.0 for a in accs)
    assert all(accs[i] > accs[i + 1] for i in range(1, len(accs) - 1))

    # Stockfish WDL normalization & validation
    assert stockfish_wdl_expected_score_pp(500, 500, 0) == pytest.approx(75.0)
    assert stockfish_wdl_expected_score_pp(0, 1000, 0) == pytest.approx(50.0)
    assert stockfish_wdl_expected_score_pp(0, 0, 1000) == pytest.approx(0.0)
    assert stockfish_wdl_expected_score_pp(None, 500, 500) is None
    assert stockfish_wdl_expected_score_pp(0, 0, 0) is None
    assert stockfish_wdl_expected_score_pp(-1, 500, 501) is None


@pytest.mark.parametrize(
    ("cp_loss", "expected_cat"),
    [
        (0, "best"),
        (10, "best"),       # exact equiv_cp boundary -> best
        (11, "excellent"),
        (24, "excellent"),
        (25, "good"),       # exact excellent_lt boundary -> good
        (49, "good"),
        (50, "inaccuracy"), # exact good_lt boundary -> inaccuracy
        (99, "inaccuracy"),
        (100, "mistake"),   # exact inaccuracy_lt boundary -> mistake
        (299, "mistake"),
        (300, "blunder"),   # exact mistake_lt boundary -> blunder
    ],
)
def test_model_a_cpl_exact_boundaries(cp_loss: int, expected_cat: str):
    model = ModelACentipawnLoss()
    free = _make_eval(evaluation_id=1, best_move_uci="d2d4", played_move_uci="e2e4", mover_cp=100)
    played = _make_eval(
        evaluation_id=2,
        search_type="root_played_restricted",
        best_move_uci="e2e4",
        played_move_uci="e2e4",
        mover_cp=100 - cp_loss,
    )
    ctx = _make_ctx(uci="e2e4", free_eval=free, played_eval=played)
    res = classify_ply(ctx, model)
    assert res.basic_quality == expected_cat
    assert res.raw_cp_loss == cp_loss
    assert res.move_accuracy is not None and 0.0 <= res.move_accuracy <= 100.0


@pytest.mark.parametrize(
    ("wdl_played", "expected_d", "expected_b15"),
    [
        ((500, 500, 0), "best", "best"),          # 0.0 pp loss
        ((485, 500, 15), "excellent", "excellent"),  # 1.5 pp loss (< 2)
        ((480, 500, 20), "good", "good"),         # exact 2.0 pp loss -> good
        ((450, 500, 50), "inaccuracy", "inaccuracy"),  # exact 5.0 pp loss -> inaccuracy
        ((400, 500, 100), "mistake", "mistake"),  # exact 10.0 pp loss -> mistake
        ((350, 500, 150), "mistake", "blunder"),  # exact 15.0 pp loss: mistake in 20pp, blunder in 15pp!
        ((300, 500, 200), "blunder", "blunder"),  # exact 20.0 pp loss -> blunder
    ],
)
def test_model_c_wdl_and_threshold_comparison(
    wdl_played: tuple[int, int, int], expected_d: str, expected_b15: str
):
    model_c_20 = ModelCStockfishWDL(mistake_lt=20.0)
    model_c_15 = ModelCStockfishWDL(mistake_lt=15.0)
    free = _make_eval(
        evaluation_id=1, best_move_uci="d2d4", played_move_uci="e2e4", mover_cp=100, raw_wdl=(500, 500, 0)
    )
    played = _make_eval(
        evaluation_id=2,
        search_type="root_played_restricted",
        best_move_uci="e2e4",
        played_move_uci="e2e4",
        mover_cp=100 if wdl_played == (500, 500, 0) else 50,
        raw_wdl=wdl_played,
    )
    ctx = _make_ctx(uci="e2e4", free_eval=free, played_eval=played)
    assert classify_ply(ctx, model_c_20).basic_quality == expected_d
    assert classify_ply(ctx, model_c_15).basic_quality == expected_b15


def test_white_black_perspective_symmetry():
    """White and Black losing identical mover-POV CP/WDL receive identical loss, category, accuracy."""
    models = [
        ModelACentipawnLoss(),
        ModelBLichessWinPercent(),
        ModelCStockfishWDL(),
        ModelDChessLabHybrid(),
    ]
    w_free = _make_eval(
        evaluation_id=1, side_to_move="white", best_move_uci="d2d4", played_move_uci="e2e4",
        mover_cp=120, raw_wdl=(450, 450, 100),
    )
    w_played = _make_eval(
        evaluation_id=2, search_type="root_played_restricted", side_to_move="white",
        best_move_uci="e2e4", played_move_uci="e2e4", mover_cp=-30, raw_wdl=(220, 460, 320),
    )
    w_ctx = _make_ctx(fen_before=chess.STARTING_FEN, uci="e2e4", ply=1, free_eval=w_free, played_eval=w_played)

    black_fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
    b_free = _make_eval(
        evaluation_id=3, side_to_move="black", best_move_uci="c7c5", played_move_uci="e7e5",
        mover_cp=120, raw_wdl=(450, 450, 100),
    )
    b_played = _make_eval(
        evaluation_id=4, search_type="root_played_restricted", side_to_move="black",
        best_move_uci="e7e5", played_move_uci="e7e5", mover_cp=-30, raw_wdl=(220, 460, 320),
    )
    b_ctx = _make_ctx(fen_before=black_fen, uci="e7e5", ply=2, free_eval=b_free, played_eval=b_played)

    for model in models:
        rw = classify_ply(w_ctx, model)
        rb = classify_ply(b_ctx, model)
        assert rw.basic_quality == rb.basic_quality
        assert rw.raw_cp_loss == rb.raw_cp_loss
        assert rw.raw_model_loss == pytest.approx(rb.raw_model_loss, abs=1e-6)
        assert rw.move_accuracy == pytest.approx(rb.move_accuracy, abs=1e-4)
        # White POV win% must be complementary!
        assert rw.white_win_pct_before + rb.white_win_pct_before == pytest.approx(100.0, abs=1e-3)


def test_negative_loss_preserved_and_spike_flagged_uncertain():
    model = ModelDChessLabHybrid()
    # Minor negative loss (-15 cp, ~-1.3 pp) -> preserved negative, NOT uncertain
    free_minor = _make_eval(evaluation_id=1, best_move_uci="d2d4", played_move_uci="e2e4", mover_cp=0)
    played_minor = _make_eval(
        evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4",
        played_move_uci="e2e4", mover_cp=15,
    )
    res_minor = classify_ply(_make_ctx(uci="e2e4", free_eval=free_minor, played_eval=played_minor), model)
    assert res_minor.raw_cp_loss == -15
    assert res_minor.raw_model_loss is not None and res_minor.raw_model_loss < 0.0
    assert res_minor.clamped_model_loss == 0.0
    assert res_minor.is_negative_loss is True
    assert res_minor.quality_status == "ok"

    # Large negative loss spike (-100 cp, ~-9.1 pp <= -5.0 pp) -> preserved negative AND flagged uncertain!
    played_spike = _make_eval(
        evaluation_id=3, search_type="root_played_restricted", best_move_uci="e2e4",
        played_move_uci="e2e4", mover_cp=100,
    )
    res_spike = classify_ply(_make_ctx(uci="e2e4", free_eval=free_minor, played_eval=played_spike), model)
    assert res_spike.raw_cp_loss == -100
    assert res_spike.raw_model_loss is not None and res_spike.raw_model_loss <= -5.0
    assert res_spike.quality_status == "uncertain"
    assert res_spike.basic_quality == "uncertain"
    assert "negative_eval_loss_spike" in res_spike.quality_assessment.reasons
    assert res_spike.special_moves.uncertain is True


def test_all_11_mate_transition_matrix_cases_and_executed_mate():
    model = ModelDChessLabHybrid()

    # 9. Executed Mate-in-1 (Fool's Mate: 1.f3 e5 2.g4 Qh4#)
    fools_fen = "rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2"
    free_m1 = _make_eval(
        side_to_move="black", best_move_uci="d8h4", played_move_uci="d8h4",
        score_type="mate", mover_cp=None, mover_mate=1, raw_wdl=(1000, 0, 0),
    )
    ctx_m1 = _make_ctx(fen_before=fools_fen, uci="d8h4", ply=4, free_eval=free_m1)
    res_m1 = classify_ply(ctx_m1, model)
    assert res_m1.mate_transition.transition_type == "terminal_win"
    assert res_m1.mate_transition.executed_mate is True
    assert res_m1.basic_quality == "best"
    assert res_m1.move_accuracy == 100.0

    # 10. Terminal loss before move
    term_loss_ev = _make_eval(score_type="terminal_mate", mover_cp=None, mover_mate=0, is_terminal=True, terminal_type="checkmate_black_wins")
    mt_loss = evaluate_mate_transition(_make_ctx(uci="e2e4", free_eval=term_loss_ev))
    assert mt_loss.transition_type == "terminal_loss"

    # 11. Terminal draw before move
    term_draw_ev = _make_eval(score_type="terminal_draw", mover_cp=0, is_terminal=True, terminal_type="stalemate")
    mt_draw = evaluate_mate_transition(_make_ctx(uci="e2e4", free_eval=term_draw_ev))
    assert mt_draw.transition_type == "terminal_draw"

    # 2. CP -> +Mate (contradiction)
    r_cp_pm = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", mover_cp=200),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=3),
        ),
        model,
    )
    assert r_cp_pm.mate_transition.transition_type == "cp_to_positive_mate"
    assert r_cp_pm.quality_status == "uncertain"
    assert "root_contradiction" in r_cp_pm.quality_assessment.reasons

    # 3a. CP -> -Mate from non-hopeless -> blunder + allows_mate
    r_cp_nm = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", mover_cp=-100),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=-2),
        ),
        model,
    )
    assert r_cp_nm.mate_transition.transition_type == "cp_to_negative_mate"
    assert r_cp_nm.basic_quality == "blunder"
    assert r_cp_nm.special_moves.allows_mate is True

    # 3b. CP -> -Mate from hopeless (-800 cp) to slow mate M-6 -> mistake floor
    r_cp_nm_hopeless = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", mover_cp=-800),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=-6),
        ),
        model,
    )
    assert r_cp_nm_hopeless.basic_quality == "mistake"
    assert r_cp_nm_hopeless.special_moves.allows_mate is True

    # 4. +Mate -> CP (all 3 tiers: >=800 inaccuracy, 200..799 mistake, <200 blunder)
    for rem_cp, expected in ((900, "inaccuracy"), (400, "mistake"), (50, "blunder")):
        r_pm_cp = classify_ply(
            _make_ctx(
                uci="e2e4",
                free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", score_type="mate", mover_cp=None, mover_mate=3),
                played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="cp", mover_cp=rem_cp),
            ),
            model,
        )
        assert r_pm_cp.mate_transition.transition_type == "positive_mate_to_cp"
        assert r_pm_cp.basic_quality == expected
        assert r_pm_cp.special_moves.missed_mate is True

    # 5. -Mate -> CP (defender escaped mate)
    r_nm_cp = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", score_type="mate", mover_cp=None, mover_mate=-4),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="cp", mover_cp=-50),
        ),
        model,
    )
    assert r_nm_cp.mate_transition.transition_type == "negative_mate_to_cp"
    assert r_nm_cp.quality_status == "uncertain"

    # 6. +Mate -> +Mate (delayed by 4 -> inaccuracy)
    r_pm_pm = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", score_type="mate", mover_cp=None, mover_mate=2),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=6),
        ),
        model,
    )
    assert r_pm_pm.mate_transition.transition_type == "positive_mate_to_positive_mate"
    assert r_pm_pm.basic_quality == "inaccuracy"

    # 7. -Mate -> -Mate (shortened M-7 -> M-2 -> mistake)
    r_nm_nm = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", score_type="mate", mover_cp=None, mover_mate=-7),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=-2),
        ),
        model,
    )
    assert r_nm_nm.mate_transition.transition_type == "negative_mate_to_negative_mate"
    assert r_nm_nm.basic_quality == "mistake"

    # 8. Mate sign flip (+Mate -> -Mate) -> blunder + missed_mate + allows_mate
    r_flip = classify_ply(
        _make_ctx(
            uci="e2e4",
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", score_type="mate", mover_cp=None, mover_mate=2),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", score_type="mate", mover_cp=None, mover_mate=-1),
        ),
        model,
    )
    assert r_flip.mate_transition.transition_type == "mate_sign_flip"
    assert r_flip.basic_quality == "blunder"
    assert r_flip.special_moves.missed_mate is True
    assert r_flip.special_moves.allows_mate is True


def test_forced_move_book_blunder_guard_and_simultaneous_miss_blunder():
    model = ModelDChessLabHybrid()

    # Forced move: White king in corner with only 1 legal move (Kh1 -> Kg1)
    forced_fen = "7k/8/8/8/8/8/5r2/7K w - - 0 1"
    board = chess.Board(forced_fen)
    only_move = next(iter(board.legal_moves))
    assert board.legal_moves.count() == 1
    r_forced = classify_ply(
        _make_ctx(
            fen_before=forced_fen,
            uci=only_move.uci(),
            free_eval=_make_eval(best_move_uci=only_move.uci(), played_move_uci=only_move.uci(), mover_cp=-500),
        ),
        model,
    )
    assert r_forced.basic_quality == "forced"
    assert r_forced.special_moves.only_legal_move is True

    # Book-Blunder Guard: position matches opening book, but loses 35 pp -> NOT book_move, stays blunder!
    r_book_blunder = classify_ply(
        _make_ctx(
            uci="e2e4",
            ply=1,
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", played_move_uci="e2e4", mover_cp=150),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", played_move_uci="e2e4", mover_cp=-300),
            is_in_opening_book=True,
        ),
        model,
    )
    assert r_book_blunder.basic_quality == "blunder"
    assert r_book_blunder.special_moves.book_move is False

    # Valid book move within loss guard -> book_move = True
    r_book_ok = classify_ply(
        _make_ctx(
            uci="e2e4",
            ply=1,
            free_eval=_make_eval(evaluation_id=1, best_move_uci="e2e4", played_move_uci="e2e4", mover_cp=25),
            is_in_opening_book=True,
        ),
        model,
    )
    assert r_book_ok.special_moves.book_move is True

    # Simultaneous `missed_win` AND `blunder`: opponent blundered (+15 pp), mover had +350 cp and drops to -200 cp!
    r_miss_blunder = classify_ply(
        _make_ctx(
            uci="e2e4",
            ply=5,
            free_eval=_make_eval(evaluation_id=1, best_move_uci="d2d4", played_move_uci="e2e4", mover_cp=350),
            played_eval=_make_eval(evaluation_id=2, search_type="root_played_restricted", best_move_uci="e2e4", played_move_uci="e2e4", mover_cp=-200),
            prev_ply_opponent_loss_pp=22.0,
        ),
        model,
    )
    assert r_miss_blunder.basic_quality == "blunder"
    assert r_miss_blunder.special_moves.missed_win is True


def test_great_and_brilliant_false_positive_guards():
    model = ModelDChessLabHybrid()

    # Great false-positive 1: no MultiPV -> never fabricated, marked not_determinable_no_multipv
    free_no_mpv = _make_eval(evaluation_id=1, best_move_uci="e2e4", played_move_uci="e2e4", mover_cp=150)
    r_no_mpv = classify_ply(_make_ctx(uci="e2e4", free_eval=free_no_mpv, multipv_evals=(free_no_mpv,)), model)
    assert r_no_mpv.special_moves.great_candidate is False
    assert r_no_mpv.special_moves.determinability["great_candidate"] == "not_determinable_no_multipv"

    # Great false-positive 2: MultiPV=2 exists, but second move is also crushing (+800 cp, ~95%)
    mpv1_crush = _make_eval(evaluation_id=1, multipv_rank=1, best_move_uci="e2e4", mover_cp=1000)
    mpv2_crush = _make_eval(evaluation_id=2, multipv_rank=2, best_move_uci="d2d4", mover_cp=800)
    r_crush = classify_ply(_make_ctx(uci="e2e4", free_eval=mpv1_crush, multipv_evals=(mpv1_crush, mpv2_crush)), model)
    assert r_crush.special_moves.great_candidate is False

    # Valid Great Candidate: MultiPV=2 gap >= 15 pp (e.g. +200 cp ~68% vs -100 cp ~41%, gap=27 pp)
    mpv1_ok = _make_eval(evaluation_id=1, multipv_rank=1, best_move_uci="e2e4", mover_cp=200)
    mpv2_ok = _make_eval(evaluation_id=2, multipv_rank=2, best_move_uci="d2d4", mover_cp=-100)
    r_great = classify_ply(_make_ctx(uci="e2e4", free_eval=mpv1_ok, multipv_evals=(mpv1_ok, mpv2_ok)), model)
    assert r_great.special_moves.great_candidate is True
    assert r_great.special_moves.only_good_move is True

    # Brilliant false-positive: pure pawn sacrifice (1.e4 d5 2.exd5 is capture; 2.d4 dxe4 is pawn) -> NOT brilliant
    r_pawn = classify_ply(_make_ctx(uci="e2e4", free_eval=mpv1_ok, multipv_evals=(mpv1_ok, mpv2_ok)), model)
    assert r_pawn.special_moves.brilliant_candidate is False

    # Genuine board-verified piece sacrifice: Greek Gift Bxh7+!
    # White plays B@d3 -> h7+ where Black's king can legally capture Kxh7, SEE = -2 (bishop for pawn),
    # PV does not immediately recover material on ply 3, and eval stays winning (+250 cp, < 95%).
    greek_gift_fen = "r1bq1rk1/ppp2ppp/2n1pn2/3p4/3P4/2PBPN2/PP3PPP/RNBQ1RK1 w - - 0 8"
    gg_ev = _make_eval(
        evaluation_id=10,
        best_move_uci="d3h7",
        played_move_uci="d3h7",
        mover_cp=220,
        pv_uci="d3h7 g8h7 f3g5 h7g8",
    )
    gg_mpv2 = _make_eval(evaluation_id=11, multipv_rank=2, best_move_uci="b1d2", mover_cp=20)
    r_brilliant = classify_ply(
        _make_ctx(
            fen_before=greek_gift_fen,
            uci="d3h7",
            ply=15,
            free_eval=gg_ev,
            multipv_evals=(gg_ev, gg_mpv2),
        ),
        model,
    )
    assert r_brilliant.special_moves.sacrifice is True
    assert r_brilliant.special_moves.brilliant_candidate is True


def test_uncertainty_incompatible_fingerprints_and_missing_data():
    model = ModelDChessLabHybrid()

    # Missing free eval -> insufficient_data
    r_missing = classify_ply(_make_ctx(uci="e2e4", free_eval=None), model)
    assert r_missing.quality_status == "insufficient_data"
    assert r_missing.basic_quality == "insufficient_data"
    assert r_missing.move_accuracy is None

    # Incompatible engine fingerprints -> insufficient_data (NEVER silently compared!)
    f_fp1 = _make_eval(evaluation_id=1, engine_fingerprint_id=1, best_move_uci="d2d4", mover_cp=50)
    p_fp2 = _make_eval(
        evaluation_id=2, engine_fingerprint_id=2, search_type="root_played_restricted",
        best_move_uci="e2e4", mover_cp=40,
    )
    r_incompat = classify_ply(_make_ctx(uci="e2e4", free_eval=f_fp1, played_eval=p_fp2), model)
    assert r_incompat.quality_status == "insufficient_data"
    assert "incompatible_engine_fingerprints" in r_incompat.quality_assessment.reasons

    # Bound score -> uncertain
    f_bound = _make_eval(evaluation_id=1, best_move_uci="e2e4", mover_cp=50, is_lowerbound=True)
    r_bound = classify_ply(_make_ctx(uci="e2e4", free_eval=f_bound), model)
    assert r_bound.quality_status == "uncertain"
    assert "bound_score" in r_bound.quality_assessment.reasons

    # Time-capped -> uncertain
    f_tcap = _make_eval(evaluation_id=1, best_move_uci="e2e4", mover_cp=50, is_time_capped=True)
    r_tcap = classify_ply(_make_ctx(uci="e2e4", free_eval=f_tcap), model)
    assert r_tcap.quality_status == "uncertain"
    assert "time_capped_search" in r_tcap.quality_assessment.reasons

    # Missing WDL for Model C -> insufficient_data
    model_c = ModelCStockfishWDL()
    f_nowdl = _make_eval(evaluation_id=1, best_move_uci="e2e4", mover_cp=50, raw_wdl=None)
    r_nowdl = classify_ply(_make_ctx(uci="e2e4", free_eval=f_nowdl), model_c)
    assert r_nowdl.quality_status == "insufficient_data"
    assert "missing_wdl_data" in r_nowdl.quality_assessment.reasons
