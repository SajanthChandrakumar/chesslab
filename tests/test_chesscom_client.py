"""Offline unit tests for the sequential Chess.com API client."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from chesslab.ingestion.chesscom_client import (
    ChessComClient,
    InvalidPayloadError,
    PermanentApiError,
    TransientApiError,
    UnsafeEndpointError,
    parse_retry_after,
)


def _client_with_handler(handler, **kwargs):
    sleeps: list[float] = []
    client = ChessComClient(
        transport=httpx.MockTransport(handler),
        min_request_interval_seconds=0.0,
        backoff_base_seconds=0.5,
        backoff_max_seconds=10.0,
        sleep_fn=sleeps.append,
        jitter_fn=lambda _a, _b: 0.0,
        **kwargs,
    )
    return client, sleeps


def test_successful_api_response_and_headers():
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update({k.lower(): v for k, v in request.headers.items()})
        return httpx.Response(
            200,
            json={"username": "TestPlayerA", "unknown_extra": 42},
            headers={
                "ETag": 'W/"abc123"',
                "Last-Modified": "Wednesday, 09-Dec-2026 11:00:00 GMT+0000",
                "Cache-Control": "public, max-age=5",
            },
        )

    client, _ = _client_with_handler(handler, user_agent="ChessLab-Test/1.0")
    with client:
        resp = client.get_player_profile("TestPlayerA")

    assert resp.status_code == 200
    assert resp.not_modified is False
    assert resp.etag == 'W/"abc123"'
    assert resp.data is not None and resp.data["unknown_extra"] == 42
    assert seen_headers["user-agent"] == "ChessLab-Test/1.0"
    assert "gzip" in seen_headers["accept-encoding"]


def test_http_304_conditional_request():
    sent_inm: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_inm.append(request.headers.get("if-none-match"))
        return httpx.Response(304, headers={"ETag": 'W/"etag-1"'})

    client, _ = _client_with_handler(handler)
    with client:
        resp = client.get_game_archives("testplayera", etag='W/"etag-1"')

    assert sent_inm == ['W/"etag-1"']
    assert resp.status_code == 304
    assert resp.not_modified is True
    assert resp.data is None
    assert resp.etag == 'W/"etag-1"'


def test_http_429_respects_retry_after_seconds_and_http_date():
    calls = {"n": 0}
    future_dt = datetime.now(timezone.utc) + timedelta(seconds=3)
    http_date = future_dt.strftime("%a, %d %b %Y %H:%M:%S GMT")

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        if calls["n"] == 2:
            return httpx.Response(429, headers={"Retry-After": http_date})
        return httpx.Response(200, json={"games": []})

    client, sleeps = _client_with_handler(handler, max_retries=3)
    with client:
        resp = client.get_monthly_games(
            "https://api.chess.com/pub/player/test/games/2026/06"
        )

    assert resp.status_code == 200
    assert resp.attempts == 3
    assert len(sleeps) == 2
    assert sleeps[0] == 2.0
    assert 0.0 <= sleeps[1] <= 4.0


def test_http_5xx_retries_and_exhaustion():
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, text="Service Unavailable")

    client, sleeps = _client_with_handler(handler, max_retries=2)
    with client:
        with pytest.raises(TransientApiError) as exc_info:
            client.get_player_stats("testplayera")

    assert exc_info.value.status_code == 503
    assert exc_info.value.attempts == 3
    assert sleeps == [0.5, 1.0]


def test_timeout_retries_then_raises_transient():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("timed out", request=request)

    client, sleeps = _client_with_handler(handler, max_retries=2)
    with client:
        with pytest.raises(TransientApiError) as exc_info:
            client.get_player_profile("testplayera")

    assert exc_info.value.status_code is None
    assert calls["n"] == 3
    assert len(sleeps) == 2


def test_invalid_json_and_non_dict_payload():
    def bad_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{not-valid-json")

    client, _ = _client_with_handler(bad_json)
    with client:
        with pytest.raises(InvalidPayloadError):
            client.get_player_profile("testplayera")

    def list_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps([1, 2, 3]))

    client2, _ = _client_with_handler(list_json)
    with client2:
        with pytest.raises(InvalidPayloadError):
            client2.get_player_profile("testplayera")


def test_permanent_404_not_retried():
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(404, json={"code": 0, "message": "not found"})

    client, sleeps = _client_with_handler(handler, max_retries=3)
    with client:
        with pytest.raises(PermanentApiError) as exc_info:
            client.get_player_profile("missinguser")

    assert exc_info.value.status_code == 404
    assert calls["n"] == 1
    assert sleeps == []


def test_safe_redirects_allowed_and_unsafe_endpoints_rejected():
    def safe_redirect(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oldname"):
            return httpx.Response(
                301,
                headers={"Location": "https://api.chess.com/pub/player/newname"},
            )
        return httpx.Response(200, json={"username": "newname"})

    client, _ = _client_with_handler(safe_redirect)
    with client:
        resp = client.get_player_profile("oldname")
        assert resp.final_url == "https://api.chess.com/pub/player/newname"
        assert resp.data == {"username": "newname"}

    def unsafe_redirect(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    client_bad, _ = _client_with_handler(unsafe_redirect)
    with client_bad:
        with pytest.raises(UnsafeEndpointError):
            client_bad.get_player_profile("victim")

        # Private/undocumented endpoints must be rejected upfront
        with pytest.raises(UnsafeEndpointError):
            client_bad.get_json("https://www.chess.com/callback/live/game/12345")

        with pytest.raises(UnsafeEndpointError):
            client_bad.get_json("http://api.chess.com/pub/player/test")


def test_parse_retry_after_bounds():
    assert parse_retry_after("999", max_seconds=30.0) == 30.0
    assert parse_retry_after("invalid-value") is None
    assert parse_retry_after(None) is None
