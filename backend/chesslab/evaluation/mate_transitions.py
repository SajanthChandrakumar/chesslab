"""Complete, explicit, versioned Mate-Transition Matrix (`mate_matrix_v1`).

Covers all 11 required transition cases without EVER converting Mate scores
into synthetic Centipawns inside Layer-1 raw data. Any numeric score derived
here is explicitly marked as a versioned Layer-2 model derivation.

Transition types:
  1.  cp_to_cp
  2.  cp_to_positive_mate
  3.  cp_to_negative_mate
  4.  positive_mate_to_cp
  5.  negative_mate_to_cp
  6.  positive_mate_to_positive_mate
  7.  negative_mate_to_negative_mate
  8.  mate_sign_flip
  9.  terminal_win
  10. terminal_loss
  11. terminal_draw
"""

from __future__ import annotations

import chess

from chesslab.evaluation.types import EvalSnapshot, MateTransitionResult, PlyContext

MATE_MATRIX_VERSION = "mate_matrix_v1"

# Severity ordering for floors and ceilings (higher index = worse move)
QUALITY_SEVERITY: dict[str, int] = {
    "best": 0,
    "excellent": 1,
    "good": 2,
    "inaccuracy": 3,
    "mistake": 4,
    "blunder": 5,
}


def apply_severity_floor(category: str, floor_category: str | None) -> str:
    """Ensure `category` is at least as severe as `floor_category`."""
    if floor_category is None:
        return category
    if category not in QUALITY_SEVERITY or floor_category not in QUALITY_SEVERITY:
        return category
    if QUALITY_SEVERITY[category] < QUALITY_SEVERITY[floor_category]:
        return floor_category
    return category


def _detect_induced_automatic_draw(fen_after: str) -> str | None:
    """Detect whether the board position *after* the played move is an automatic terminal draw."""
    try:
        board = chess.Board(fen_after)
    except ValueError:
        return None
    if board.is_stalemate():
        return "stalemate"
    if board.is_insufficient_material():
        return "insufficient_material"
    if board.is_seventyfive_moves():
        return "seventyfive_moves"
    return None


def _score_kind(ev: EvalSnapshot | None) -> str:
    """Classify an evaluation's mover-POV score into cp, +mate, -mate, terminal_*, or missing."""
    if ev is None:
        return "missing"
    if ev.is_terminal:
        if ev.score_type == "terminal_draw":
            return "terminal_draw"
        if ev.score_type == "terminal_mate":
            # Terminal checkmate BEFORE the move means side_to_move is already checkmated
            return "terminal_loss"
    if ev.score_type == "cp" and ev.mover_score_cp is not None:
        return "cp"
    if ev.score_type == "mate" and ev.mover_score_mate is not None:
        if ev.mover_score_mate > 0:
            return "positive_mate"
        if ev.mover_score_mate < 0:
            return "negative_mate"
        # mover_score_mate == 0 should only appear for terminal positions
        return "terminal_loss"
    return "missing"


def evaluate_mate_transition(
    ctx: PlyContext,
    *,
    hopeless_cp_threshold: int = -600,
    winning_cp_threshold: int = 800,
    clear_advantage_cp_threshold: int = 200,
    mate_delay_inaccuracy_plies: int = 3,
    short_mate_threshold: int = 3,
) -> MateTransitionResult:
    """Evaluate the complete Mate-Transition Matrix for a ply.

    Handles:
      - Executed checkmate (`ctx.is_checkmate == True`) -> `terminal_win` (`best`, 100.0)
      - Terminal position before move (`terminal_loss` / `terminal_draw`)
      - All 8 non-terminal score transitions (CP <-> +/-Mate, Mate <-> Mate, sign flip)
      - Single legal move (`forced`) is handled in the classifier alongside this matrix.
    """
    free = ctx.free_eval
    played = ctx.played_eval

    # Case 9: Actually executed checkmate on the board (Mate in 1 executed!)
    if ctx.is_checkmate:
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="terminal_win",
            override_category="best",
            min_severity_category=None,
            max_category="best",
            executed_mate=True,
            override_accuracy=100.0,
            rationale="Executed checkmate directly on the board (terminal win).",
        )

    # Case 10 / 11: Terminal position already present before the move
    free_kind = _score_kind(free)
    if free_kind == "terminal_loss":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="terminal_loss",
            override_category="insufficient_data",
            min_severity_category=None,
            max_category=None,
            rationale="Position was already a terminal checkmate before move.",
        )
    if free_kind == "terminal_draw":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="terminal_draw",
            override_category="insufficient_data",
            min_severity_category=None,
            max_category=None,
            rationale="Position was already an automatic terminal draw before move.",
        )

    if free_kind == "missing":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="missing",
            override_category="insufficient_data",
            min_severity_category=None,
            max_category=None,
            rationale="Missing free root evaluation.",
        )

    # Case 11b: Move directly induces an automatic terminal draw (stalemate, insufficient material, 75-move)
    induced_draw_reason = _detect_induced_automatic_draw(ctx.fen_after)
    if induced_draw_reason is not None and free is not None:
        if free_kind == "positive_mate":
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="terminal_draw",
                override_category="blunder",
                min_severity_category="blunder",
                max_category="blunder",
                missed_mate=True,
                override_accuracy=0.0,
                rationale=(
                    f"Move induced automatic draw ({induced_draw_reason}) when forced mate "
                    f"M+{free.mover_score_mate} was available."
                ),
            )
        if free_kind == "negative_mate":
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="terminal_draw",
                override_category="best",
                min_severity_category=None,
                max_category="best",
                override_accuracy=100.0,
                rationale=(
                    f"Move induced automatic draw ({induced_draw_reason}), escaping forced "
                    f"mate M{free.mover_score_mate}."
                ),
            )
        if free_kind == "cp" and free.mover_score_cp is not None:
            best_cp = free.mover_score_cp
            if best_cp >= 300:
                return MateTransitionResult(
                    matrix_version=MATE_MATRIX_VERSION,
                    transition_type="terminal_draw",
                    override_category="blunder",
                    min_severity_category="blunder",
                    max_category="blunder",
                    override_accuracy=15.0,
                    rationale=(
                        f"Move induced automatic draw ({induced_draw_reason}) from winning "
                        f"position ({best_cp:+d} cp >= +300 cp)."
                    ),
                )
            if best_cp >= 100:
                return MateTransitionResult(
                    matrix_version=MATE_MATRIX_VERSION,
                    transition_type="terminal_draw",
                    override_category="mistake",
                    min_severity_category="mistake",
                    max_category="mistake",
                    override_accuracy=55.0,
                    rationale=(
                        f"Move induced automatic draw ({induced_draw_reason}) from advantageous "
                        f"position ({best_cp:+d} cp)."
                    ),
                )
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="terminal_draw",
                override_category="best",
                min_severity_category=None,
                max_category="best",
                override_accuracy=100.0,
                rationale=(
                    f"Move induced automatic draw ({induced_draw_reason}) from equal or worse "
                    f"position ({best_cp:+d} cp)."
                ),
            )

    # When played_move == best_move (or single legal move where no restricted search was run),
    # the played evaluation is identical to the free root evaluation.
    effective_played = played
    if effective_played is None and free is not None:
        if free.best_move_uci == ctx.uci or ctx.legal_moves_count == 1:
            effective_played = free

    played_kind = _score_kind(effective_played)
    if played_kind == "missing":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="missing",
            override_category="insufficient_data",
            min_severity_category=None,
            max_category=None,
            rationale="Missing restricted evaluation for non-best played move.",
        )

    assert free is not None and effective_played is not None

    # Case 1: CP -> CP
    if free_kind == "cp" and played_kind == "cp":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="cp_to_cp",
            override_category=None,
            min_severity_category=None,
            max_category=None,
            rationale="Standard CP-to-CP evaluation transition.",
        )

    # Case 2: CP -> +Mate (restricted search found forced mate missed by free root search)
    if free_kind == "cp" and played_kind == "positive_mate":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="cp_to_positive_mate",
            override_category="best",
            min_severity_category=None,
            max_category=None,
            root_contradiction=(free.best_move_uci != ctx.uci),
            override_accuracy=100.0,
            rationale=(
                f"Played move found forced mate M+{effective_played.mover_score_mate} "
                f"whereas free root search reported {free.mover_score_cp} cp "
                "(flagged as root contradiction for quality control)."
            ),
        )

    # Case 3: CP -> -Mate (mover allowed forced checkmate!)
    if free_kind == "cp" and played_kind == "negative_mate":
        best_cp = free.mover_score_cp or 0
        mate_in = abs(effective_played.mover_score_mate or 1)
        if best_cp > hopeless_cp_threshold:
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="cp_to_negative_mate",
                override_category="blunder",
                min_severity_category="blunder",
                max_category="blunder",
                allows_mate=True,
                rationale=(
                    f"Allowed forced mate in {mate_in} from non-hopeless position "
                    f"(best was {best_cp:+d} cp > {hopeless_cp_threshold} cp)."
                ),
            )
        # Already hopeless (<= -600 cp): still a mistake (or blunder if immediate mate <= 3)
        floor_cat = "blunder" if mate_in <= short_mate_threshold else "mistake"
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="cp_to_negative_mate",
            override_category=None,
            min_severity_category=floor_cat,
            max_category=floor_cat,
            allows_mate=True,
            rationale=(
                f"Allowed forced mate in {mate_in} from already lost position "
                f"(best was {best_cp:+d} cp <= {hopeless_cp_threshold} cp); "
                f"severity floor set to {floor_cat}."
            ),
        )

    # Case 4: +Mate -> CP (attacker missed forced mate!)
    if free_kind == "positive_mate" and played_kind == "cp":
        played_cp = effective_played.mover_score_cp or 0
        best_mate = free.mover_score_mate or 1
        if played_cp >= winning_cp_threshold:
            cat = "inaccuracy"
            rationale = (
                f"Missed forced M+{best_mate}, but retained overwhelming advantage "
                f"({played_cp:+d} cp >= +{winning_cp_threshold} cp)."
            )
        elif played_cp >= clear_advantage_cp_threshold:
            cat = "mistake"
            rationale = (
                f"Missed forced M+{best_mate}, leaving a smaller advantage "
                f"({played_cp:+d} cp in [+{clear_advantage_cp_threshold}, +{winning_cp_threshold}))."
            )
        else:
            cat = "blunder"
            rationale = (
                f"Missed forced M+{best_mate} and dropped to {played_cp:+d} cp "
                f"(< +{clear_advantage_cp_threshold} cp)."
            )
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="positive_mate_to_cp",
            override_category=cat,
            min_severity_category=cat,
            max_category=cat,
            missed_mate=True,
            rationale=rationale,
        )

    # Case 5: -Mate -> CP (defender escaped forced mate!)
    if free_kind == "negative_mate" and played_kind == "cp":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="negative_mate_to_cp",
            override_category="best",
            min_severity_category=None,
            max_category=None,
            root_contradiction=(free.best_move_uci != ctx.uci),
            override_accuracy=100.0,
            rationale=(
                f"Played move escaped forced mate M{free.mover_score_mate} to "
                f"{effective_played.mover_score_cp:+d} cp "
                "(flagged as root contradiction when differing from free best move)."
            ),
        )

    # Case 6: +Mate -> +Mate (winning mate stays winning mate)
    if free_kind == "positive_mate" and played_kind == "positive_mate":
        m_best = free.mover_score_mate or 1
        m_played = effective_played.mover_score_mate or 1
        delay = m_played - m_best
        if delay <= 0:
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="positive_mate_to_positive_mate",
                override_category="best",
                min_severity_category=None,
                max_category=None,
                mate_shortened=(delay < 0),
                mate_delayed_by=delay,
                root_contradiction=(delay < 0 and free.best_move_uci != ctx.uci),
                override_accuracy=100.0,
                rationale=(
                    f"Maintained or shortened forced mate (best M+{m_best}, played M+{m_played})."
                ),
            )
        if delay < mate_delay_inaccuracy_plies:
            cat = "excellent" if delay == 1 else "good"
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="positive_mate_to_positive_mate",
                override_category=cat,
                min_severity_category=None,
                max_category=cat,
                mate_delayed_by=delay,
                override_accuracy=96.0 if delay == 1 else 90.0,
                rationale=(
                    f"Still forced mate, delayed by {delay} move(s) "
                    f"(best M+{m_best}, played M+{m_played})."
                ),
            )
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="positive_mate_to_positive_mate",
            override_category="inaccuracy",
            min_severity_category="inaccuracy",
            max_category="inaccuracy",
            mate_delayed_by=delay,
            override_accuracy=80.0,
            rationale=(
                f"Still forced mate, but delayed by {delay} moves "
                f"(>= {mate_delay_inaccuracy_plies}; best M+{m_best}, played M+{m_played})."
            ),
        )

    # Case 7: -Mate -> -Mate (losing mate stays losing mate)
    if free_kind == "negative_mate" and played_kind == "negative_mate":
        # Larger |m| means resisting mate longer (better for defender)
        dist_best = abs(free.mover_score_mate or 1)
        dist_played = abs(effective_played.mover_score_mate or 1)
        shortened_by = dist_best - dist_played
        if shortened_by <= 0:
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="negative_mate_to_negative_mate",
                override_category="best",
                min_severity_category=None,
                max_category=None,
                root_contradiction=(shortened_by < 0 and free.best_move_uci != ctx.uci),
                override_accuracy=100.0,
                rationale=(
                    f"Resisted forced mate as long as or longer than best defense "
                    f"(best M-{dist_best}, played M-{dist_played})."
                ),
            )
        if dist_best > short_mate_threshold and dist_played <= short_mate_threshold:
            return MateTransitionResult(
                matrix_version=MATE_MATRIX_VERSION,
                transition_type="negative_mate_to_negative_mate",
                override_category="mistake",
                min_severity_category="mistake",
                max_category="mistake",
                mate_delayed_by=-shortened_by,
                override_accuracy=65.0,
                rationale=(
                    f"Shortened long defensive mate M-{dist_best} into immediate M-{dist_played}."
                ),
            )
        cat = "excellent" if shortened_by == 1 else "good"
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="negative_mate_to_negative_mate",
            override_category=cat,
            min_severity_category=None,
            max_category=cat,
            mate_delayed_by=-shortened_by,
            override_accuracy=92.0 if shortened_by == 1 else 85.0,
            rationale=(
                f"Losing mate remains losing (best M-{dist_best}, played M-{dist_played})."
            ),
        )

    # Case 8: Mate sign flip (+Mate -> -Mate or -Mate -> +Mate)
    if free_kind == "positive_mate" and played_kind == "negative_mate":
        return MateTransitionResult(
            matrix_version=MATE_MATRIX_VERSION,
            transition_type="mate_sign_flip",
            override_category="blunder",
            min_severity_category="blunder",
            max_category="blunder",
            missed_mate=True,
            allows_mate=True,
            mate_sign_flip=True,
            override_accuracy=0.0,
            rationale=(
                f"Catastrophic mate sign flip: turned forced M+{free.mover_score_mate} "
                f"into getting mated in {abs(effective_played.mover_score_mate or 1)}."
            ),
        )

    # -Mate -> +Mate (extreme search contradiction)
    return MateTransitionResult(
        matrix_version=MATE_MATRIX_VERSION,
        transition_type="mate_sign_flip",
        override_category="best",
        min_severity_category=None,
        max_category=None,
        mate_sign_flip=True,
        root_contradiction=True,
        override_accuracy=100.0,
        rationale=(
            f"Mate sign flip in mover's favor (free M{free.mover_score_mate} -> "
            f"played M+{effective_played.mover_score_mate}); flagged as root contradiction."
        ),
    )
