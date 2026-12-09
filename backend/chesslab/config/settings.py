"""Typed configuration loader with .env file support and strict validation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


def _parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file without external dependencies."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _get_str(env: dict[str, str], key: str, default: str) -> str:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def _get_int(env: dict[str, str], key: str, default: int, *, minimum: int = 0) -> int:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        val = default
    else:
        try:
            val = int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid integer for {key}: {raw!r}") from exc
    if val < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {val}")
    return val


def _get_float(
    env: dict[str, str], key: str, default: float, *, minimum: float = 0.0
) -> float:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        val = default
    else:
        try:
            val = float(raw.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid float for {key}: {raw!r}") from exc
    if val < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {val}")
    return val


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings for ChessLab Phase 1."""

    env: str = "development"
    log_level: str = "INFO"
    log_format: str = "json"  # "json" or "text"

    # Chess.com Published-Data API
    chesscom_username: str = "sajanthinio"
    chesscom_api_base_url: str = "https://api.chess.com/pub"
    chesscom_user_agent: str = (
        "ChessLab/0.1 (self-hosted personal chess analysis; contact: local-user)"
    )
    chesscom_request_timeout_seconds: float = 15.0
    chesscom_min_request_interval_seconds: float = 0.2
    chesscom_max_retries: int = 3
    chesscom_backoff_base_seconds: float = 1.0
    chesscom_backoff_max_seconds: float = 60.0
    chesscom_recent_revalidate_hours: int = 24
    chesscom_historical_revalidate_days: int = 7

    # SQLite WAL persistence
    database_url: str = "sqlite:///./data/chesslab.db"
    sqlite_busy_timeout_ms: int = 5000

    # Stockfish Analysis Core (Phase 2 — experimental baseline defaults)
    stockfish_path: str = "/opt/homebrew/bin/stockfish"
    stockfish_workers: int = 2
    stockfish_threads_per_worker: int = 1
    stockfish_hash_mb: int = 64
    stockfish_default_profile: str = "standard"
    stockfish_movetime_cap_ms: int = 10000
    stockfish_reset_strategy: str = "ucinewgame"
    worker_lease_seconds: int = 120
    worker_max_attempts: int = 3
    syzygy_path: str = ""

    def __post_init__(self) -> None:
        parsed = urlparse(self.chesscom_api_base_url)
        if parsed.scheme != "https" or parsed.netloc.lower() != "api.chess.com":
            raise ValueError(
                "Only official https://api.chess.com/pub endpoints are permitted; "
                f"got {self.chesscom_api_base_url!r}"
            )
        if not parsed.path.startswith("/pub"):
            raise ValueError(
                "Chess.com API base URL path must start with '/pub'; "
                f"got {self.chesscom_api_base_url!r}"
            )
        if not self.chesscom_username.strip():
            raise ValueError("CHESSCOM_USERNAME must not be empty")
        if self.log_format not in ("json", "text"):
            raise ValueError(
                f"CHESSLAB_LOG_FORMAT must be 'json' or 'text', got {self.log_format!r}"
            )
        if not self.database_url.startswith("sqlite"):
            raise ValueError(
                f"Phase 1/2 supports SQLite database URLs only, got {self.database_url!r}"
            )
        if self.stockfish_default_profile not in ("quick", "standard", "deep", "validation"):
            raise ValueError(
                f"Invalid STOCKFISH_DEFAULT_PROFILE: {self.stockfish_default_profile!r}"
            )
        if self.stockfish_reset_strategy not in (
            "ucinewgame",
            "clear_hash",
            "ucinewgame_and_clear_hash",
            "none",
        ):
            raise ValueError(
                f"Invalid STOCKFISH_RESET_STRATEGY: {self.stockfish_reset_strategy!r}"
            )


def load_settings(
    env_file: str | Path | None = ".env",
    overrides: dict[str, str] | None = None,
) -> Settings:
    """Load settings from optional .env file, process environment, and explicit overrides.

    Precedence (highest wins): overrides > os.environ > env_file > defaults.
    """
    merged: dict[str, str] = {}
    if env_file is not None:
        merged.update(_parse_env_file(Path(env_file)))
    merged.update(os.environ)
    if overrides:
        merged.update({k: v for k, v in overrides.items() if v is not None})

    return Settings(
        env=_get_str(merged, "CHESSLAB_ENV", "development"),
        log_level=_get_str(merged, "CHESSLAB_LOG_LEVEL", "INFO").upper(),
        log_format=_get_str(merged, "CHESSLAB_LOG_FORMAT", "json").lower(),
        chesscom_username=_get_str(merged, "CHESSCOM_USERNAME", "sajanthinio"),
        chesscom_api_base_url=_get_str(
            merged, "CHESSCOM_API_BASE_URL", "https://api.chess.com/pub"
        ).rstrip("/"),
        chesscom_user_agent=_get_str(
            merged,
            "CHESSCOM_USER_AGENT",
            "ChessLab/0.1 (self-hosted personal chess analysis; contact: local-user)",
        ),
        chesscom_request_timeout_seconds=_get_float(
            merged, "CHESSCOM_REQUEST_TIMEOUT_SECONDS", 15.0, minimum=1.0
        ),
        chesscom_min_request_interval_seconds=_get_float(
            merged, "CHESSCOM_MIN_REQUEST_INTERVAL_SECONDS", 0.2, minimum=0.0
        ),
        chesscom_max_retries=_get_int(merged, "CHESSCOM_MAX_RETRIES", 3, minimum=0),
        chesscom_backoff_base_seconds=_get_float(
            merged, "CHESSCOM_BACKOFF_BASE_SECONDS", 1.0, minimum=0.0
        ),
        chesscom_backoff_max_seconds=_get_float(
            merged, "CHESSCOM_BACKOFF_MAX_SECONDS", 60.0, minimum=1.0
        ),
        chesscom_recent_revalidate_hours=_get_int(
            merged, "CHESSCOM_RECENT_REVALIDATE_HOURS", 24, minimum=0
        ),
        chesscom_historical_revalidate_days=_get_int(
            merged, "CHESSCOM_HISTORICAL_REVALIDATE_DAYS", 7, minimum=0
        ),
        database_url=_get_str(merged, "DATABASE_URL", "sqlite:///./data/chesslab.db"),
        sqlite_busy_timeout_ms=_get_int(
            merged, "SQLITE_BUSY_TIMEOUT_MS", 5000, minimum=100
        ),
        stockfish_path=_get_str(merged, "STOCKFISH_PATH", "/opt/homebrew/bin/stockfish"),
        stockfish_workers=_get_int(merged, "STOCKFISH_WORKERS", 2, minimum=1),
        stockfish_threads_per_worker=_get_int(
            merged, "STOCKFISH_THREADS_PER_WORKER", 1, minimum=1
        ),
        stockfish_hash_mb=_get_int(merged, "STOCKFISH_HASH_MB", 64, minimum=1),
        stockfish_default_profile=_get_str(
            merged, "STOCKFISH_DEFAULT_PROFILE", "standard"
        ).lower(),
        stockfish_movetime_cap_ms=_get_int(
            merged, "STOCKFISH_MOVETIME_CAP_MS", 10000, minimum=100
        ),
        stockfish_reset_strategy=_get_str(
            merged, "STOCKFISH_RESET_STRATEGY", "ucinewgame"
        ).lower(),
        worker_lease_seconds=_get_int(merged, "WORKER_LEASE_SECONDS", 120, minimum=10),
        worker_max_attempts=_get_int(merged, "WORKER_MAX_ATTEMPTS", 3, minimum=1),
        syzygy_path=_get_str(merged, "SYZYGY_PATH", ""),
    )
