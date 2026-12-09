"""Typed engine contracts, errors, and raw Layer-1 evaluation structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import chess


class EngineError(Exception):
    """Base exception for Stockfish / UCI engine errors."""


class EngineStartupError(EngineError):
    """Raised when the engine binary is missing, invalid, or fails UCI handshake."""


class EngineConfigurationError(EngineError):
    """Raised when requested UCI options are unsupported or invalid."""


class EngineCrashError(EngineError):
    """Raised when the Stockfish subprocess terminates unexpectedly."""


class EngineTimeoutError(EngineError):
    """Raised when an engine command exceeds its hard watchdog timeout."""


class InvalidPositionError(EngineError):
    """Raised when a board position or restricted root move is illegal/invalid."""


@dataclass(frozen=True, slots=True)
class EngineFingerprintData:
    """Complete reproducible identity of a Stockfish executable and host platform."""

    fingerprint_key: str
    engine_name: str
    engine_version: str
    binary_path: str
    binary_sha256: str
    nnue_file: str | None
    nnue_embedded: bool
    nnue_sha256: str | None
    platform_arch: str
    compiler_info: str | None
    supported_options: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint_key": self.fingerprint_key,
            "engine_name": self.engine_name,
            "engine_version": self.engine_version,
            "binary_path": self.binary_path,
            "binary_sha256": self.binary_sha256,
            "nnue_file": self.nnue_file,
            "nnue_embedded": self.nnue_embedded,
            "nnue_sha256": self.nnue_sha256,
            "platform_arch": self.platform_arch,
            "compiler_info": self.compiler_info,
            "supported_options": self.supported_options,
        }


@dataclass(frozen=True, slots=True)
class EngineLineResult:
    """One MultiPV evaluation line with strictly separated CP/Mate and raw/White/Mover POV."""

    multipv_rank: int
    score_type: str  # cp | mate | terminal_mate | terminal_draw | none
    raw_score_cp: int | None
    raw_score_mate: int | None
    white_score_cp: int | None
    white_score_mate: int | None
    mover_score_cp: int | None
    mover_score_mate: int | None
    raw_wdl_win: int | None
    raw_wdl_draw: int | None
    raw_wdl_loss: int | None
    white_wdl_win: int | None
    white_wdl_draw: int | None
    white_wdl_loss: int | None
    is_lowerbound: bool
    is_upperbound: bool
    best_move_uci: str | None
    pv_uci: str | None
    pv_san: str | None
    pv_is_legal: bool
    depth: int
    seldepth: int | None
    nodes: int
    nps: int | None
    engine_time_ms: int | None
    tbhits: int | None
    hashfull: int | None

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "multipv_rank": self.multipv_rank,
            "score_type": self.score_type,
            "raw_score_cp": self.raw_score_cp,
            "raw_score_mate": self.raw_score_mate,
            "white_score_cp": self.white_score_cp,
            "white_score_mate": self.white_score_mate,
            "mover_score_cp": self.mover_score_cp,
            "mover_score_mate": self.mover_score_mate,
            "raw_wdl_win": self.raw_wdl_win,
            "raw_wdl_draw": self.raw_wdl_draw,
            "raw_wdl_loss": self.raw_wdl_loss,
            "white_wdl_win": self.white_wdl_win,
            "white_wdl_draw": self.white_wdl_draw,
            "white_wdl_loss": self.white_wdl_loss,
            "is_lowerbound": self.is_lowerbound,
            "is_upperbound": self.is_upperbound,
            "best_move_uci": self.best_move_uci,
            "pv_uci": self.pv_uci,
            "pv_san": self.pv_san,
            "pv_is_legal": self.pv_is_legal,
            "depth": self.depth,
            "seldepth": self.seldepth,
            "nodes": self.nodes,
            "nps": self.nps,
            "engine_time_ms": self.engine_time_ms,
            "tbhits": self.tbhits,
            "hashfull": self.hashfull,
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any]) -> EngineLineResult:
        return cls(**data)


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Complete result of a single free, restricted, or terminal position search."""

    lines: list[EngineLineResult]
    wall_time_ms: int
    requested_nodes: int
    movetime_cap_ms: int
    stop_reason: str  # nodes_limit | movetime_cap | mate_found | terminal | cache_hit | unknown | error
    stop_reason_reliability: str  # exact | inferred | unknown
    is_time_capped: bool
    is_incomplete: bool
    reset_strategy: str
    restricted_move_uci: str | None = None
    is_terminal: bool = False
    terminal_type: str | None = None
    claimable_draw_flags: list[str] = field(default_factory=list)
    cache_hit: bool = False

    @property
    def primary_line(self) -> EngineLineResult | None:
        return self.lines[0] if self.lines else None

    @property
    def has_bound_score(self) -> bool:
        return any(l.is_lowerbound or l.is_upperbound for l in self.lines)

    @property
    def is_cacheable(self) -> bool:
        """Only complete, non-time-capped, non-bound, legal-PV engine searches may be cached."""
        if self.is_terminal or self.is_time_capped or self.is_incomplete:
            return False
        if not self.lines or self.has_bound_score:
            return False
        if any(not l.pv_is_legal for l in self.lines):
            return False
        return self.stop_reason in ("nodes_limit", "mate_found")


class EngineProtocol(Protocol):
    """Structural interface implemented by both StockfishEngine and MockEngine."""

    @property
    def fingerprint(self) -> EngineFingerprintData: ...

    @property
    def threads(self) -> int: ...

    @property
    def hash_mb(self) -> int: ...

    @property
    def show_wdl(self) -> bool: ...

    @property
    def syzygy_signature(self) -> str: ...

    def start(self) -> None: ...

    def close(self) -> None: ...

    def restart(self) -> None: ...

    def analyze_position(
        self,
        board: chess.Board,
        *,
        node_budget: int,
        movetime_cap_ms: int,
        multipv: int = 1,
        root_move: chess.Move | None = None,
        reset_strategy: str = "ucinewgame",
    ) -> SearchResult: ...
