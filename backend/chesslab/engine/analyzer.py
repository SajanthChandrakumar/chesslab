"""Game analysis pipeline: full-history reconstruction, Paired Root Evaluation,
cache integration, and configurable adaptive deepening (Phase 2).

Guarantees:
  - Only analyzes games marked `analysis_eligible == True` (`rules == "chess"`, live modes).
  - Reconstructs full move stack via `python-chess` so Stockfish sees repetitions & 50-move history.
  - Paired Root Evaluation: free root search + restricted `searchmoves <played>` from the
    exact same starting position whenever `played != best` (and >1 legal move).
  - Negative evaluation losses are stored UNCHANGED and flagged (`is_negative_loss = True`).
  - No SQLite write transaction is ever held open during a Stockfish search.
  - Supports clean resumability of an interrupted `AnalysisRun`.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

import chess
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from chesslab.db.models import AnalysisRun, Evaluation, Game, Move, utc_now_iso
from chesslab.db.session import begin_immediate
from chesslab.engine.cache import (
    build_position_cache_key,
    ensure_engine_fingerprint,
    lookup_position_cache,
    nnue_fingerprint_string,
    store_position_cache,
)
from chesslab.engine.profiles import AdaptiveConfig, SearchProfile, get_search_profile
from chesslab.engine.types import (
    EngineCrashError,
    EngineLineResult,
    EngineProtocol,
    EngineTimeoutError,
    InvalidPositionError,
    SearchResult,
)
from chesslab.engine.uci_engine import inspect_board_state

logger = logging.getLogger(__name__)

ANALYSIS_VERSION = "phase2_v1"


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    analysis_run_id: int
    game_id: int
    status: str
    search_profile: str
    total_plies: int
    plies_completed: int
    evaluations_written: int
    escalations_count: int
    cache_hits_count: int
    time_capped_count: int
    total_wall_time_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "analysis_run_id": self.analysis_run_id,
            "game_id": self.game_id,
            "status": self.status,
            "search_profile": self.search_profile,
            "total_plies": self.total_plies,
            "plies_completed": self.plies_completed,
            "evaluations_written": self.evaluations_written,
            "escalations_count": self.escalations_count,
            "cache_hits_count": self.cache_hits_count,
            "time_capped_count": self.time_capped_count,
            "total_wall_time_ms": self.total_wall_time_ms,
        }


def _mover_wdl_expected(line: EngineLineResult | None) -> float | None:
    """Compute Stockfish engine-model expected score (W + D/2)/1000 from mover POV.

    Note: Strictly an engine WDL model estimate, NOT a calibrated human win probability.
    """
    if line is None:
        return None
    if (
        line.raw_wdl_win is None
        or line.raw_wdl_draw is None
        or line.raw_wdl_loss is None
    ):
        return None
    total = line.raw_wdl_win + line.raw_wdl_draw + line.raw_wdl_loss
    if total <= 0:
        return None
    return (line.raw_wdl_win + 0.5 * line.raw_wdl_draw) / float(total)


def compute_paired_deltas(
    free_line: EngineLineResult | None,
    played_line: EngineLineResult | None,
    played_uci: str,
) -> tuple[int | None, float | None, bool, bool]:
    """Compute signed raw paired deltas (free_best - played) from mover POV.

    Returns: (raw_cp_delta_mover, raw_wdl_expected_delta_mover, is_negative_loss, contradiction).
    Negative losses are NEVER silently clamped to 0.
    """
    if free_line is None or played_line is None:
        return None, None, False, False

    raw_cp_delta: int | None = None
    if (
        free_line.score_type == "cp"
        and played_line.score_type == "cp"
        and free_line.mover_score_cp is not None
        and played_line.mover_score_cp is not None
    ):
        raw_cp_delta = free_line.mover_score_cp - played_line.mover_score_cp

    raw_wdl_delta: float | None = None
    free_e = _mover_wdl_expected(free_line)
    played_e = _mover_wdl_expected(played_line)
    if free_e is not None and played_e is not None:
        raw_wdl_delta = round(free_e - played_e, 6)

    is_negative = (raw_cp_delta is not None and raw_cp_delta < 0) or (
        raw_wdl_delta is not None and raw_wdl_delta < 0.0
    )

    contradiction = False
    if free_line.best_move_uci != played_uci:
        if (raw_cp_delta is not None and raw_cp_delta <= -50) or (
            raw_wdl_delta is not None and raw_wdl_delta <= -0.05
        ):
            contradiction = True
        elif (
            free_line.score_type == "cp"
            and played_line.score_type == "mate"
            and played_line.mover_score_mate is not None
            and played_line.mover_score_mate > 0
        ):
            contradiction = True

    return raw_cp_delta, raw_wdl_delta, is_negative, contradiction


def detect_adaptive_trigger(
    *,
    free_res: SearchResult,
    played_res: SearchResult | None,
    raw_cp_delta: int | None,
    raw_wdl_delta: float | None,
    contradiction: bool,
    adaptive: AdaptiveConfig,
) -> str | None:
    """Evaluate experimental escalation heuristics and return the primary trigger name."""
    if not adaptive.enabled:
        return None
    if free_res.is_terminal:
        return None

    free_line = free_res.primary_line
    played_line = played_res.primary_line if played_res else None

    if adaptive.escalate_on_incomplete and (
        free_res.is_time_capped
        or free_res.is_incomplete
        or (played_res is not None and (played_res.is_time_capped or played_res.is_incomplete))
    ):
        return "time_capped_or_incomplete"

    if adaptive.escalate_on_bound_score and (
        free_res.has_bound_score
        or (played_res is not None and played_res.has_bound_score)
    ):
        return "bound_score"

    if adaptive.escalate_on_contradiction and contradiction:
        return "root_contradiction"

    if (
        (raw_cp_delta is not None and raw_cp_delta <= adaptive.negative_cp_loss_threshold)
        or (
            raw_wdl_delta is not None
            and raw_wdl_delta <= adaptive.negative_wdl_loss_threshold
        )
    ):
        return "negative_eval_loss"

    if adaptive.escalate_on_mate_transition and free_line is not None and played_line is not None:
        free_is_mate = free_line.score_type == "mate"
        played_is_mate = played_line.score_type == "mate"
        if free_is_mate != played_is_mate:
            return "mate_transition"

    if raw_cp_delta is not None and raw_cp_delta >= adaptive.high_cp_loss_threshold:
        return "high_cp_loss"

    if (
        raw_wdl_delta is not None
        and raw_wdl_delta >= adaptive.high_wdl_expected_loss_threshold
    ):
        return "high_wdl_loss"

    if free_line is not None and free_line.depth < adaptive.min_depth_threshold:
        return "low_depth"

    return None


def _search_with_cache_and_recovery(
    *,
    db_engine: Engine,
    uci_engine: EngineProtocol,
    engine_fingerprint_id: int,
    board: chess.Board,
    epd_before: str,
    position_history_hash: str,
    halfmove_clock: int,
    profile: SearchProfile,
    multipv: int,
    root_move: chess.Move | None,
    reset_strategy: str,
    use_cache: bool,
    max_engine_retries: int = 1,
) -> SearchResult:
    """Run a single position search with cache lookup/store and crash recovery."""
    restricted_uci = root_move.uci() if root_move is not None else None
    is_terminal, _terminal_type, claimable_flags = inspect_board_state(board)

    cache_key: str | None = None
    if use_cache and not is_terminal:
        fp = uci_engine.fingerprint
        cache_key = build_position_cache_key(
            fen_before=board.fen(),
            position_history_hash=position_history_hash,
            halfmove_clock=halfmove_clock,
            binary_sha256=fp.binary_sha256,
            nnue_fingerprint=nnue_fingerprint_string(fp),
            threads=uci_engine.threads,
            hash_mb=uci_engine.hash_mb,
            show_wdl=uci_engine.show_wdl,
            node_budget=profile.node_budget,
            multipv=1 if root_move is not None else multipv,
            restricted_move_uci=restricted_uci,
            reset_strategy=reset_strategy,
            syzygy_signature=uci_engine.syzygy_signature,
        )
        cached = lookup_position_cache(
            db_engine,
            cache_key,
            requested_nodes=profile.node_budget,
            movetime_cap_ms=profile.movetime_cap_ms,
            reset_strategy=reset_strategy,
            restricted_move_uci=restricted_uci,
            claimable_draw_flags=claimable_flags,
        )
        if cached is not None:
            return cached

    last_exc: Exception | None = None
    for attempt in range(max_engine_retries + 1):
        try:
            result = uci_engine.analyze_position(
                board,
                node_budget=profile.node_budget,
                movetime_cap_ms=profile.movetime_cap_ms,
                multipv=multipv,
                root_move=root_move,
                reset_strategy=reset_strategy,
            )
            if use_cache and cache_key is not None and result.is_cacheable:
                store_position_cache(
                    db_engine,
                    cache_key=cache_key,
                    engine_fingerprint_id=engine_fingerprint_id,
                    epd=epd_before,
                    position_history_hash=position_history_hash,
                    halfmove_clock=halfmove_clock,
                    search_profile=profile.name,
                    node_budget=profile.node_budget,
                    multipv=1 if root_move is not None else multipv,
                    restricted_move_uci=restricted_uci,
                    reset_strategy=reset_strategy,
                    result=result,
                )
            return result
        except (EngineCrashError, EngineTimeoutError) as exc:
            last_exc = exc
            logger.warning(
                "Engine error during position search; restarting engine",
                extra={"attempt": attempt + 1, "fen": board.fen(), "error": str(exc)},
            )
            if attempt < max_engine_retries:
                uci_engine.restart()
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _evaluation_rows_from_result(
    *,
    analysis_run_id: int,
    game_id: int,
    move_row: Move,
    engine_fingerprint_id: int,
    search_type: str,
    escalation_level: int,
    escalation_trigger: str | None,
    search_profile_name: str,
    res: SearchResult,
    raw_cp_delta_mover: int | None = None,
    raw_wdl_expected_delta_mover: float | None = None,
    is_negative_loss: bool = False,
    contradiction_detected: bool = False,
) -> list[Evaluation]:
    claimable_str = ",".join(res.claimable_draw_flags) if res.claimable_draw_flags else None
    rows: list[Evaluation] = []
    for line in res.lines:
        is_primary = line.multipv_rank == 1
        rows.append(
            Evaluation(
                analysis_run_id=analysis_run_id,
                game_id=game_id,
                move_id=move_row.id,
                engine_fingerprint_id=engine_fingerprint_id,
                ply=move_row.ply,
                search_type=search_type,
                escalation_level=escalation_level,
                escalation_trigger=escalation_trigger,
                multipv_rank=line.multipv_rank,
                restricted_move_uci=res.restricted_move_uci,
                fen_before=move_row.fen_before,
                position_history_hash=move_row.position_history_hash,
                halfmove_clock_before=move_row.halfmove_clock_before,
                side_to_move=move_row.side_to_move,
                played_move_uci=move_row.uci,
                best_move_uci=line.best_move_uci,
                score_type=line.score_type,
                raw_score_cp=line.raw_score_cp,
                raw_score_mate=line.raw_score_mate,
                white_score_cp=line.white_score_cp,
                white_score_mate=line.white_score_mate,
                mover_score_cp=line.mover_score_cp,
                mover_score_mate=line.mover_score_mate,
                raw_wdl_win=line.raw_wdl_win,
                raw_wdl_draw=line.raw_wdl_draw,
                raw_wdl_loss=line.raw_wdl_loss,
                white_wdl_win=line.white_wdl_win,
                white_wdl_draw=line.white_wdl_draw,
                white_wdl_loss=line.white_wdl_loss,
                is_lowerbound=line.is_lowerbound,
                is_upperbound=line.is_upperbound,
                is_terminal=res.is_terminal,
                terminal_type=res.terminal_type,
                claimable_draw_flags=claimable_str,
                pv_uci=line.pv_uci,
                pv_san=line.pv_san,
                pv_is_legal=line.pv_is_legal,
                search_profile=search_profile_name,
                requested_nodes=res.requested_nodes,
                nodes_searched=line.nodes,
                depth_reached=line.depth,
                seldepth=line.seldepth,
                engine_time_ms=line.engine_time_ms,
                wall_time_ms=res.wall_time_ms,
                nps=line.nps,
                tbhits=line.tbhits,
                hashfull=line.hashfull,
                reset_strategy=res.reset_strategy,
                stop_reason=res.stop_reason,
                stop_reason_reliability=res.stop_reason_reliability,
                is_time_capped=res.is_time_capped,
                is_incomplete=res.is_incomplete,
                cache_hit=res.cache_hit,
                raw_cp_delta_mover=raw_cp_delta_mover if is_primary else None,
                raw_wdl_expected_delta_mover=(
                    raw_wdl_expected_delta_mover if is_primary else None
                ),
                is_negative_loss=is_negative_loss if is_primary else False,
                contradiction_detected=contradiction_detected if is_primary else False,
            )
        )
    return rows


def analyze_game(
    db_engine: Engine,
    uci_engine: EngineProtocol,
    game_id: int,
    *,
    profile_name: str = "standard",
    node_budget_override: int | None = None,
    movetime_cap_ms_override: int | None = None,
    multipv_override: int | None = None,
    paired_root_enabled: bool = True,
    reset_strategy: str = "ucinewgame",
    adaptive_config: AdaptiveConfig | None = None,
    use_cache: bool = True,
    resume_run_id: int | None = None,
    on_ply_progress: Callable[[int, int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> AnalysisSummary:
    """Analyze a single eligible standard-chess game end-to-end and persist Layer-1 results."""
    profile = get_search_profile(
        profile_name,
        node_budget_override=node_budget_override,
        movetime_cap_ms_override=movetime_cap_ms_override,
        multipv_override=multipv_override,
    )
    adaptive = adaptive_config or AdaptiveConfig()

    # Ensure engine is started and fingerprinted
    uci_engine.start()
    fp = uci_engine.fingerprint
    fp_id = ensure_engine_fingerprint(db_engine, fp)

    # Read game & moves outside any write lock
    with Session(db_engine) as session:
        game = session.get(Game, game_id)
        if game is None:
            raise InvalidPositionError(f"Game id={game_id} not found")
        if not game.analysis_eligible or game.rules != "chess":
            raise InvalidPositionError(
                f"Game id={game_id} is not eligible for Analysis Engine V1 "
                f"(rules={game.rules!r}, time_class={game.time_class!r}, "
                f"reason={game.ineligible_reason!r})"
            )
        moves = list(
            session.scalars(
                select(Move).where(Move.game_id == game_id).order_by(Move.ply.asc())
            )
        )
        if not moves:
            raise InvalidPositionError(f"Game id={game_id} has no reconstructed moves")
        initial_setup_fen = game.initial_setup_fen

    # Create or resume AnalysisRun
    completed_plies: set[int] = set()
    config_payload = {
        "analysis_version": ANALYSIS_VERSION,
        "profile": profile.name,
        "node_budget": profile.node_budget,
        "movetime_cap_ms": profile.movetime_cap_ms,
        "multipv_default": profile.default_multipv,
        "paired_root_enabled": paired_root_enabled,
        "reset_strategy": reset_strategy,
        "threads": uci_engine.threads,
        "hash_mb": uci_engine.hash_mb,
        "show_wdl": uci_engine.show_wdl,
        "adaptive_enabled": adaptive.enabled,
        "adaptive_max_escalations": adaptive.max_escalations,
        "use_cache": use_cache,
    }

    with begin_immediate(db_engine) as session:
        if resume_run_id is not None:
            run = session.get(AnalysisRun, resume_run_id)
            if run is None or run.game_id != game_id:
                raise InvalidPositionError(
                    f"Cannot resume AnalysisRun id={resume_run_id} for game_id={game_id}"
                )
            run.status = "running"
            run.error_message = None
            analysis_run_id = run.id
            completed_plies = set(
                session.scalars(
                    select(Evaluation.ply)
                    .where(
                        Evaluation.analysis_run_id == analysis_run_id,
                        Evaluation.escalation_level == 0,
                        Evaluation.search_type.in_(("root_free", "terminal")),
                    )
                    .distinct()
                )
            )
        else:
            run = AnalysisRun(
                game_id=game_id,
                engine_fingerprint_id=fp_id,
                analysis_version=ANALYSIS_VERSION,
                status="running",
                is_preferred=False,
                search_profile=profile.name,
                paired_root_enabled=paired_root_enabled,
                reset_strategy=reset_strategy,
                node_budget=profile.node_budget,
                movetime_cap_ms=profile.movetime_cap_ms,
                multipv_default=profile.default_multipv,
                threads=uci_engine.threads,
                hash_mb=uci_engine.hash_mb,
                syzygy_enabled=(uci_engine.syzygy_signature != "none"),
                adaptive_enabled=adaptive.enabled,
                config_json=json.dumps(config_payload, sort_keys=True, ensure_ascii=False),
                total_plies_target=len(moves),
                plies_completed=0,
                started_at_utc=utc_now_iso(),
            )
            session.add(run)
            session.flush()
            analysis_run_id = run.id

    run_started = time.monotonic()
    evaluations_written = 0
    escalations_count = 0
    cache_hits_count = 0
    time_capped_count = 0
    plies_done = len(completed_plies)

    # Reconstruct board with FULL move stack for every ply
    board = chess.Board(initial_setup_fen)
    try:
        for move_row in moves:
            played_move = chess.Move.from_uci(move_row.uci)
            if played_move not in board.legal_moves:
                raise InvalidPositionError(
                    f"Stored move {move_row.uci!r} at ply {move_row.ply} is illegal in {board.fen()!r}"
                )

            if move_row.ply in completed_plies:
                board.push(played_move)
                continue

            if should_stop is not None and should_stop():
                wall_ms = int(round((time.monotonic() - run_started) * 1000))
                with begin_immediate(db_engine) as session:
                    run_obj = session.get(AnalysisRun, analysis_run_id)
                    if run_obj is not None:
                        run_obj.status = "interrupted"
                        run_obj.plies_completed = plies_done
                        run_obj.escalations_count += escalations_count
                        run_obj.cache_hits_count += cache_hits_count
                        run_obj.time_capped_count += time_capped_count
                        run_obj.total_wall_time_ms = wall_ms
                        run_obj.finished_at_utc = utc_now_iso()
                return AnalysisSummary(
                    analysis_run_id=analysis_run_id,
                    game_id=game_id,
                    status="interrupted",
                    search_profile=profile.name,
                    total_plies=len(moves),
                    plies_completed=plies_done,
                    evaluations_written=evaluations_written,
                    escalations_count=escalations_count,
                    cache_hits_count=cache_hits_count,
                    time_capped_count=time_capped_count,
                    total_wall_time_ms=wall_ms,
                )

            ply_rows: list[Evaluation] = []

            # 1. Free root search (with full board move_stack!)
            free_res = _search_with_cache_and_recovery(
                db_engine=db_engine,
                uci_engine=uci_engine,
                engine_fingerprint_id=fp_id,
                board=board,
                epd_before=move_row.epd_before,
                position_history_hash=move_row.position_history_hash,
                halfmove_clock=move_row.halfmove_clock_before,
                profile=profile,
                multipv=profile.default_multipv,
                root_move=None,
                reset_strategy=reset_strategy,
                use_cache=use_cache,
            )
            if free_res.cache_hit:
                cache_hits_count += 1
            if free_res.is_time_capped:
                time_capped_count += 1

            free_search_type = "terminal" if free_res.is_terminal else "root_free"
            ply_rows.extend(
                _evaluation_rows_from_result(
                    analysis_run_id=analysis_run_id,
                    game_id=game_id,
                    move_row=move_row,
                    engine_fingerprint_id=fp_id,
                    search_type=free_search_type,
                    escalation_level=0,
                    escalation_trigger=None,
                    search_profile_name=profile.name,
                    res=free_res,
                )
            )

            # 2. Paired Root Evaluation: restricted `searchmoves <played>` if played != best
            played_res: SearchResult | None = None
            raw_cp_delta: int | None = None
            raw_wdl_delta: float | None = None
            is_negative_loss = False
            contradiction = False

            free_primary = free_res.primary_line
            if (
                paired_root_enabled
                and not free_res.is_terminal
                and move_row.legal_moves_count > 1
                and free_primary is not None
                and free_primary.best_move_uci != move_row.uci
            ):
                played_res = _search_with_cache_and_recovery(
                    db_engine=db_engine,
                    uci_engine=uci_engine,
                    engine_fingerprint_id=fp_id,
                    board=board,
                    epd_before=move_row.epd_before,
                    position_history_hash=move_row.position_history_hash,
                    halfmove_clock=move_row.halfmove_clock_before,
                    profile=profile,
                    multipv=1,
                    root_move=played_move,
                    reset_strategy=reset_strategy,
                    use_cache=use_cache,
                )
                if played_res.cache_hit:
                    cache_hits_count += 1
                if played_res.is_time_capped:
                    time_capped_count += 1

                raw_cp_delta, raw_wdl_delta, is_negative_loss, contradiction = (
                    compute_paired_deltas(free_primary, played_res.primary_line, move_row.uci)
                )
                ply_rows.extend(
                    _evaluation_rows_from_result(
                        analysis_run_id=analysis_run_id,
                        game_id=game_id,
                        move_row=move_row,
                        engine_fingerprint_id=fp_id,
                        search_type="root_played_restricted",
                        escalation_level=0,
                        escalation_trigger=None,
                        search_profile_name=profile.name,
                        res=played_res,
                        raw_cp_delta_mover=raw_cp_delta,
                        raw_wdl_expected_delta_mover=raw_wdl_delta,
                        is_negative_loss=is_negative_loss,
                        contradiction_detected=contradiction,
                    )
                )

            # 3. Experimental adaptive deepening (bounded by adaptive.max_escalations)
            cur_free = free_res
            cur_played = played_res
            cur_cp_d = raw_cp_delta
            cur_wdl_d = raw_wdl_delta
            cur_contra = contradiction

            for esc_level in range(1, adaptive.max_escalations + 1):
                trigger = detect_adaptive_trigger(
                    free_res=cur_free,
                    played_res=cur_played,
                    raw_cp_delta=cur_cp_d,
                    raw_wdl_delta=cur_wdl_d,
                    contradiction=cur_contra,
                    adaptive=adaptive,
                )
                if trigger is None:
                    break

                # Level 1 -> configured deeper profile (default `deep`); Level 2 -> double budget (capped at validation)
                esc_base = get_search_profile(adaptive.escalation_profile_level1)
                if esc_base.node_budget <= profile.node_budget and esc_level == 1:
                    esc_nodes = min(profile.node_budget * 2, 10_000_000)
                elif esc_level == 1:
                    esc_nodes = esc_base.node_budget
                else:
                    esc_nodes = min(esc_base.node_budget * 2, 10_000_000)

                esc_profile = SearchProfile(
                    name=esc_base.name if esc_level == 1 else "validation",
                    node_budget=esc_nodes,
                    movetime_cap_ms=max(
                        esc_base.movetime_cap_ms, profile.movetime_cap_ms * 2
                    ),
                    default_multipv=adaptive.escalation_multipv,
                )

                esc_free = _search_with_cache_and_recovery(
                    db_engine=db_engine,
                    uci_engine=uci_engine,
                    engine_fingerprint_id=fp_id,
                    board=board,
                    epd_before=move_row.epd_before,
                    position_history_hash=move_row.position_history_hash,
                    halfmove_clock=move_row.halfmove_clock_before,
                    profile=esc_profile,
                    multipv=esc_profile.default_multipv,
                    root_move=None,
                    reset_strategy=reset_strategy,
                    use_cache=use_cache,
                )
                escalations_count += 1
                if esc_free.cache_hit:
                    cache_hits_count += 1
                if esc_free.is_time_capped:
                    time_capped_count += 1

                ply_rows.extend(
                    _evaluation_rows_from_result(
                        analysis_run_id=analysis_run_id,
                        game_id=game_id,
                        move_row=move_row,
                        engine_fingerprint_id=fp_id,
                        search_type="adaptive_root_free",
                        escalation_level=esc_level,
                        escalation_trigger=trigger,
                        search_profile_name=esc_profile.name,
                        res=esc_free,
                    )
                )

                esc_played: SearchResult | None = None
                esc_cp_d = None
                esc_wdl_d = None
                esc_neg = False
                esc_contra = False
                if (
                    paired_root_enabled
                    and move_row.legal_moves_count > 1
                    and esc_free.primary_line is not None
                    and esc_free.primary_line.best_move_uci != move_row.uci
                ):
                    esc_played = _search_with_cache_and_recovery(
                        db_engine=db_engine,
                        uci_engine=uci_engine,
                        engine_fingerprint_id=fp_id,
                        board=board,
                        epd_before=move_row.epd_before,
                        position_history_hash=move_row.position_history_hash,
                        halfmove_clock=move_row.halfmove_clock_before,
                        profile=esc_profile,
                        multipv=1,
                        root_move=played_move,
                        reset_strategy=reset_strategy,
                        use_cache=use_cache,
                    )
                    if esc_played.cache_hit:
                        cache_hits_count += 1
                    if esc_played.is_time_capped:
                        time_capped_count += 1

                    esc_cp_d, esc_wdl_d, esc_neg, esc_contra = compute_paired_deltas(
                        esc_free.primary_line, esc_played.primary_line, move_row.uci
                    )
                    ply_rows.extend(
                        _evaluation_rows_from_result(
                            analysis_run_id=analysis_run_id,
                            game_id=game_id,
                            move_row=move_row,
                            engine_fingerprint_id=fp_id,
                            search_type="adaptive_root_played",
                            escalation_level=esc_level,
                            escalation_trigger=trigger,
                            search_profile_name=esc_profile.name,
                            res=esc_played,
                            raw_cp_delta_mover=esc_cp_d,
                            raw_wdl_expected_delta_mover=esc_wdl_d,
                            is_negative_loss=esc_neg,
                            contradiction_detected=esc_contra,
                        )
                    )

                # Only escalate to level 2 if level 1 still has a severe unresolved instability
                cur_free = esc_free
                cur_played = esc_played
                cur_cp_d = esc_cp_d
                cur_wdl_d = esc_wdl_d
                cur_contra = esc_contra
                if not (esc_contra or esc_free.has_bound_score or esc_free.is_time_capped):
                    break

            # 4. Short atomic DB commit for this ply (NO DB lock was held during search!)
            plies_done += 1
            with begin_immediate(db_engine) as session:
                session.add_all(ply_rows)
                run_obj = session.get(AnalysisRun, analysis_run_id)
                if run_obj is not None:
                    run_obj.plies_completed = plies_done
                    run_obj.escalations_count = escalations_count
                    run_obj.cache_hits_count = cache_hits_count
                    run_obj.time_capped_count = time_capped_count
            evaluations_written += len(ply_rows)

            if on_ply_progress is not None:
                on_ply_progress(analysis_run_id, plies_done, len(moves))

            board.push(played_move)

        # Mark run completed and update preferred run atomically (without overwriting old runs!)
        wall_ms = int(round((time.monotonic() - run_started) * 1000))
        with begin_immediate(db_engine) as session:
            session.execute(
                update(AnalysisRun)
                .where(
                    AnalysisRun.game_id == game_id,
                    AnalysisRun.id != analysis_run_id,
                    AnalysisRun.is_preferred.is_(True),
                )
                .values(is_preferred=False)
            )
            run_obj = session.get(AnalysisRun, analysis_run_id)
            if run_obj is not None:
                run_obj.status = "completed"
                run_obj.is_preferred = True
                run_obj.plies_completed = plies_done
                run_obj.escalations_count = escalations_count
                run_obj.cache_hits_count = cache_hits_count
                run_obj.time_capped_count = time_capped_count
                run_obj.total_wall_time_ms = wall_ms
                run_obj.finished_at_utc = utc_now_iso()

        return AnalysisSummary(
            analysis_run_id=analysis_run_id,
            game_id=game_id,
            status="completed",
            search_profile=profile.name,
            total_plies=len(moves),
            plies_completed=plies_done,
            evaluations_written=evaluations_written,
            escalations_count=escalations_count,
            cache_hits_count=cache_hits_count,
            time_capped_count=time_capped_count,
            total_wall_time_ms=wall_ms,
        )

    except Exception as exc:
        wall_ms = int(round((time.monotonic() - run_started) * 1000))
        with begin_immediate(db_engine) as session:
            run_obj = session.get(AnalysisRun, analysis_run_id)
            if run_obj is not None:
                run_obj.status = "failed"
                run_obj.plies_completed = plies_done
                run_obj.total_wall_time_ms = wall_ms
                run_obj.error_message = f"{type(exc).__name__}: {exc}"
                run_obj.finished_at_utc = utc_now_iso()
        raise
