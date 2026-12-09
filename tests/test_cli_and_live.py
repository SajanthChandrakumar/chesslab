"""CLI smoke tests (offline) and explicit opt-in live Chess.com API test."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chesslab.cli.main import main as cli_main
from chesslab.config import load_settings
from chesslab.ingestion.chesscom_client import ChessComClient


def test_cli_db_init_status_and_quality_report_offline(tmp_path: Path, capsys):
    db_url = f"sqlite:///{tmp_path / 'cli_test.db'}"

    rc = cli_main(["--db-url", db_url, "--env-file", str(tmp_path / "none"), "db-init"])
    assert rc == 0
    out_init = json.loads(capsys.readouterr().out)
    assert out_init["status"] == "ok"
    assert out_init["sqlite_pragmas"]["journal_mode"].lower() == "wal"

    rc = cli_main(["--db-url", db_url, "--env-file", str(tmp_path / "none"), "status"])
    assert rc == 0
    out_status = json.loads(capsys.readouterr().out)
    assert out_status["counts"]["games"] == 0

    rc = cli_main(
        ["--db-url", db_url, "--env-file", str(tmp_path / "none"), "quality-report"]
    )
    assert rc == 0
    out_qr = json.loads(capsys.readouterr().out)
    assert out_qr["total_games"] == 0


@pytest.mark.live_api
def test_live_chesscom_profile_and_etag_304():
    """Explicit opt-in live API test (run with `pytest -m live_api`)."""
    settings = load_settings(env_file=None)
    with ChessComClient(
        base_url=settings.chesscom_api_base_url,
        user_agent=settings.chesscom_user_agent,
        min_request_interval_seconds=0.2,
    ) as client:
        first = client.get_player_profile(settings.chesscom_username)
        assert first.status_code == 200
        assert first.data is not None
        assert first.data["username"].lower() == settings.chesscom_username.lower()
        assert first.etag is not None

        second = client.get_player_profile(settings.chesscom_username, etag=first.etag)
        assert second.status_code == 304
        assert second.not_modified is True
