"""Controlled deterministic MockEngine for offline Phase 2 unit & integration tests."""

from __future__ import annotations

import hashlib
from typing import Any, Callable

import chess

from chesslab.engine.types import (
    EngineCrashError,
    EngineFingerprintData,
    EngineLineResult,
    EngineTimeoutError,
    InvalidPositionError,
    SearchResult,
)
from chesslab.engine.uci_engine import (
    build_terminal_search_result,
    inspect_board_state,
    validate_and_format_pv,
)


class MockEngine:
    """Deterministic fake UCI engine implementing EngineProtocol for offline tests."""

    def __init__(
        self,
        *,
        binary_sha256: str = "mock-binary-sha256-v1",
        nnue_file: str = "mock-nnue-v1.nnue",
        threads: int = 1,
        hash_mb: int = 64,
        show_wdl: bool = True,
        syzygy_signature: str = "none",
        behavior_fn: Callable[[chess.Board, dict[str, Any]], SearchResult] | None = None,
        crash_once_on_call: int | None = None,
        timeout_on_call: int | None = None,
        timeout_always: bool = False,
    ) -> None:
        self._threads = threads
        self._hash_mb = hash_mb
        self._show_wdl = show_wdl
        self._syzygy_signature = syzygy_signature
        self._behavior_fn = behavior_fn
        self._crash_once_on_call = crash_once_on_call
        self._timeout_on_call = timeout_on_call
        self._timeout_always = timeout_always
        self._crashed_already = False

        fp_key = hashlib.sha256(f"{binary_sha256}|{nnue_file}".encode()).hexdigest()
        self._fingerprint = EngineFingerprintData(
            fingerprint_key=fp_key,
            engine_name="MockFish 1.0",
            engine_version="MockFish 1.0",
            binary_path="/mock/stockfish",
            binary_sha256=binary_sha256,
            nnue_file=nnue_file,
            nnue_embedded=True,
            nnue_sha256=None,
            platform_arch="Mock-arm64",
            compiler_info="mock-clang",
            supported_options={"Threads": {"type": "spin", "min": 1, "max": 64}},
        )
        self.started = False
        self.closed = False
        self.restarts = 0
        self.calls: list[dict[str, Any]] = []

    @property
    def fingerprint(self) -> EngineFingerprintData:
        return self._fingerprint

    @property
    def threads(self) -> int:
        return self._threads

    @property
    def hash_mb(self) -> int:
        return self._hash_mb

    @property
    def show_wdl(self) -> bool:
        return self._show_wdl

    @property
    def syzygy_signature(self) -> str:
        return self._syzygy_signature

    def start(self) -> None:
        self.started = True
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self.started = False

    def restart(self) -> None:
        self.restarts += 1
        self.close()
        self.start()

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
        is_terminal, terminal_type, claimable_flags = inspect_board_state(board)
        restricted_uci = root_move.uci() if root_move is not None else None
        if is_terminal and terminal_type is not None:
            return build_terminal_search_result(
                board,
                terminal_type,
                requested_nodes=node_budget,
                movetime_cap_ms=movetime_cap_ms,
                reset_strategy=reset_strategy,
                restricted_move_uci=restricted_uci,
            )
        if root_move is not None and root_move not in board.legal_moves:
            raise InvalidPositionError(f"Illegal root_move {root_move.uci()}")

        call_num = len(self.calls) + 1
        call_info = {
            "call_num": call_num,
            "fen": board.fen(),
            "move_stack_len": len(board.move_stack),
            "node_budget": node_budget,
            "movetime_cap_ms": movetime_cap_ms,
            "multipv": multipv,
            "root_move": restricted_uci,
            "reset_strategy": reset_strategy,
        }
        self.calls.append(call_info)

        if self._crash_once_on_call == call_num and not self._crashed_already:
            self._crashed_already = True
            raise EngineCrashError("Simulated Stockfish crash")
        if self._timeout_always or self._timeout_on_call == call_num:
            raise EngineTimeoutError("Simulated Stockfish timeout")

        if self._behavior_fn is not None:
            return self._behavior_fn(board, call_info)

        # Default deterministic legal response
        legal = sorted(board.legal_moves, key=lambda m: m.uci())
        chosen = root_move if root_move is not None else legal[0]
        is_white = board.turn == chess.WHITE
        mover_cp = 40 if root_move is None else 20
        white_cp = mover_cp if is_white else -mover_cp
        raw_wdl = (350, 500, 150) if root_move is None else (300, 500, 200)
        white_wdl = raw_wdl if is_white else (raw_wdl[2], raw_wdl[1], raw_wdl[0])

        lines: list[EngineLineResult] = []
        count = 1 if root_move is not None else min(multipv, len(legal))
        for rank in range(1, count + 1):
            mv = chosen if rank == 1 else legal[rank - 1]
            pv_uci, pv_san, pv_legal = validate_and_format_pv(board, [mv])
            cp_r = mover_cp - (rank - 1) * 30
            w_cp_r = cp_r if is_white else -cp_r
            lines.append(
                EngineLineResult(
                    multipv_rank=rank,
                    score_type="cp",
                    raw_score_cp=cp_r,
                    raw_score_mate=None,
                    white_score_cp=w_cp_r,
                    white_score_mate=None,
                    mover_score_cp=cp_r,
                    mover_score_mate=None,
                    raw_wdl_win=raw_wdl[0],
                    raw_wdl_draw=raw_wdl[1],
                    raw_wdl_loss=raw_wdl[2],
                    white_wdl_win=white_wdl[0],
                    white_wdl_draw=white_wdl[1],
                    white_wdl_loss=white_wdl[2],
                    is_lowerbound=False,
                    is_upperbound=False,
                    best_move_uci=mv.uci(),
                    pv_uci=pv_uci,
                    pv_san=pv_san,
                    pv_is_legal=pv_legal,
                    depth=14,
                    seldepth=20,
                    nodes=node_budget,
                    nps=400_000,
                    engine_time_ms=50,
                    tbhits=0,
                    hashfull=12,
                )
            )
        return SearchResult(
            lines=lines,
            wall_time_ms=5,
            requested_nodes=node_budget,
            movetime_cap_ms=movetime_cap_ms,
            stop_reason="nodes_limit",
            stop_reason_reliability="inferred",
            is_time_capped=False,
            is_incomplete=False,
            reset_strategy=reset_strategy,
            restricted_move_uci=restricted_uci,
            is_terminal=False,
            terminal_type=None,
            claimable_draw_flags=claimable_flags,
            cache_hit=False,
        )
