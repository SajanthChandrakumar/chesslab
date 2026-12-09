"""Explicit opt-in integration tests requiring a real installed Stockfish binary.

Run with: `.venv/bin/pytest -m stockfish -v`
"""

from __future__ import annotations

import shutil
from pathlib import Path

import chess
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from chesslab.config import load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import Evaluation, Game
from chesslab.db.session import create_db_engine
from chesslab.engine.analyzer import analyze_game
from chesslab.engine.profiles import AdaptiveConfig
from chesslab.engine.uci_engine import StockfishEngine
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.sync_service import SyncService
from tests.fixtures.synthetic_games import (
    PGN_SPECIAL_MOVES,
    make_live_game,
    make_profile_payload,
    make_stats_payload,
)

pytestmark = pytest.mark.stockfish


def _stockfish_path() -> str:
    settings = load_settings(env_file=None)
    resolved = shutil.which(settings.stockfish_path) or settings.stockfish_path
    if not Path(resolved).is_file():
        pytest.skip(f"Stockfish binary not found at {resolved}")
    return resolved


def test_real_stockfish_handshake_wdl_mate_and_root_moves():
    sf_path = _stockfish_path()
    with StockfishEngine(sf_path, threads=1, hash_mb=32, show_wdl=True) as eng:
        fp = eng.fingerprint
        assert "Stockfish" in fp.engine_name
        assert len(fp.binary_sha256) == 64
        assert "UCI_ShowWDL" in fp.supported_options

        # Mate in 1 position: 1.Rd8#
        b_mate1 = chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1")
        res = eng.analyze_position(
            b_mate1, node_budget=50_000, movetime_cap_ms=5_000, multipv=1
        )
        assert res.primary_line is not None
        assert res.primary_line.score_type == "mate"
        assert res.primary_line.raw_score_mate == 1
        assert res.primary_line.raw_score_cp is None  # NEVER converted to CP!
        assert res.primary_line.best_move_uci == "d1d8"
        assert res.primary_line.pv_is_legal is True

        # Restricted root_move (`searchmoves`) forces analysis of a non-mating move
        res_restricted = eng.analyze_position(
            b_mate1,
            node_budget=50_000,
            movetime_cap_ms=5_000,
            root_move=chess.Move.from_uci("g1f1"),
        )
        assert res_restricted.restricted_move_uci == "g1f1"
        assert res_restricted.primary_line is not None
        assert res_restricted.primary_line.best_move_uci == "g1f1"
        assert res_restricted.primary_line.raw_wdl_win is not None


def test_real_stockfish_cold_tt_reproducibility_and_full_game_analysis(tmp_path: Path):
    sf_path = _stockfish_path()
    db_url = f"sqlite:///{tmp_path / 'sf_int.db'}"
    upgrade_database(db_url)
    db_engine = create_db_engine(db_url)
    settings = load_settings(env_file=None, overrides={"DATABASE_URL": db_url, "CHESSCOM_USERNAME": "testplayera"})

    g1 = make_live_game(pgn=PGN_SPECIAL_MOVES)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/testplayera"):
            return httpx.Response(200, json=make_profile_payload(), headers={"ETag": 'W/"p"'})
        if req.url.path.endswith("/stats"):
            return httpx.Response(200, json=make_stats_payload(), headers={"ETag": 'W/"s"'})
        if req.url.path.endswith("/archives"):
            return httpx.Response(
                200,
                json={"archives": ["https://api.chess.com/pub/player/testplayera/games/2025/05"]},
                headers={"ETag": 'W/"a"'},
            )
        return httpx.Response(200, json={"games": [g1]}, headers={"ETag": 'W/"m"'})

    with ChessComClient(
        transport=httpx.MockTransport(handler), min_request_interval_seconds=0.0
    ) as client:
        SyncService(db_engine, client, settings).sync_games(mode="full")

    with Session(db_engine) as session:
        gid = session.scalar(select(Game.id))
    assert gid is not None

    with StockfishEngine(sf_path, threads=1, hash_mb=32, show_wdl=True) as eng:
        # Cold-TT repeatability on starting position
        b = chess.Board()
        r1 = eng.analyze_position(b, node_budget=50_000, movetime_cap_ms=5_000, reset_strategy="ucinewgame")
        r2 = eng.analyze_position(b, node_budget=50_000, movetime_cap_ms=5_000, reset_strategy="ucinewgame")
        assert r1.primary_line is not None and r2.primary_line is not None
        assert r1.primary_line.best_move_uci == r2.primary_line.best_move_uci
        assert r1.primary_line.raw_score_cp == r2.primary_line.raw_score_cp
        assert r1.primary_line.nodes == r2.primary_line.nodes

        # Full game analysis with Paired Root + Cache
        s1 = analyze_game(
            db_engine,
            eng,
            gid,
            profile_name="quick",
            node_budget_override=50_000,
            paired_root_enabled=True,
            adaptive_config=AdaptiveConfig(enabled=False),
            use_cache=True,
        )
        assert s1.status == "completed"
        assert s1.plies_completed == 7

        # Second run hits cache 100%
        s2 = analyze_game(
            db_engine,
            eng,
            gid,
            profile_name="quick",
            node_budget_override=50_000,
            paired_root_enabled=True,
            adaptive_config=AdaptiveConfig(enabled=False),
            use_cache=True,
        )
        assert s2.cache_hits_count == s2.evaluations_written

    with Session(db_engine) as session:
        evals = list(
            session.scalars(
                select(Evaluation).where(Evaluation.analysis_run_id == s1.analysis_run_id)
            )
        )
        assert all(e.pv_is_legal for e in evals)
        # Ply 7 is 4.Qxf7# -> Stockfish must detect Mate in 1!
        p7 = next(e for e in evals if e.ply == 7 and e.search_type == "root_free")
        assert p7.score_type == "mate"
        assert p7.raw_score_mate == 1
        assert p7.best_move_uci == "h5f7"
    db_engine.dispose()
