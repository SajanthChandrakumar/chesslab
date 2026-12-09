"""History-, configuration-, and engine-version-aware Stockfish position cache.

Guarantees (Phase 2 / Section 9):
  - Cache key binds full FEN, position history hash (repetition context), halfmove clock,
    engine binary SHA-256, NNUE fingerprint, Threads, Hash, WDL flag, node budget,
    MultiPV, restricted root move, reset strategy, and Syzygy signature.
  - Incomplete, time-capped, bound-score, terminal, or illegal-PV searches are NEVER
    cached or reused as complete reference analyses.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from chesslab.db.models import EngineFingerprint, PositionCache, utc_now_iso
from chesslab.db.session import begin_immediate
from chesslab.engine.types import (
    EngineFingerprintData,
    EngineLineResult,
    SearchResult,
)


def build_position_cache_key(
    *,
    fen_before: str,
    position_history_hash: str,
    halfmove_clock: int,
    binary_sha256: str,
    nnue_fingerprint: str,
    threads: int,
    hash_mb: int,
    show_wdl: bool,
    node_budget: int,
    multipv: int,
    restricted_move_uci: str | None,
    reset_strategy: str,
    syzygy_signature: str,
) -> str:
    """Compute a deterministic SHA-256 cache key over all position and engine dimensions."""
    parts = [
        fen_before.strip(),
        position_history_hash.strip(),
        str(int(halfmove_clock)),
        binary_sha256.strip(),
        nnue_fingerprint.strip(),
        f"t={int(threads)}",
        f"h={int(hash_mb)}",
        f"wdl={int(bool(show_wdl))}",
        f"nodes={int(node_budget)}",
        f"mpv={int(multipv)}",
        f"rm={restricted_move_uci or '*'}",
        f"rst={reset_strategy}",
        f"syz={syzygy_signature or 'none'}",
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def nnue_fingerprint_string(fp: EngineFingerprintData) -> str:
    if fp.nnue_sha256:
        return f"file:{fp.nnue_file}:{fp.nnue_sha256}"
    if fp.nnue_file:
        return f"embedded:{fp.nnue_file}"
    return "none"


def ensure_engine_fingerprint(
    db_engine: Engine, fp: EngineFingerprintData
) -> int:
    """Idempotently persist an EngineFingerprint row and return its primary key ID."""
    with Session(db_engine) as session:
        existing_id = session.scalar(
            select(EngineFingerprint.id).where(
                EngineFingerprint.fingerprint_key == fp.fingerprint_key
            )
        )
        if existing_id is not None:
            return int(existing_id)

    with begin_immediate(db_engine) as session:
        existing = session.scalar(
            select(EngineFingerprint).where(
                EngineFingerprint.fingerprint_key == fp.fingerprint_key
            )
        )
        if existing is not None:
            return existing.id

        row = EngineFingerprint(
            fingerprint_key=fp.fingerprint_key,
            engine_name=fp.engine_name,
            engine_version=fp.engine_version,
            binary_path=fp.binary_path,
            binary_sha256=fp.binary_sha256,
            nnue_file=fp.nnue_file,
            nnue_embedded=fp.nnue_embedded,
            nnue_sha256=fp.nnue_sha256,
            platform_arch=fp.platform_arch,
            compiler_info=fp.compiler_info,
            supported_options_json=json.dumps(
                fp.supported_options, sort_keys=True, ensure_ascii=False
            ),
            created_at_utc=utc_now_iso(),
        )
        session.add(row)
        session.flush()
        return row.id


def lookup_position_cache(
    db_engine: Engine,
    cache_key: str,
    *,
    requested_nodes: int,
    movetime_cap_ms: int,
    reset_strategy: str,
    restricted_move_uci: str | None,
    claimable_draw_flags: list[str],
) -> SearchResult | None:
    """Look up a complete, exact cached search result and update hit counters."""
    with Session(db_engine) as session:
        row = session.get(PositionCache, cache_key)
        if row is None:
            return None
        payload_str = row.payload_json

    try:
        payload: dict[str, Any] = json.loads(payload_str)
        lines = [
            EngineLineResult.from_cache_dict(item) for item in payload.get("lines", [])
        ]
    except Exception:
        return None

    if not lines:
        return None

    # Update hit counters in a tiny atomic write transaction
    with begin_immediate(db_engine) as session:
        cached = session.get(PositionCache, cache_key)
        if cached is not None:
            cached.hit_count += 1
            cached.last_hit_at_utc = utc_now_iso()

    return SearchResult(
        lines=lines,
        wall_time_ms=0,
        requested_nodes=requested_nodes,
        movetime_cap_ms=movetime_cap_ms,
        stop_reason="cache_hit",
        stop_reason_reliability="exact",
        is_time_capped=False,
        is_incomplete=False,
        reset_strategy=reset_strategy,
        restricted_move_uci=restricted_move_uci,
        is_terminal=False,
        terminal_type=None,
        claimable_draw_flags=list(claimable_draw_flags),
        cache_hit=True,
    )


def store_position_cache(
    db_engine: Engine,
    *,
    cache_key: str,
    engine_fingerprint_id: int,
    epd: str,
    position_history_hash: str,
    halfmove_clock: int,
    search_profile: str,
    node_budget: int,
    multipv: int,
    restricted_move_uci: str | None,
    reset_strategy: str,
    result: SearchResult,
) -> bool:
    """Persist a SearchResult into `position_cache` ONLY if it is exact and complete."""
    if not result.is_cacheable:
        return False

    payload_json = json.dumps(
        {
            "stop_reason": result.stop_reason,
            "stop_reason_reliability": result.stop_reason_reliability,
            "lines": [line.to_cache_dict() for line in result.lines],
        },
        ensure_ascii=False,
    )
    now = utc_now_iso()
    with begin_immediate(db_engine) as session:
        if session.get(PositionCache, cache_key) is not None:
            return False
        session.add(
            PositionCache(
                cache_key=cache_key,
                engine_fingerprint_id=engine_fingerprint_id,
                epd=epd,
                position_history_hash=position_history_hash,
                halfmove_clock=halfmove_clock,
                search_profile=search_profile,
                node_budget=node_budget,
                multipv=multipv,
                restricted_move_uci=restricted_move_uci,
                reset_strategy=reset_strategy,
                payload_json=payload_json,
                created_at_utc=now,
                last_hit_at_utc=now,
                hit_count=0,
            )
        )
    return True
