"""Local CLI for ChessLab Phase 1 (Data Acquisition).

Commands:
  db-init          Initialize / migrate SQLite (WAL) database via Alembic
  fetch-profile    Fetch player profile and rating statistics snapshot
  import-full      Run full historical import across all monthly archives
  sync             Run incremental sync with conservative historical revalidation
  status           Show local database counts, archive sync state, and recent runs
  quality-report   Generate detailed data-quality and raw-vs-normalized deviation report
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from chesslab.config import Settings, load_settings
from chesslab.db.migrate import upgrade_database
from chesslab.db.session import create_db_engine, get_sqlite_pragmas
from chesslab.ingestion.chesscom_client import ChessComClient
from chesslab.ingestion.quality_report import build_import_status, build_quality_report
from chesslab.ingestion.sync_service import SyncService
from chesslab.logging_config import configure_logging


def _build_client(settings: Settings) -> ChessComClient:
    return ChessComClient(
        base_url=settings.chesscom_api_base_url,
        user_agent=settings.chesscom_user_agent,
        timeout_seconds=settings.chesscom_request_timeout_seconds,
        min_request_interval_seconds=settings.chesscom_min_request_interval_seconds,
        max_retries=settings.chesscom_max_retries,
        backoff_base_seconds=settings.chesscom_backoff_base_seconds,
        backoff_max_seconds=settings.chesscom_backoff_max_seconds,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chesslab",
        description="ChessLab Phase 1 CLI — Chess.com Data Acquisition & Quality Reporting",
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help="Override DATABASE_URL (e.g. sqlite:///./data/chesslab.db)",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Optional path to .env file (default: .env)",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        help="Override log level (DEBUG, INFO, WARNING, ERROR)",
    )
    parser.add_argument(
        "--log-format",
        choices=("json", "text"),
        default=None,
        help="Override log format",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("db-init", help="Initialize or migrate the SQLite WAL database")

    p_profile = sub.add_parser(
        "fetch-profile", help="Fetch Chess.com player profile and stats snapshot"
    )
    p_profile.add_argument("--username", default=None, help="Chess.com username")
    p_profile.add_argument(
        "--force", action="store_true", help="Ignore cached ETag and force refresh"
    )

    p_full = sub.add_parser(
        "import-full", help="Run full historical import across all monthly archives"
    )
    p_full.add_argument("--username", default=None, help="Chess.com username")
    p_full.add_argument(
        "--force-revalidate",
        action="store_true",
        help="Revalidate all archives via ETag/If-None-Match",
    )
    p_full.add_argument(
        "--months",
        default=None,
        help="Optional comma-separated YYYY/MM filter (e.g. 2025/04,2026/12)",
    )

    p_sync = sub.add_parser(
        "sync", help="Run incremental sync with conservative historical revalidation"
    )
    p_sync.add_argument("--username", default=None, help="Chess.com username")
    p_sync.add_argument(
        "--force-revalidate",
        action="store_true",
        help="Force conditional ETag revalidation of all historical archives",
    )
    p_sync.add_argument(
        "--months",
        default=None,
        help="Optional comma-separated YYYY/MM filter",
    )

    p_status = sub.add_parser("status", help="Show local import status and sync summary")
    p_status.add_argument("--username", default=None, help="Optional username filter")

    sub.add_parser(
        "quality-report", help="Generate data quality and raw-vs-normalized deviation report"
    )

    return parser


def _parse_months_arg(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    parts = {item.strip() for item in raw.split(",") if item.strip()}
    return parts or None


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    overrides: dict[str, str] = {}
    if args.db_url:
        overrides["DATABASE_URL"] = args.db_url
    if args.log_level:
        overrides["CHESSLAB_LOG_LEVEL"] = args.log_level
    if args.log_format:
        overrides["CHESSLAB_LOG_FORMAT"] = args.log_format

    settings = load_settings(env_file=args.env_file, overrides=overrides)
    configure_logging(level=settings.log_level, log_format=settings.log_format)

    if args.command == "db-init":
        upgrade_database(settings.database_url)
        engine = create_db_engine(
            settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
        )
        try:
            pragmas = get_sqlite_pragmas(engine)
        finally:
            engine.dispose()
        payload = {
            "command": "db-init",
            "status": "ok",
            "database_url": settings.database_url,
            "sqlite_pragmas": pragmas,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    # Ensure schema exists before reading/writing
    upgrade_database(settings.database_url)
    engine = create_db_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )

    try:
        if args.command == "status":
            result = build_import_status(engine, username=args.username)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        if args.command == "quality-report":
            result = build_quality_report(engine)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        with _build_client(settings) as client:
            service = SyncService(engine, client, settings)

            if args.command == "fetch-profile":
                result = service.fetch_profile_and_stats(
                    args.username, force_revalidate=args.force
                )
                print(json.dumps(result, indent=2, ensure_ascii=False))
                return 0

            if args.command == "import-full":
                summary = service.sync_games(
                    args.username,
                    mode="full",
                    force_revalidate=args.force_revalidate,
                    months_filter=_parse_months_arg(args.months),
                )
                print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
                return 0 if summary.status == "completed" else 1

            if args.command == "sync":
                summary = service.sync_games(
                    args.username,
                    mode="incremental",
                    force_revalidate=args.force_revalidate,
                    months_filter=_parse_months_arg(args.months),
                )
                print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
                return 0 if summary.status == "completed" else 1

        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
