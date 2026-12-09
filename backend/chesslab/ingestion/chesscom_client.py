"""Sequential Chess.com Published-Data API client (official endpoints only).

Features:
  - Strictly enforces official https://api.chess.com/pub/* URLs (including redirects)
  - Sequential request pacing (no concurrent calls against api.chess.com)
  - Descriptive User-Agent, Accept-Encoding: gzip, and ETag / If-None-Match -> HTTP 304
  - Exponential backoff with jitter and Retry-After support (seconds or HTTP-date)
  - Clean typed exceptions for permanent errors, exhausted transient errors, and invalid JSON
"""

from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

ALLOWED_HOST = "api.chess.com"
ALLOWED_PATH_PREFIX = "/pub/"
MAX_REDIRECTS = 3
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
PERMANENT_STATUS_CODES = frozenset({400, 403, 404, 410})
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


class ChessComApiError(Exception):
    """Base error for Chess.com API interactions."""


class UnsafeEndpointError(ChessComApiError):
    """Raised when a URL or redirect leaves official https://api.chess.com/pub/*."""


class PermanentApiError(ChessComApiError):
    """Raised on non-retryable 4xx responses (400, 403, 404, 410)."""

    def __init__(self, message: str, *, status_code: int, url: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.url = url


class TransientApiError(ChessComApiError):
    """Raised when retries are exhausted for 429, 5xx, timeouts, or network errors."""

    def __init__(
        self,
        message: str,
        *,
        url: str,
        status_code: int | None = None,
        attempts: int = 0,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code
        self.attempts = attempts


class InvalidPayloadError(ChessComApiError):
    """Raised when an HTTP 200 response body is not valid JSON or has an unexpected root type."""

    def __init__(self, message: str, *, url: str) -> None:
        super().__init__(message)
        self.url = url


@dataclass(frozen=True, slots=True)
class ApiResponse:
    """Normalized response returned by ChessComClient."""

    url: str
    final_url: str
    status_code: int
    not_modified: bool
    data: dict[str, Any] | None
    raw_text: str | None
    etag: str | None
    last_modified_raw: str | None
    cache_control: str | None
    content_encoding: str | None
    attempts: int
    elapsed_ms: float


def validate_official_url(url: str) -> str:
    """Validate that `url` targets official https://api.chess.com/pub/* only."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise UnsafeEndpointError(f"Only HTTPS is permitted for Chess.com API: {url!r}")
    if parsed.netloc.lower() != ALLOWED_HOST:
        raise UnsafeEndpointError(
            f"Host {parsed.netloc!r} is not allowed; expected {ALLOWED_HOST!r}"
        )
    if not (parsed.path == "/pub" or parsed.path.startswith(ALLOWED_PATH_PREFIX)):
        raise UnsafeEndpointError(
            f"Path {parsed.path!r} is outside official /pub/ namespace: {url!r}"
        )
    return url


def parse_retry_after(
    header_value: str | None,
    *,
    now: datetime | None = None,
    max_seconds: float = 60.0,
) -> float | None:
    """Parse HTTP Retry-After header (delay-seconds or HTTP-date)."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, min(seconds, max_seconds))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ref = now or datetime.now(timezone.utc)
        delta = (dt - ref).total_seconds()
        return max(0.0, min(delta, max_seconds))
    except (TypeError, ValueError):
        return None


class ChessComClient:
    """Sequential HTTPX client for the official Chess.com Published-Data API."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.chess.com/pub",
        user_agent: str = "ChessLab/0.1 (self-hosted personal chess analysis)",
        timeout_seconds: float = 15.0,
        min_request_interval_seconds: float = 0.2,
        max_retries: int = 3,
        backoff_base_seconds: float = 1.0,
        backoff_max_seconds: float = 60.0,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.base_url = validate_official_url(base_url.rstrip("/"))
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.min_request_interval_seconds = min_request_interval_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.backoff_max_seconds = backoff_max_seconds
        self._sleep = sleep_fn
        self._jitter = jitter_fn
        self._last_request_monotonic: float | None = None

        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,  # manual safe redirect verification
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ChessComClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _pace_sequential(self) -> None:
        if self.min_request_interval_seconds <= 0:
            return
        if self._last_request_monotonic is not None:
            elapsed = time.monotonic() - self._last_request_monotonic
            remaining = self.min_request_interval_seconds - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_monotonic = time.monotonic()

    def _compute_backoff(
        self, attempt_index: int, retry_after_header: str | None = None
    ) -> float:
        retry_after = parse_retry_after(
            retry_after_header, max_seconds=self.backoff_max_seconds
        )
        if retry_after is not None:
            return retry_after
        exp_delay = min(
            self.backoff_max_seconds,
            self.backoff_base_seconds * (2**attempt_index),
        )
        jitter = self._jitter(0.0, min(0.5, exp_delay * 0.25)) if exp_delay > 0 else 0.0
        return min(self.backoff_max_seconds, exp_delay + jitter)

    def _send_with_safe_redirects(
        self, url: str, headers: dict[str, str]
    ) -> tuple[httpx.Response, str]:
        current_url = validate_official_url(url)
        for hop in range(MAX_REDIRECTS + 1):
            self._pace_sequential()
            response = self._client.get(current_url, headers=headers)
            if response.status_code in REDIRECT_STATUS_CODES:
                location = response.headers.get("location")
                if not location:
                    raise PermanentApiError(
                        f"Redirect status {response.status_code} missing Location header",
                        status_code=response.status_code,
                        url=current_url,
                    )
                if hop >= MAX_REDIRECTS:
                    raise PermanentApiError(
                        f"Exceeded maximum safe redirects ({MAX_REDIRECTS})",
                        status_code=response.status_code,
                        url=current_url,
                    )
                next_url = urljoin(current_url, location)
                validate_official_url(next_url)
                logger.info(
                    "Following safe Chess.com API redirect",
                    extra={
                        "from_url": current_url,
                        "to_url": next_url,
                        "status_code": response.status_code,
                    },
                )
                current_url = next_url
                continue
            return response, current_url
        raise PermanentApiError(
            f"Exceeded maximum safe redirects ({MAX_REDIRECTS})",
            status_code=302,
            url=current_url,
        )

    def get_json(self, url: str, *, etag: str | None = None) -> ApiResponse:
        """Fetch an official JSON endpoint sequentially with ETag/304 and retry handling."""
        target_url = validate_official_url(url)
        req_headers: dict[str, str] = {}
        if etag:
            req_headers["If-None-Match"] = etag

        started = time.monotonic()
        last_status: int | None = None
        last_error_msg: str = "Unknown error"

        for attempt in range(self.max_retries + 1):
            try:
                response, final_url = self._send_with_safe_redirects(
                    target_url, req_headers
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_status = None
                last_error_msg = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    logger.warning(
                        "Transient transport/timeout error; backing off",
                        extra={
                            "url": target_url,
                            "attempt": attempt + 1,
                            "delay_s": round(delay, 3),
                            "error": last_error_msg,
                        },
                    )
                    self._sleep(delay)
                    continue
                raise TransientApiError(
                    f"Exhausted retries for {target_url}: {last_error_msg}",
                    url=target_url,
                    status_code=None,
                    attempts=attempt + 1,
                ) from exc

            status = response.status_code
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)

            if status == 304:
                return ApiResponse(
                    url=target_url,
                    final_url=final_url,
                    status_code=304,
                    not_modified=True,
                    data=None,
                    raw_text=None,
                    etag=response.headers.get("etag") or etag,
                    last_modified_raw=response.headers.get("last-modified"),
                    cache_control=response.headers.get("cache-control"),
                    content_encoding=response.headers.get("content-encoding"),
                    attempts=attempt + 1,
                    elapsed_ms=elapsed_ms,
                )

            if status == 200:
                raw_text = response.text
                try:
                    parsed = json.loads(raw_text)
                except json.JSONDecodeError as exc:
                    raise InvalidPayloadError(
                        f"Invalid JSON payload from {final_url}: {exc}",
                        url=final_url,
                    ) from exc
                if not isinstance(parsed, dict):
                    raise InvalidPayloadError(
                        f"Expected JSON object from {final_url}, got {type(parsed).__name__}",
                        url=final_url,
                    )
                return ApiResponse(
                    url=target_url,
                    final_url=final_url,
                    status_code=200,
                    not_modified=False,
                    data=parsed,
                    raw_text=raw_text,
                    etag=response.headers.get("etag"),
                    last_modified_raw=response.headers.get("last-modified"),
                    cache_control=response.headers.get("cache-control"),
                    content_encoding=response.headers.get("content-encoding"),
                    attempts=attempt + 1,
                    elapsed_ms=elapsed_ms,
                )

            if status in PERMANENT_STATUS_CODES:
                raise PermanentApiError(
                    f"Permanent Chess.com API error HTTP {status} for {final_url}",
                    status_code=status,
                    url=final_url,
                )

            if status in RETRYABLE_STATUS_CODES:
                last_status = status
                last_error_msg = f"HTTP {status}"
                if attempt < self.max_retries:
                    delay = self._compute_backoff(
                        attempt, response.headers.get("retry-after")
                    )
                    logger.warning(
                        "Retryable Chess.com API status; backing off",
                        extra={
                            "url": final_url,
                            "status_code": status,
                            "attempt": attempt + 1,
                            "delay_s": round(delay, 3),
                            "retry_after": response.headers.get("retry-after"),
                        },
                    )
                    self._sleep(delay)
                    continue
                raise TransientApiError(
                    f"Exhausted retries after HTTP {status} for {final_url}",
                    url=final_url,
                    status_code=status,
                    attempts=attempt + 1,
                )

            raise PermanentApiError(
                f"Unexpected HTTP status {status} for {final_url}",
                status_code=status,
                url=final_url,
            )

        raise TransientApiError(
            f"Exhausted retries for {target_url}: {last_error_msg}",
            url=target_url,
            status_code=last_status,
            attempts=self.max_retries + 1,
        )

    def get_player_profile(
        self, username: str, *, etag: str | None = None
    ) -> ApiResponse:
        uname = username.strip().lower()
        return self.get_json(f"{self.base_url}/player/{uname}", etag=etag)

    def get_player_stats(
        self, username: str, *, etag: str | None = None
    ) -> ApiResponse:
        uname = username.strip().lower()
        return self.get_json(f"{self.base_url}/player/{uname}/stats", etag=etag)

    def get_game_archives(
        self, username: str, *, etag: str | None = None
    ) -> ApiResponse:
        uname = username.strip().lower()
        return self.get_json(f"{self.base_url}/player/{uname}/games/archives", etag=etag)

    def get_monthly_games(
        self, archive_url: str, *, etag: str | None = None
    ) -> ApiResponse:
        return self.get_json(archive_url, etag=etag)
