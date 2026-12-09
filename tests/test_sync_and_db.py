"""Offline integration tests for SQLite WAL DB, Alembic migrations, idempotent sync,
ETag transactionality, metadata updates, identity conflicts, and crash recovery.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from chesslab.config.settings import Settings
from chesslab.db.migrate import downgrade_database, upgrade_database
from chesslab.db.models import (
    Game,
    IdentityConflict,
    ImportRun,
    Move,
    Player,
    RatingSnapshot,
    SyncState,
)
from chesslab.db.session import begin_immediate, create_db_engine, get_sqlite_pragmas
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.quality_report import build_import_status, build_quality_report
from chesslab.ingestion.sync_service import SyncService
from tests.fixtures.synthetic_games import (
    CHESS960_START_FEN,
    PGN_CASTLING_EP_PROMO,
    PGN_CHESS960,
    PGN_DAILY,
    PGN_SPECIAL_MOVES,
    make_live_game,
    make_profile_payload,
    make_stats_payload,
)


def _setup_db(tmp_path: Path):
    db_path = tmp_path / "chesslab_test.db"
    db_url = f"sqlite:///{db_path}"
    upgrade_database(db_url)
    engine = create_db_engine(db_url)
    settings = Settings(
        chesscom_username="testplayera",
        database_url=db_url,
        chesscom_min_request_interval_seconds=0.0,
        chesscom_recent_revalidate_hours=24,
        chesscom_historical_revalidate_days=7,
    )
    return db_url, engine, settings


class FakeChessComServer:
    """In-memory mock of official Chess.com PubAPI endpoints with real ETag/304 semantics."""

    def __init__(self, archives: dict[str, tuple[str, list[dict[str, Any]]]]) -> None:
        self.profile = make_profile_payload("testplayera")
        self.profile_etag = 'W/"prof-1"'
        self.stats = make_stats_payload()
        self.stats_etag = 'W/"stats-1"'
        self.archives = archives  # {"2025/04": ('W/"a1"', [...])}
        self.archives_etag = 'W/"idx-1"'
        self.requests: list[tuple[str, str | None]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        inm = request.headers.get("if-none-match")
        path = request.url.path
        self.requests.append((path, inm))

        if path == "/pub/player/testplayera":
            if inm == self.profile_etag:
                return httpx.Response(304, headers={"ETag": self.profile_etag})
            return httpx.Response(
                200, json=self.profile, headers={"ETag": self.profile_etag}
            )

        if path == "/pub/player/testplayera/stats":
            if inm == self.stats_etag:
                return httpx.Response(304, headers={"ETag": self.stats_etag})
            return httpx.Response(
                200, json=self.stats, headers={"ETag": self.stats_etag}
            )

        if path == "/pub/player/testplayera/games/archives":
            if inm == self.archives_etag:
                return httpx.Response(304, headers={"ETag": self.archives_etag})
            urls = [
                f"https://api.chess.com/pub/player/testplayera/games/{ym}"
                for ym in sorted(self.archives.keys())
            ]
            return httpx.Response(
                200, json={"archives": urls}, headers={"ETag": self.archives_etag}
            )

        if "/games/" in path:
            ym = "/".join(path.rstrip("/").split("/")[-2:])
            if ym in self.archives:
                etag, games = self.archives[ym]
                if inm == etag:
                    return httpx.Response(304, headers={"ETag": etag})
                return httpx.Response(
                    200, json={"games": games}, headers={"ETag": etag}
                )
        return httpx.Response(404, json={"message": "not found"})


def test_alembic_roundtrip_and_sqlite_wal_integrity(tmp_path: Path):
    db_url, engine, _ = _setup_db(tmp_path)
    pragmas = get_sqlite_pragmas(engine)
    assert pragmas["journal_mode"].lower() == "wal"
    assert pragmas["foreign_keys"] == 1
    assert pragmas["busy_timeout"] == 5000

    # FK constraint must reject orphan moves
    with pytest.raises(IntegrityError):
        with begin_immediate(engine) as session:
            session.add(
                Move(
                    game_id=99999,
                    ply=1,
                    fullmove_number=1,
                    side_to_move="white",
                    san="e4",
                    uci="e2e4",
                    fen_before="a",
                    fen_after="b",
                    epd_before="a",
                    position_history_hash="h",
                    halfmove_clock_before=0,
                    legal_moves_count=20,
                    is_capture=False,
                    is_check=False,
                    is_checkmate=False,
                )
            )
    engine.dispose()

    # Downgrade -> upgrade roundtrip must succeed cleanly
    downgrade_database(db_url, revision="base")
    upgrade_database(db_url, revision="head")


def test_full_import_empty_archive_repeated_import_and_accuracy_update(tmp_path: Path):
    _, engine, settings = _setup_db(tmp_path)
    g1 = make_live_game(
        uuid="11111111-1111-4111-8111-111111111111",
        url="https://www.chess.com/game/live/1000001",
        pgn=PGN_SPECIAL_MOVES,
        accuracies=None,
    )
    g_daily = make_live_game(
        uuid="22222222-2222-4222-8222-222222222222",
        url="https://www.chess.com/game/daily/2000001",
        pgn=PGN_DAILY,
        time_class="daily",
        time_control="1/604800",
        white_result="agreed",
        black_result="agreed",
        start_time=1744272000,
        end_time=1744365600,
    )
    g_960 = make_live_game(
        uuid="33333333-3333-4333-8333-333333333333",
        url="https://www.chess.com/game/live/3000001",
        pgn=PGN_CHESS960,
        rules="chess960",
        initial_setup=CHESS960_START_FEN,
        eco=None,
    )

    server = FakeChessComServer(
        {
            "2025/04": ('W/"apr-1"', [g1, g_daily]),
            "2025/05": ('W/"may-1"', [g_960]),
            "2026/06": ('W/"jun-empty"', []),  # empty archive!
        }
    )

    t0 = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    with ChessComClient(
        transport=httpx.MockTransport(server.handler),
        min_request_interval_seconds=0.0,
    ) as client:
        svc = SyncService(engine, client, settings, now_fn=lambda: t0)

        # 1st full import
        s1 = svc.sync_games(mode="full")
        assert s1.status == "completed"
        assert s1.archives_total == 3
        assert s1.archives_fetched == 3
        assert s1.games_inserted == 3
        assert s1.moves_inserted == 7 + 2 + 3  # 12 total moves

        # 2nd full import -> 304 on all 3 archives, 0 inserts, 0 duplicates
        s2 = svc.sync_games(mode="full")
        assert s2.status == "completed"
        assert s2.archives_304 == 3
        assert s2.archives_fetched == 0
        assert s2.games_inserted == 0
        assert s2.moves_inserted == 0

        # Retroactive accuracy addition on historical archive 2025/04 + 8 days later incremental sync
        g1_updated = dict(g1)
        g1_updated["accuracies"] = {"white": 91.2, "black": 62.4}
        server.archives["2025/04"] = ('W/"apr-2"', [g1_updated, g_daily])

        t_later = t0 + timedelta(days=8)
        svc_later = SyncService(engine, client, settings, now_fn=lambda: t_later)
        s3 = svc_later.sync_games(mode="incremental")
        assert s3.status == "completed"
        assert s3.archives_fetched == 1  # 2025/04 changed ETag
        assert s3.archives_304 == 2  # 2025/05 & 2026/06 returned 304
        assert s3.games_inserted == 0
        assert s3.games_updated == 1
        assert s3.games_unchanged == 1
        assert s3.moves_inserted == 0  # NO duplicate moves!

    with Session(engine) as session:
        assert session.scalar(select(func.count(Game.id))) == 3
        assert session.scalar(select(func.count(Move.id))) == 12
        updated_g1 = session.scalar(
            select(Game).where(
                Game.external_uuid == "11111111-1111-4111-8111-111111111111"
            )
        )
        assert updated_g1 is not None
        assert updated_g1.chesscom_accuracy_white == 91.2
        assert updated_g1.chesscom_accuracy_black == 62.4
        assert updated_g1.accuracies_updated_at_utc is not None
        assert updated_g1.metadata_updated_at_utc is not None

        # Verify empty archive 2026/06 recorded cleanly
        empty_state = session.scalar(
            select(SyncState).where(SyncState.resource_key == "2026/06")
        )
        assert empty_state is not None
        assert empty_state.import_complete is True
        assert empty_state.games_count_last_seen == 0

    status = build_import_status(engine)
    assert status["counts"]["v1_analysis_eligible_games"] == 1
    assert status["empty_archives"] == ["2026/06"]

    report = build_quality_report(engine)
    assert report["integrity_checks"]["duplicate_external_urls"] == 0
    assert report["integrity_checks"]["duplicate_external_uuids"] == 0
    assert report["integrity_checks"]["ply_count_mismatches"] == 0
    engine.dispose()


def test_duplicate_games_and_identity_conflicts_never_silently_merged(tmp_path: Path):
    _, engine, settings = _setup_db(tmp_path)

    g_base = make_live_game(
        uuid="aaaaaaaa-1111-4111-8111-111111111111",
        url="https://www.chess.com/game/live/500001",
    )
    # Exact duplicate in same archive -> idempotent unchanged
    g_exact_dup = dict(g_base)
    # Conflict 1: Same UUID, DIFFERENT URL
    g_conflict_url = make_live_game(
        uuid="aaaaaaaa-1111-4111-8111-111111111111",
        url="https://www.chess.com/game/live/999999",
    )
    # Conflict 2: Same URL, DIFFERENT UUID
    g_conflict_uuid = make_live_game(
        uuid="bbbbbbbb-2222-4222-8222-222222222222",
        url="https://www.chess.com/game/live/500001",
    )
    # Two games missing BOTH uuid & url with identical PGN but different end_time -> must NOT collide!
    g_fallback_1 = make_live_game(
        uuid=None, url=None, end_time=1715342520, pgn=PGN_SPECIAL_MOVES
    )
    g_fallback_2 = make_live_game(
        uuid=None, url=None, end_time=1715349999, pgn=PGN_SPECIAL_MOVES
    )

    server = FakeChessComServer(
        {
            "2026/12": (
                'W/"dec-1"',
                [
                    g_base,
                    g_exact_dup,
                    g_conflict_url,
                    g_conflict_uuid,
                    g_fallback_1,
                    g_fallback_2,
                ],
            )
        }
    )

    with ChessComClient(
        transport=httpx.MockTransport(server.handler),
        min_request_interval_seconds=0.0,
    ) as client:
        svc = SyncService(engine, client, settings)
        summary = svc.sync_games(mode="full")

    assert summary.games_inserted == 3  # g_base + 2 distinct composite_fallback games
    assert summary.games_unchanged == 1  # g_exact_dup
    assert summary.games_skipped_conflict == 2  # g_conflict_url + g_conflict_uuid

    with Session(engine) as session:
        conflicts = list(session.scalars(select(IdentityConflict)))
        conflict_types = {c.conflict_type for c in conflicts}
        assert "uuid_matches_different_url" in conflict_types
        assert "url_matches_different_uuid" in conflict_types
        assert session.scalar(select(func.count(Game.id))) == 3
    engine.dispose()


def test_etag_consistency_after_failed_transaction_and_resume_recovery(tmp_path: Path):
    _, engine, settings = _setup_db(tmp_path)
    g1 = make_live_game(
        uuid="11111111-1111-4111-8111-111111111111",
        url="https://www.chess.com/game/live/1000001",
    )
    g2 = make_live_game(
        uuid="44444444-4444-4444-8444-444444444444",
        url="https://www.chess.com/game/live/1000002",
        pgn=PGN_CASTLING_EP_PROMO,
        time_class="bullet",
        time_control="20+1",
    )
    server = FakeChessComServer(
        {
            "2025/04": ('W/"ok-1"', [g1]),
            "2025/05": ('W/"fail-first"', [g2]),
        }
    )

    def fail_on_second_archive(archive_month: str, _session: Session) -> None:
        if archive_month == "2025/05":
            raise RuntimeError("Simulated DB crash before commit")

    with ChessComClient(
        transport=httpx.MockTransport(server.handler),
        min_request_interval_seconds=0.0,
    ) as client:
        failing_svc = SyncService(
            engine, client, settings, after_archive_games_hook=fail_on_second_archive
        )
        with pytest.raises(RuntimeError, match="Simulated DB crash"):
            failing_svc.sync_games(mode="full")

        # Verify archive 1 committed cleanly, while archive 2 rolled back BOTH games AND ETag!
        with Session(engine) as session:
            assert session.scalar(select(func.count(Game.id))) == 1
            s_apr = session.scalar(
                select(SyncState).where(SyncState.resource_key == "2025/04")
            )
            s_may = session.scalar(
                select(SyncState).where(SyncState.resource_key == "2025/05")
            )
            assert s_apr is not None and s_apr.etag == 'W/"ok-1"' and s_apr.import_complete
            assert s_may is not None and s_may.etag is None and s_may.import_complete is False  # ETag MUST NOT have been stored!
            failed_run = session.scalar(select(ImportRun).order_by(ImportRun.id.desc()))
            assert failed_run is not None and failed_run.status == "failed"

        # Resume cleanly without crash hook -> 2025/04 gets 304, 2025/05 imports completely!
        ok_svc = SyncService(engine, client, settings)
        resumed = ok_svc.sync_games(mode="full")
        assert resumed.status == "completed"
        assert resumed.archives_304 == 1
        assert resumed.archives_fetched == 1
        assert resumed.games_inserted == 1

        # Verify HTTP 304 CANNOT mask missing local data: delete local game from 2025/04
        with begin_immediate(engine) as session:
            session.execute(delete(Game).where(Game.archive_month == "2025/04"))

        server.requests.clear()
        repaired = ok_svc.sync_games(mode="incremental")
        assert repaired.games_inserted == 1
        # Must NOT have sent If-None-Match for 2025/04 because local data was missing!
        apr_reqs = [inm for path, inm in server.requests if path.endswith("/2025/04")]
        assert apr_reqs == [None]

    with Session(engine) as session:
        assert session.scalar(select(func.count(Game.id))) == 2
        assert session.scalar(select(func.count(RatingSnapshot.id))) == 4
    engine.dispose()


def test_http_200_identical_json_reimport_is_idempotent(tmp_path: Path):
    """Phase-1 Preflight check: re-importing identical JSON via HTTP 200 (not 304)
    must produce 0 duplicate games, 0 duplicate moves, and 0 spurious updates.
    """
    _, engine, settings = _setup_db(tmp_path)
    g1 = make_live_game(
        uuid="55555555-5555-4555-8555-555555555555",
        url="https://www.chess.com/game/live/7000001",
        pgn=PGN_SPECIAL_MOVES,
        white_result="win",
        black_result="timeout",
    )
    server = FakeChessComServer({"2025/04": ('W/"etag-v1"', [g1])})

    with ChessComClient(
        transport=httpx.MockTransport(server.handler),
        min_request_interval_seconds=0.0,
    ) as client:
        svc = SyncService(engine, client, settings)
        first = svc.sync_games(mode="full")
        assert first.games_inserted == 1
        assert first.moves_inserted == 7

        # Change ETag ONLY so server returns HTTP 200 with IDENTICAL JSON payload!
        server.archives["2025/04"] = ('W/"etag-v2-same-body"', [dict(g1)])
        second = svc.sync_games(mode="full")
        assert second.archives_fetched == 1
        assert second.archives_304 == 0
        assert second.games_seen == 1
        assert second.games_inserted == 0
        assert second.games_updated == 0
        assert second.games_unchanged == 1
        assert second.moves_inserted == 0

    with Session(engine) as session:
        assert session.scalar(select(func.count(Game.id))) == 1
        assert session.scalar(select(func.count(Move.id))) == 7
        game = session.scalar(select(Game))
        assert game is not None
        assert game.termination_normalized == "timeout"
        assert game.metadata_updated_at_utc is None
    engine.dispose()
