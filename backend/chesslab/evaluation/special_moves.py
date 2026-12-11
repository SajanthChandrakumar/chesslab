"""Conservative, board-verified Special Move Detection (Phase 3).

Design principles:
  - Strictly separated from basic move quality (`best`/`excellent`/`good`/`inaccuracy`/`mistake`/`blunder`).
  - Never fabricates `brilliant_candidate` or `great_candidate` when MultiPV or search quality is lacking.
  - Every `sacrifice` / `brilliant_candidate` check is backed by legal chess moves on `chess.Board`,
    using SEE only as a supplementary indicator alongside counter-capture & legal PV recovery checks.
  - `book_move` enforces a strict Book-Blunder Guard: a known bad move is NEVER exempted from
    error classification.
  - `missed_win` can coexist with `blunder` or `mistake` (separate dimensions: objective quality vs
    missed opportunity).
"""

from __future__ import annotations

from typing import Any

import chess

from chesslab.evaluation.models import eval_to_mover_win_pct
from chesslab.evaluation.types import (
    EvalSnapshot,
    MateTransitionResult,
    PlyContext,
    QualityAssessment,
    SpecialMoveAssessment,
)

PIECE_VALUES: dict[int, int] = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}


def static_exchange_eval(board_before: chess.Board, move: chess.Move) -> int:
    """Compute a simple pin-aware Static Exchange Evaluation (SEE) on the target square.

    Returns net material gain/loss in pawn units from the moving side's perspective.
    Negative values indicate the moved piece loses material on the target square if
    the opponent captures optimally. Used strictly as a supplementary indicator,
    NEVER as sole proof of a brilliant sacrifice.
    """
    if move not in board_before.legal_moves:
        return 0

    mover_color = board_before.turn
    target_sq = move.to_square

    # Initial capture value (if any)
    captured_piece = board_before.piece_at(target_sq)
    if captured_piece is not None:
        initial_gain = PIECE_VALUES.get(captured_piece.piece_type, 0)
    elif board_before.is_en_passant(move):
        initial_gain = 1
    else:
        initial_gain = 0

    sim = board_before.copy(stack=False)
    sim.push(move)

    gains = [initial_gain]
    while True:
        # Find least-valuable legal capture onto `target_sq`
        captures = [
            m
            for m in sim.legal_moves
            if m.to_square == target_sq and sim.is_capture(m)
        ]
        if not captures:
            break

        def _attacker_val(m: chess.Move) -> int:
            p = sim.piece_at(m.from_square)
            return PIECE_VALUES.get(p.piece_type, 100) if p is not None else 100

        best_cap = min(captures, key=_attacker_val)
        victim = sim.piece_at(target_sq)
        victim_val = PIECE_VALUES.get(victim.piece_type, 0) if victim is not None else 0
        gains.append(victim_val - gains[-1])
        sim.push(best_cap)
        if victim is not None and victim.piece_type == chess.KING:
            break

    # Negamax stand-pat backwards
    for idx in range(len(gains) - 1, 0, -1):
        gains[idx - 1] = -max(-gains[idx - 1], gains[idx])

    # Ensure sign is always from original mover_color perspective
    assert board_before.turn == mover_color
    return gains[0]


def _material_balance(board: chess.Board, side: chess.Color) -> int:
    """Return total non-king material advantage for `side` in pawn units."""
    total = 0
    for piece_type, val in PIECE_VALUES.items():
        if piece_type == chess.KING:
            continue
        total += val * (
            len(board.pieces(piece_type, side))
            - len(board.pieces(piece_type, not side))
        )
    return total


def _verify_legal_sacrifice(
    ctx: PlyContext,
    eval_with_pv: EvalSnapshot | None,
) -> tuple[bool, dict[str, Any]]:
    """Conservatively verify a non-trivial piece sacrifice using legal moves & PV recovery check.

    Requires ALL of:
      1. Moved piece is a minor/major piece (N, B, R, Q — never a pure pawn move).
      2. SEE on target square is <= -2 (supplementary indicator: loses at least 2 pawn units).
      3. Opponent has at least one legal capture on the moved piece's destination square.
      4. Along the legal PV (if present) or after opponent's cheapest legal recapture, mover
         does NOT trivially regain equal/greater material immediately on the very next ply
         (eliminating normal equal trades and simple tactical recaptures).
    """
    try:
        board_before = chess.Board(ctx.fen_before)
        move = chess.Move.from_uci(ctx.uci)
    except ValueError:
        return False, {"reason": "invalid_fen_or_uci"}

    if move not in board_before.legal_moves:
        return False, {"reason": "illegal_move"}

    moved_piece = board_before.piece_at(move.from_square)
    if moved_piece is None or moved_piece.piece_type in (chess.PAWN, chess.KING):
        return False, {"reason": "not_piece_sacrifice"}

    mover_color = board_before.turn
    see_score = static_exchange_eval(board_before, move)
    if see_score > -2:
        return False, {"reason": "see_not_negative_enough", "see": see_score}

    # Verify opponent can actually legally capture the moved piece on `move.to_square`
    board_after = board_before.copy(stack=False)
    board_after.push(move)
    opp_captures = [
        m
        for m in board_after.legal_moves
        if m.to_square == move.to_square and board_after.is_capture(m)
    ]
    if not opp_captures:
        return False, {"reason": "no_legal_opponent_capture", "see": see_score}

    mat_before = _material_balance(board_before, mover_color)

    # Check legal PV (if available and legal) to verify material is not trivially recovered in 1 reply
    pv_verified_moves: list[str] = []
    if eval_with_pv is not None and eval_with_pv.pv_uci and eval_with_pv.pv_is_legal:
        pv_tokens = [tok for tok in eval_with_pv.pv_uci.split() if tok]
        if pv_tokens and pv_tokens[0] == ctx.uci:
            sim = board_before.copy(stack=False)
            for tok in pv_tokens[:4]:
                try:
                    m = chess.Move.from_uci(tok)
                except ValueError:
                    break
                if m not in sim.legal_moves:
                    break
                sim.push(m)
                pv_verified_moves.append(tok)
            # If PV has at least 3 plies (mover -> opp -> mover) and material is already
            # fully back to >= mat_before - 1 without delivering mate, it is a normal exchange
            if len(pv_verified_moves) >= 3 and not sim.is_checkmate():
                mat_after_pv = _material_balance(sim, mover_color)
                if mat_after_pv >= mat_before - 1:
                    return False, {
                        "reason": "immediate_material_recovery_in_pv",
                        "see": see_score,
                        "mat_before": mat_before,
                        "mat_after_pv": mat_after_pv,
                        "pv_checked": pv_verified_moves,
                    }

    # Also verify against opponent's cheapest legal recapture if no PV contradicted it
    cheapest_opp = min(
        opp_captures,
        key=lambda m: PIECE_VALUES.get(
            (board_after.piece_at(m.from_square).piece_type if board_after.piece_at(m.from_square) else chess.KING),
            100,
        ),
    )
    sim_cap = board_after.copy(stack=False)
    sim_cap.push(cheapest_opp)
    mat_after_capture = _material_balance(sim_cap, mover_color)
    if mat_before - mat_after_capture < 2:
        return False, {
            "reason": "net_material_drop_lt_2",
            "see": see_score,
            "mat_before": mat_before,
            "mat_after_capture": mat_after_capture,
        }

    return True, {
        "piece": chess.piece_name(moved_piece.piece_type),
        "see": see_score,
        "opponent_capture_uci": cheapest_opp.uci(),
        "mat_drop_after_capture": mat_before - mat_after_capture,
        "pv_checked": pv_verified_moves,
    }


def detect_special_moves(
    ctx: PlyContext,
    *,
    basic_quality: str,
    clamped_win_pct_loss: float | None,
    mover_win_pct_before: float | None,
    mover_win_pct_after: float | None,
    mate_transition: MateTransitionResult,
    quality_assessment: QualityAssessment,
    great_multipv_gap_pp: float = 15.0,
    miss_loss_threshold_pp: float = 10.0,
    book_blunder_guard_pp: float = 5.0,
) -> SpecialMoveAssessment:
    """Conservatively compute all special move flags & transparent determinability metadata."""
    rationales: list[dict[str, Any]] = []
    determinability: dict[str, str] = {}

    is_uncertain = quality_assessment.quality_status != "ok"
    if is_uncertain:
        rationales.append(
            {
                "flag": "uncertain",
                "reason": ",".join(quality_assessment.reasons) or quality_assessment.quality_status,
            }
        )

    # 1. Forced / only_legal_move
    only_legal = ctx.legal_moves_count == 1
    determinability["only_legal_move"] = "determined"
    if only_legal:
        rationales.append({"flag": "only_legal_move", "legal_moves_count": 1})

    # 2. Mate flags (directly from Mate-Transition Matrix)
    missed_mate = mate_transition.missed_mate
    allows_mate = mate_transition.allows_mate
    determinability["missed_mate"] = "determined"
    determinability["allows_mate"] = "determined"
    if missed_mate:
        rationales.append({"flag": "missed_mate", "detail": mate_transition.rationale})
    if allows_mate:
        rationales.append({"flag": "allows_mate", "detail": mate_transition.rationale})

    # 3. Book move (ONLY with verified opening reference + strict Book-Blunder Guard!)
    book_move = False
    if ctx.is_in_opening_book is None:
        determinability["book_move"] = "not_determinable_no_book"
    else:
        determinability["book_move"] = "determined"
        in_continuous_book = ctx.is_in_opening_book and (ctx.ply == 1 or ctx.prev_ply_was_book)
        if in_continuous_book:
            is_book_blunder = (
                allows_mate
                or basic_quality in ("mistake", "blunder")
                or (
                    clamped_win_pct_loss is not None
                    and clamped_win_pct_loss >= book_blunder_guard_pp
                )
            )
            if is_book_blunder:
                rationales.append(
                    {
                        "flag": "book_blunder_guard_triggered",
                        "detail": (
                            f"Position matched opening book, but move lost "
                            f"{clamped_win_pct_loss} pp (basic_quality={basic_quality}); "
                            "book exemption refused."
                        ),
                    }
                )
            else:
                book_move = True
                rationales.append({"flag": "book_move", "detail": "Verified opening book position within loss guard."})

    # 4. Miss (`missed_win`) — separate from basic quality; CAN coexist with `blunder` / `mistake`!
    missed_win = False
    determinability["missed_win"] = "determined"
    if not is_uncertain and not only_legal and clamped_win_pct_loss is not None:
        opp_blundered_prev = (
            ctx.prev_ply_opponent_loss_pp is not None
            and ctx.prev_ply_opponent_loss_pp >= miss_loss_threshold_pp
        )
        had_winning_chance = (
            (mover_win_pct_before is not None and mover_win_pct_before >= 75.0)
            or (
                ctx.free_eval is not None
                and ctx.free_eval.mover_score_cp is not None
                and ctx.free_eval.mover_score_cp >= 250
            )
            or missed_mate
        )
        if (
            (opp_blundered_prev or had_winning_chance)
            and clamped_win_pct_loss >= miss_loss_threshold_pp
        ):
            missed_win = True
            rationales.append(
                {
                    "flag": "missed_win",
                    "detail": (
                        f"Missed concrete winning/punishment opportunity "
                        f"(loss={clamped_win_pct_loss:.2f} pp, "
                        f"prev_opp_loss={ctx.prev_ply_opponent_loss_pp}, "
                        f"mover_win_pct_before={mover_win_pct_before})."
                    ),
                }
            )

    # 5. Great / only_good_move — strictly requires MultiPV >= 2 evidence!
    only_good_move = False
    great_candidate = False
    multipv_sorted = sorted(ctx.multipv_evals, key=lambda e: e.multipv_rank)
    has_multipv2 = len(multipv_sorted) >= 2
    if not has_multipv2:
        determinability["only_good_move"] = "not_determinable_no_multipv"
        determinability["great_candidate"] = "not_determinable_no_multipv"
    else:
        determinability["only_good_move"] = "determined"
        determinability["great_candidate"] = "determined"
        best_line = multipv_sorted[0]
        second_line = multipv_sorted[1]
        if (
            not is_uncertain
            and not only_legal
            and not book_move
            and basic_quality in ("best", "excellent")
            and best_line.best_move_uci == ctx.uci
        ):
            w1 = eval_to_mover_win_pct(best_line)
            w2 = eval_to_mover_win_pct(second_line)
            if w1 is not None and w2 is not None:
                gap = w1 - w2
                # Guard against trivial already-won positions where second-best also easily wins
                if gap >= great_multipv_gap_pp and w2 < 92.0:
                    only_good_move = True
                    great_candidate = True
                    rationales.append(
                        {
                            "flag": "great_candidate",
                            "detail": (
                                f"Only good move proven by MultiPV=2: "
                                f"rank1={best_line.best_move_uci} ({w1:.1f}%) vs "
                                f"rank2={second_line.best_move_uci} ({w2:.1f}%), gap={gap:.1f} pp."
                            ),
                        }
                    )

    # 6. Sacrifice & Brilliant Candidate — board-verified legal sacrifice, conservative!
    sacrifice = False
    brilliant_candidate = False
    if is_uncertain or only_legal or book_move or basic_quality not in ("best", "excellent"):
        determinability["brilliant_candidate"] = (
            "not_applicable_uncertain" if is_uncertain else "determined"
        )
    else:
        pv_source = ctx.played_eval if (ctx.played_eval and ctx.played_eval.pv_uci) else ctx.free_eval
        is_sac, sac_details = _verify_legal_sacrifice(ctx, pv_source)
        if is_sac:
            sacrifice = True
            rationales.append({"flag": "sacrifice", "detail": sac_details})
            # Brilliant candidate requires:
            #  - Sound sacrifice (position after is not lost: mover_win_pct_after >= 50%)
            #  - Position before was not already trivially crushing without sacrifice (< 95%)
            #    UNLESS MultiPV=2 proves alternatives drop significantly
            #  - Not a delayed mate
            not_already_trivial = (
                mover_win_pct_before is not None and mover_win_pct_before < 95.0
            ) or only_good_move
            sound_after = (
                mover_win_pct_after is not None and mover_win_pct_after >= 50.0
            ) or mate_transition.executed_mate
            not_delayed_mate = (mate_transition.mate_delayed_by or 0) <= 0
            if sound_after and not_already_trivial and not_delayed_mate:
                if has_multipv2:
                    determinability["brilliant_candidate"] = "determined"
                else:
                    determinability["brilliant_candidate"] = "candidate_limited_no_multipv"
                brilliant_candidate = True
                rationales.append(
                    {
                        "flag": "brilliant_candidate",
                        "detail": (
                            f"Board-verified piece sacrifice ({sac_details['piece']}, "
                            f"SEE={sac_details['see']}, opp_capture={sac_details['opponent_capture_uci']}) "
                            f"with sound evaluation ({mover_win_pct_after:.1f}%)."
                            if mover_win_pct_after is not None
                            else f"Board-verified piece sacrifice ({sac_details['piece']})."
                        ),
                    }
                )
            else:
                determinability["brilliant_candidate"] = "determined"
        else:
            determinability["brilliant_candidate"] = "determined"

    return SpecialMoveAssessment(
        brilliant_candidate=brilliant_candidate,
        great_candidate=great_candidate,
        sacrifice=sacrifice,
        only_good_move=only_good_move,
        only_legal_move=only_legal,
        missed_win=missed_win,
        missed_mate=missed_mate,
        allows_mate=allows_mate,
        book_move=book_move,
        uncertain=is_uncertain,
        determinability=determinability,
        rationales=rationales,
    )
