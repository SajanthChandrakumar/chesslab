"""Stockfish Analysis Core package (Phase 2)."""

from chesslab.engine.profiles import (
    SEARCH_PROFILES,
    AdaptiveConfig,
    SearchProfile,
    get_search_profile,
)
from chesslab.engine.types import (
    EngineConfigurationError,
    EngineCrashError,
    EngineError,
    EngineFingerprintData,
    EngineLineResult,
    EngineProtocol,
    EngineStartupError,
    EngineTimeoutError,
    InvalidPositionError,
    SearchResult,
)
from chesslab.engine.uci_engine import StockfishEngine, inspect_board_state

__all__ = [
    "AdaptiveConfig",
    "EngineConfigurationError",
    "EngineCrashError",
    "EngineError",
    "EngineFingerprintData",
    "EngineLineResult",
    "EngineProtocol",
    "EngineStartupError",
    "EngineTimeoutError",
    "InvalidPositionError",
    "SEARCH_PROFILES",
    "SearchProfile",
    "SearchResult",
    "StockfishEngine",
    "get_search_profile",
    "inspect_board_state",
]
