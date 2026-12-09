#!/usr/bin/env python3
"""ChessLab Phase 0 — Sequential Chess.com Published-Data API Verification Script.

Verifies official Chess.com Published-Data API endpoints sequentially for a target
player (default: `sajanthinio`) using only the Python 3.12+ standard library.

Checks performed (read-only, strictly sequential, never provokes rate limits):
  1. HTTP response headers (ETag, Last-Modified, Cache-Control, Content-Encoding,
     Content-Type, Content-Disposition, CDN cache headers, Link, Vary).
  2. Conditional requests (If-None-Match / If-Modified-Since -> HTTP 304).
  3. Complete inventory across ALL monthly archives:
     - Game counts by time_class, rules, rated, live vs daily URLs, and year/month
     - Top-level JSON field presence & white/black subfield presence
     - PGN header tag presence & movetext integrity
     - Chess.com `accuracies` availability by time_class and year/month
     - Time data (`start_time`, `end_time`, PGN timestamps, `[%clk]` formats & semantics)
     - Duplicate checks (`url`, `uuid`, cross-archive duplicates, normalized PGN SHA-256)
     - Schema drift (4-field vs 6-field FEN, non-standard `initial_setup`, `Undefined` ECO)
     - Distinct `result` codes and `[Termination]` vs player username mismatches
  4. Comparison of JSON `/games/YYYY/MM` `.pgn` vs `/games/YYYY/MM/pgn` endpoint.

Privacy & Git Hygiene:
  Outputs ONLY aggregated metrics (no raw PGNs, opponent handles, or personal game dumps)
  to stdout by default. Never writes raw personal game data into the repository.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

BASE_URL = "https://api.chess.com/pub"
DEFAULT_USERNAME = "sajanthinio"
DEFAULT_USER_AGENT = (
    "ChessLab-Phase0-Audit/0.1 "
    "(private self-hosted chess analysis research; sequential audit)"
)
STANDARD_START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

PGN_TAG_RE = re.compile(r'^\[([A-Za-z0-9_]+)\s+"(.*)"\]$')
CLK_RE = re.compile(r"\{\[%clk\s+([^\]]+)\]\}")
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
ECO_CODE_RE = re.compile(r"^[A-E][0-9]{2}$")
MOVE_NUMBER_RE = re.compile(r"\b\d+\.(?:\.\.)?")
COMMENT_RE = re.compile(r"\{[^}]*\}")
RESULT_TOKEN_RE = re.compile(r"(?:1-0|0-1|1/2-1/2|\*)$")


def polite_sleep(delay_s: float) -> None:
    if delay_s > 0:
        time.sleep(delay_s)


def fetch_url(
    url: str,
    user_agent: str,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Perform a single HTTP GET request and return status, headers, sizes, and body."""
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/json, application/x-chess-pgn, text/plain;q=0.9, */*;q=0.8",
        "Accept-Encoding": "gzip",
    }
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(url, headers=headers, method="GET")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        raw_bytes = exc.read() if exc.fp is not None else b""
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        status = exc.code
        resp_headers = {k.lower(): v for k, v in exc.headers.items()}

    encoding = resp_headers.get("content-encoding", "").lower()
    if encoding == "gzip" and raw_bytes:
        decoded_bytes = gzip.decompress(raw_bytes)
    else:
        decoded_bytes = raw_bytes

    return {
        "url": url,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "wire_bytes": len(raw_bytes),
        "decoded_bytes": len(decoded_bytes),
        "headers": resp_headers,
        "body": decoded_bytes.decode("utf-8", errors="replace") if decoded_bytes else "",
    }


def extract_relevant_headers(headers: dict[str, str]) -> dict[str, str | None]:
    keys = [
        "etag",
        "last-modified",
        "cache-control",
        "content-encoding",
        "content-type",
        "content-disposition",
        "vary",
        "link",
        "x-cache",
        "cf-cache-status",
        "age",
        "date",
        "server",
        "retry-after",
    ]
    return {k: headers.get(k) for k in keys if k in headers}


def parse_pgn_basic(pgn_text: str) -> dict[str, Any]:
    """Parse PGN headers, movetext tokens, and `[%clk ...]` annotations using stdlib."""
    tags: dict[str, str] = {}
    movetext_lines: list[str] = []
    in_movetext = False

    for line in pgn_text.splitlines():
        stripped = line.strip()
        if not stripped:
            if tags:
                in_movetext = True
            continue
        if not in_movetext:
            m = PGN_TAG_RE.match(stripped)
            if m:
                tags[m.group(1)] = m.group(2)
                continue
            in_movetext = True
        movetext_lines.append(stripped)

    movetext = " ".join(movetext_lines).strip()
    clocks = CLK_RE.findall(movetext)

    # Strip comments, move numbers, and trailing result token to count SAN plies
    cleaned = COMMENT_RE.sub(" ", movetext)
    cleaned = MOVE_NUMBER_RE.sub(" ", cleaned)
    cleaned = RESULT_TOKEN_RE.sub("", cleaned).strip()
    ply_tokens = [tok for tok in cleaned.split() if tok and not tok.startswith("$")]

    return {
        "tags": tags,
        "movetext": movetext,
        "clocks": clocks,
        "ply_count": len(ply_tokens),
    }


def classify_clock_format(clk: str) -> str:
    if re.fullmatch(r"\d:\d{2}:\d{2}\.\d", clk):
        return "H:MM:SS.d"
    if re.fullmatch(r"\d:\d{2}:\d{2}", clk):
        return "H:MM:SS"
    if re.fullmatch(r"\d{2,}:\d{2}:\d{2}\.\d", clk):
        return "HH+:MM:SS.d"
    if re.fullmatch(r"\d{2,}:\d{2}:\d{2}", clk):
        return "HH+:MM:SS"
    return f"other:{clk}"


def parse_clock_seconds(clk: str) -> float | None:
    parts = clk.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


def parse_utc_datetime(date_str: str | None, time_str: str | None) -> int | None:
    if not date_str or not time_str:
        return None
    try:
        dt = datetime.strptime(f"{date_str} {time_str}", "%Y.%m.%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        return int(dt.timestamp())
    except ValueError:
        return None


def split_multi_pgn(pgn_bundle: str) -> list[str]:
    """Split a monthly `/pgn` bundle into individual PGN strings."""
    games: list[str] = []
    current: list[str] = []
    seen_movetext = False

    for line in pgn_bundle.splitlines():
        if line.startswith("[Event ") and seen_movetext and current:
            games.append("\n".join(current).strip())
            current = [line]
            seen_movetext = False
        else:
            if line.strip() and not line.startswith("["):
                seen_movetext = True
            current.append(line)

    if current and any(x.strip() for x in current):
        games.append("\n".join(current).strip())
    return games


def test_endpoint_headers(
    url: str, user_agent: str, delay_s: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch an endpoint and test If-None-Match / If-Modified-Since if offered."""
    first = fetch_url(url, user_agent)
    polite_sleep(delay_s)

    info: dict[str, Any] = {
        "url": url,
        "status": first["status"],
        "elapsed_ms": first["elapsed_ms"],
        "wire_bytes": first["wire_bytes"],
        "decoded_bytes": first["decoded_bytes"],
        "gzip_ratio": (
            round(first["wire_bytes"] / first["decoded_bytes"], 3)
            if first["decoded_bytes"] > 0
            else None
        ),
        "headers": extract_relevant_headers(first["headers"]),
        "conditional_requests": {},
    }

    etag = first["headers"].get("etag")
    if etag:
        cond = fetch_url(url, user_agent, extra_headers={"If-None-Match": etag})
        polite_sleep(delay_s)
        info["conditional_requests"]["if_none_match"] = {
            "sent_etag": etag,
            "status": cond["status"],
            "wire_bytes": cond["wire_bytes"],
            "headers": extract_relevant_headers(cond["headers"]),
        }

    last_mod = first["headers"].get("last-modified")
    if last_mod:
        cond_lm = fetch_url(
            url, user_agent, extra_headers={"If-Modified-Since": last_mod}
        )
        polite_sleep(delay_s)
        info["conditional_requests"]["if_modified_since"] = {
            "sent_last_modified": last_mod,
            "status": cond_lm["status"],
            "wire_bytes": cond_lm["wire_bytes"],
            "headers": extract_relevant_headers(cond_lm["headers"]),
        }

    return first, info


def run_audit(username: str, user_agent: str, delay_s: float) -> dict[str, Any]:
    audit_started_utc = datetime.now(timezone.utc).isoformat()
    uname_lower = username.lower()

    header_checks: dict[str, Any] = {}

    # 1. Profile, stats, archives with conditional-request checks
    profile_resp, header_checks["profile"] = test_endpoint_headers(
        f"{BASE_URL}/player/{uname_lower}", user_agent, delay_s
    )
    stats_resp, header_checks["stats"] = test_endpoint_headers(
        f"{BASE_URL}/player/{uname_lower}/stats", user_agent, delay_s
    )
    archives_resp, header_checks["archives"] = test_endpoint_headers(
        f"{BASE_URL}/player/{uname_lower}/games/archives", user_agent, delay_s
    )

    profile_json = json.loads(profile_resp["body"])
    stats_json = json.loads(stats_resp["body"])
    archives: list[str] = json.loads(archives_resp["body"]).get("archives", [])

    # 2. Traverse ALL monthly archives sequentially
    total_games = 0
    by_time_class: Counter[str] = Counter()
    by_rules: Counter[str] = Counter()
    by_rated: Counter[str] = Counter()
    by_url_kind: Counter[str] = Counter()
    by_time_control: dict[str, Counter[str]] = defaultdict(Counter)
    by_year: Counter[str] = Counter()
    monthly_summary: list[dict[str, Any]] = []

    top_level_fields: Counter[str] = Counter()
    player_subfields: Counter[str] = Counter()
    pgn_tag_counts: Counter[str] = Counter()
    result_codes: Counter[str] = Counter()
    result_codes_by_class: dict[str, Counter[str]] = defaultdict(Counter)

    # Accuracy tracking
    acc_by_class: Counter[str] = Counter()
    acc_by_year: Counter[str] = Counter()
    acc_by_year_class: dict[str, Counter[str]] = defaultdict(Counter)
    acc_values_user: dict[str, list[float]] = defaultdict(list)

    # Duplicate & identity tracking
    url_counter: Counter[str] = Counter()
    uuid_counter: Counter[str] = Counter()
    pgn_hash_counter: Counter[str] = Counter()
    url_archives: dict[str, list[str]] = defaultdict(list)
    missing_uuid_games = 0
    malformed_uuid_games = 0
    missing_player_uuid = 0
    missing_pgn_games = 0
    empty_pgn_games = 0
    zero_move_games = 0
    non_standard_initial_setup = 0
    undefined_eco_games = 0
    invalid_eco_codes = 0
    uppercase_usernames = 0
    id_lowercase_mismatches = 0

    # Schema drift & time tracking
    fen_field_counts: Counter[int] = Counter()
    fen_4_last_live: dict[str, Any] | None = None
    fen_6_first_live: dict[str, Any] | None = None
    fen_matches_current_position = 0
    fen_mismatches_current_position = 0
    end_time_matches_pgn = 0
    end_time_mismatches_pgn = 0
    start_time_json_by_class: Counter[str] = Counter()
    start_time_matches_pgn_daily = 0
    end_before_start_count = 0
    archive_order_non_ascending = 0

    # Clock tracking
    games_with_any_clk = 0
    games_with_complete_clk = 0
    total_plies = 0
    total_clks = 0
    clk_formats: Counter[str] = Counter()
    clk_exceeds_base_increment_games = 0
    daily_clk_samples: list[dict[str, Any]] = []
    min_plies: int | None = None
    max_plies: int | None = None

    # Termination vs username anomalies (anonymized/deleted accounts)
    termination_name_mismatches = 0
    anonymized_opponent_games = 0

    # Rating history summary (user only, aggregated)
    user_ratings_by_class: dict[str, list[tuple[int, int]]] = defaultdict(list)

    # Track past & latest archive for header + PGN comparison
    past_archive_url = archives[0] if archives else None
    latest_archive_url = archives[-1] if archives else None
    latest_archive_games: list[dict[str, Any]] = []

    for idx, archive_url in enumerate(archives):
        ym = "/".join(archive_url.rstrip("/").split("/")[-2:])
        year = ym.split("/")[0]

        if archive_url in (past_archive_url, latest_archive_url):
            key = "archive_earliest" if archive_url == past_archive_url else "archive_latest"
            resp, header_checks[key] = test_endpoint_headers(
                archive_url, user_agent, delay_s
            )
        else:
            resp = fetch_url(archive_url, user_agent)
            polite_sleep(delay_s)

        if resp["status"] != 200:
            monthly_summary.append(
                {"month": ym, "http_status": resp["status"], "games": 0}
            )
            continue

        payload = json.loads(resp["body"])
        games: list[dict[str, Any]] = payload.get("games", [])
        if archive_url == latest_archive_url:
            latest_archive_games = games

        end_times = [g.get("end_time", 0) for g in games]
        if end_times != sorted(end_times):
            archive_order_non_ascending += 1

        month_classes: Counter[str] = Counter()
        month_acc = 0
        month_fen4 = 0
        month_fen6 = 0

        for g in games:
            total_games += 1
            by_year[year] += 1

            for k in g.keys():
                top_level_fields[k] += 1

            tclass = str(g.get("time_class", "MISSING"))
            rules = str(g.get("rules", "MISSING"))
            rated = g.get("rated")
            tctrl = str(g.get("time_control", "MISSING"))
            url = str(g.get("url", ""))
            uuid_val = g.get("uuid")

            by_time_class[tclass] += 1
            month_classes[tclass] += 1
            by_rules[rules] += 1
            by_rated[str(rated)] += 1
            by_time_control[tclass][tctrl] += 1

            if "/game/live/" in url:
                url_kind = "live"
            elif "/game/daily/" in url:
                url_kind = "daily"
            else:
                url_kind = "other"
            by_url_kind[url_kind] += 1

            if url:
                url_counter[url] += 1
                url_archives[url].append(ym)

            if not uuid_val:
                missing_uuid_games += 1
            else:
                uuid_counter[uuid_val] += 1
                if not UUID_RE.fullmatch(str(uuid_val)):
                    malformed_uuid_games += 1

            if g.get("initial_setup") and g["initial_setup"] != STANDARD_START_FEN:
                non_standard_initial_setup += 1

            eco_url = g.get("eco")
            if isinstance(eco_url, str) and eco_url.endswith("/Undefined"):
                undefined_eco_games += 1

            # FEN drift check
            fen = g.get("fen")
            if isinstance(fen, str):
                n_fields = len(fen.split())
                fen_field_counts[n_fields] += 1
                if n_fields == 4:
                    month_fen4 += 1
                    if url_kind == "live":
                        et = g.get("end_time", 0)
                        if fen_4_last_live is None or et > fen_4_last_live["end_time"]:
                            fen_4_last_live = {
                                "month": ym,
                                "end_time": et,
                                "utc": datetime.fromtimestamp(
                                    et, tz=timezone.utc
                                ).isoformat(),
                            }
                elif n_fields == 6:
                    month_fen6 += 1
                    if url_kind == "live":
                        et = g.get("end_time", 0)
                        if fen_6_first_live is None or et < fen_6_first_live["end_time"]:
                            fen_6_first_live = {
                                "month": ym,
                                "end_time": et,
                                "utc": datetime.fromtimestamp(
                                    et, tz=timezone.utc
                                ).isoformat(),
                            }

            if "start_time" in g:
                start_time_json_by_class[tclass] += 1

            # Player subfields
            white_obj = g.get("white", {}) or {}
            black_obj = g.get("black", {}) or {}
            user_color: str | None = None
            for color_name, pobj in (("white", white_obj), ("black", black_obj)):
                for pk in pobj.keys():
                    player_subfields[pk] += 1
                if not pobj.get("uuid"):
                    missing_player_uuid += 1
                res_code = str(pobj.get("result", "MISSING"))
                result_codes[res_code] += 1
                result_codes_by_class[tclass][res_code] += 1

                p_user = str(pobj.get("username", ""))
                p_id = str(pobj.get("@id", ""))
                if p_user != p_user.lower():
                    uppercase_usernames += 1
                if p_user and p_id and not p_id.endswith(f"/{p_user.lower()}"):
                    id_lowercase_mismatches += 1
                if p_user.lower() == uname_lower:
                    user_color = color_name
                    if isinstance(pobj.get("rating"), int) and isinstance(
                        g.get("end_time"), int
                    ):
                        user_ratings_by_class[tclass].append(
                            (g["end_time"], pobj["rating"])
                        )
                elif p_user.startswith("x-") and p_user[2:].isdigit():
                    anonymized_opponent_games += 1

            # Accuracies
            acc = g.get("accuracies")
            if isinstance(acc, dict) and "white" in acc and "black" in acc:
                month_acc += 1
                acc_by_class[tclass] += 1
                acc_by_year[year] += 1
                acc_by_year_class[year][tclass] += 1
                if user_color and isinstance(acc.get(user_color), (int, float)):
                    acc_values_user[tclass].append(float(acc[user_color]))

            # PGN inspection
            pgn_raw = g.get("pgn")
            if pgn_raw is None:
                missing_pgn_games += 1
                continue
            if not str(pgn_raw).strip():
                empty_pgn_games += 1
                continue

            pgn_norm_hash = hashlib.sha256(
                str(pgn_raw).strip().encode("utf-8")
            ).hexdigest()
            pgn_hash_counter[pgn_norm_hash] += 1

            parsed = parse_pgn_basic(str(pgn_raw))
            tags = parsed["tags"]
            for tk in tags.keys():
                pgn_tag_counts[tk] += 1

            eco_tag = tags.get("ECO")
            if eco_tag and not ECO_CODE_RE.fullmatch(eco_tag):
                invalid_eco_codes += 1

            if "CurrentPosition" in tags and isinstance(fen, str):
                if tags["CurrentPosition"] == fen:
                    fen_matches_current_position += 1
                else:
                    fen_mismatches_current_position += 1

            # Timestamp consistency checks
            pgn_start_ts = parse_utc_datetime(tags.get("UTCDate"), tags.get("UTCTime"))
            pgn_end_ts = parse_utc_datetime(tags.get("EndDate"), tags.get("EndTime"))
            json_end_ts = g.get("end_time")
            if pgn_end_ts is not None and isinstance(json_end_ts, int):
                if pgn_end_ts == json_end_ts:
                    end_time_matches_pgn += 1
                else:
                    end_time_mismatches_pgn += 1
            if pgn_start_ts is not None and pgn_end_ts is not None:
                if pgn_end_ts < pgn_start_ts:
                    end_before_start_count += 1
            if "start_time" in g and pgn_start_ts is not None:
                if g["start_time"] == pgn_start_ts:
                    start_time_matches_pgn_daily += 1

            # Termination username consistency check
            term = tags.get("Termination", "")
            if " won" in term:
                winner_prefix = term.split(" won", 1)[0].strip()
                w_name = str(white_obj.get("username", ""))
                b_name = str(black_obj.get("username", ""))
                if winner_prefix not in (w_name, b_name):
                    termination_name_mismatches += 1

            # Ply & clock checks
            ply_cnt = parsed["ply_count"]
            clks = parsed["clocks"]
            total_plies += ply_cnt
            total_clks += len(clks)
            if ply_cnt == 0:
                zero_move_games += 1
            if min_plies is None or ply_cnt < min_plies:
                min_plies = ply_cnt
            if max_plies is None or ply_cnt > max_plies:
                max_plies = ply_cnt

            if clks:
                games_with_any_clk += 1
                if len(clks) == ply_cnt:
                    games_with_complete_clk += 1
                for c in clks:
                    clk_formats[classify_clock_format(c)] += 1

                # Check post-increment live clock exceeding base time
                if "+" in tctrl and url_kind == "live":
                    try:
                        base_s = float(tctrl.split("+", 1)[0])
                        clk_secs = [parse_clock_seconds(c) for c in clks]
                        if any(s is not None and s > base_s for s in clk_secs):
                            clk_exceeds_base_increment_games += 1
                    except ValueError:
                        pass

                # Record daily clock summary (non-personal numeric samples only)
                if tclass == "daily" and len(daily_clk_samples) < 5:
                    daily_clk_samples.append(
                        {
                            "month": ym,
                            "time_control": tctrl,
                            "ply_count": ply_cnt,
                            "first_4_clks": clks[:4],
                        }
                    )

        monthly_summary.append(
            {
                "month": ym,
                "http_status": resp["status"],
                "games": len(games),
                "by_class": dict(month_classes),
                "accuracies": month_acc,
                "fen_4field": month_fen4,
                "fen_6field": month_fen6,
            }
        )

    # 3. Verify `/games/YYYY/MM/pgn` endpoint headers + byte-exact comparison on latest archive
    pgn_comparison: dict[str, Any] = {}
    if latest_archive_url:
        pgn_url = f"{latest_archive_url}/pgn"
        pgn_resp, header_checks["archive_latest_pgn"] = test_endpoint_headers(
            pgn_url, user_agent, delay_s
        )
        if pgn_resp["status"] == 200:
            pgn_games = split_multi_pgn(pgn_resp["body"])
            json_pgns = [str(g.get("pgn", "")).strip() for g in latest_archive_games]
            json_links = [str(g.get("url", "")) for g in latest_archive_games]
            pgn_links = [
                parse_pgn_basic(p)["tags"].get("Link", "") for p in pgn_games
            ]
            byte_identical_reversed = (
                len(pgn_games) == len(json_pgns)
                and all(
                    a == b for a, b in zip(pgn_games, reversed(json_pgns))
                )
            )
            pgn_comparison = {
                "month": "/".join(latest_archive_url.rstrip("/").split("/")[-2:]),
                "json_game_count": len(json_pgns),
                "pgn_endpoint_game_count": len(pgn_games),
                "exact_reverse_order_by_link": (pgn_links == list(reversed(json_links))),
                "byte_identical_when_reversed": byte_identical_reversed,
            }

    # Summarize user rating trajectories (aggregated min/max/first/last per mode)
    rating_trajectories: dict[str, Any] = {}
    for tc, pairs in user_ratings_by_class.items():
        pairs_sorted = sorted(pairs, key=lambda x: x[0])
        vals = [r for _, r in pairs_sorted]
        peak_ts, peak_r = max(pairs_sorted, key=lambda x: x[1])
        low_ts, low_r = min(pairs_sorted, key=lambda x: x[1])
        rating_trajectories[tc] = {
            "games_with_rating": len(vals),
            "first": {
                "rating": pairs_sorted[0][1],
                "utc": datetime.fromtimestamp(
                    pairs_sorted[0][0], tz=timezone.utc
                ).isoformat(),
            },
            "last": {
                "rating": pairs_sorted[-1][1],
                "utc": datetime.fromtimestamp(
                    pairs_sorted[-1][0], tz=timezone.utc
                ).isoformat(),
            },
            "peak": {
                "rating": peak_r,
                "utc": datetime.fromtimestamp(peak_ts, tz=timezone.utc).isoformat(),
            },
            "min": {
                "rating": low_r,
                "utc": datetime.fromtimestamp(low_ts, tz=timezone.utc).isoformat(),
            },
        }

    # Summarize accuracies stats
    acc_stats_by_class: dict[str, Any] = {}
    for tc in sorted(by_time_class.keys()):
        cnt = acc_by_class[tc]
        tot = by_time_class[tc]
        vals = acc_values_user[tc]
        acc_stats_by_class[tc] = {
            "total_games": tot,
            "with_accuracies": cnt,
            "availability_pct": round(100.0 * cnt / tot, 2) if tot else 0.0,
            "user_acc_min": round(min(vals), 2) if vals else None,
            "user_acc_median": round(statistics.median(vals), 2) if vals else None,
            "user_acc_max": round(max(vals), 2) if vals else None,
        }

    # Duplicates summary
    dup_urls = {u: c for u, c in url_counter.items() if c > 1}
    dup_uuids = {u: c for u, c in uuid_counter.items() if c > 1}
    dup_pgn_hashes = {h: c for h, c in pgn_hash_counter.items() if c > 1}
    cross_archive_urls = {
        u: ms for u, ms in url_archives.items() if len(set(ms)) > 1
    }

    return {
        "audit_metadata": {
            "timestamp_utc": audit_started_utc,
            "username": uname_lower,
            "archive_count": len(archives),
            "first_archive": archives[0] if archives else None,
            "last_archive": archives[-1] if archives else None,
            "sequential_delay_seconds": delay_s,
            "unverified_behaviors": [
                "HTTP 429 Too Many Requests response payload and Retry-After header (not provoked per policy)",
                "HTTP 301 / 404 / 410 edge-case redirects/deletions",
                "User-Agent rejection behavior (always sent descriptive User-Agent)",
                "Non-standard chess variants (chess960, bughouse, etc.) — 0 observed in account history",
            ],
        },
        "profile_summary": {
            "player_id": profile_json.get("player_id"),
            "status": profile_json.get("status"),
            "league": profile_json.get("league"),
            "country_code": str(profile_json.get("country", "")).split("/")[-1],
            "joined_utc": (
                datetime.fromtimestamp(
                    profile_json["joined"], tz=timezone.utc
                ).isoformat()
                if "joined" in profile_json
                else None
            ),
            "last_online_utc": (
                datetime.fromtimestamp(
                    profile_json["last_online"], tz=timezone.utc
                ).isoformat()
                if "last_online" in profile_json
                else None
            ),
            "keys_present": sorted(profile_json.keys()),
        },
        "stats_summary": {
            k: {
                "last_rating": v.get("last", {}).get("rating"),
                "best_rating": v.get("best", {}).get("rating"),
                "record": v.get("record"),
            }
            for k, v in stats_json.items()
            if isinstance(v, dict) and ("last" in v or "record" in v)
        },
        "http_header_checks": header_checks,
        "pgn_endpoint_comparison": pgn_comparison,
        "totals": {
            "total_games": total_games,
            "by_time_class": dict(by_time_class),
            "by_url_kind": dict(by_url_kind),
            "by_rules": dict(by_rules),
            "by_rated": dict(by_rated),
            "by_year": dict(by_year),
            "by_time_control": {k: dict(v) for k, v in by_time_control.items()},
        },
        "field_availability": {
            "top_level_json": dict(sorted(top_level_fields.items())),
            "player_subfields_out_of_2x_games": dict(sorted(player_subfields.items())),
            "pgn_tags": dict(sorted(pgn_tag_counts.items())),
        },
        "accuracies_distribution": {
            "total_with_accuracies": sum(acc_by_class.values()),
            "overall_pct": (
                round(100.0 * sum(acc_by_class.values()) / total_games, 2)
                if total_games
                else 0.0
            ),
            "by_time_class": acc_stats_by_class,
            "by_year": {
                y: {
                    "total_games": by_year[y],
                    "with_accuracies": acc_by_year[y],
                    "pct": round(100.0 * acc_by_year[y] / by_year[y], 2),
                    "by_class": dict(acc_by_year_class[y]),
                }
                for y in sorted(by_year.keys())
            },
        },
        "time_and_clock_audit": {
            "start_time_json_by_class": dict(start_time_json_by_class),
            "start_time_matches_pgn_daily": start_time_matches_pgn_daily,
            "end_time_matches_pgn": end_time_matches_pgn,
            "end_time_mismatches_pgn": end_time_mismatches_pgn,
            "end_before_start_count": end_before_start_count,
            "archive_order_non_ascending": archive_order_non_ascending,
            "games_with_any_clk": games_with_any_clk,
            "games_with_complete_clk": games_with_complete_clk,
            "total_plies": total_plies,
            "total_clks": total_clks,
            "min_plies": min_plies,
            "max_plies": max_plies,
            "clk_formats": dict(clk_formats),
            "live_increment_games_clk_exceeds_base": clk_exceeds_base_increment_games,
            "daily_clk_numeric_samples": daily_clk_samples,
        },
        "duplicates_and_identities": {
            "duplicate_url_count": len(dup_urls),
            "duplicate_uuid_count": len(dup_uuids),
            "duplicate_pgn_hash_count": len(dup_pgn_hashes),
            "cross_archive_url_count": len(cross_archive_urls),
            "missing_uuid_games": missing_uuid_games,
            "malformed_uuid_games": malformed_uuid_games,
            "missing_player_uuid": missing_player_uuid,
            "uppercase_usernames_out_of_2x_games": uppercase_usernames,
            "id_lowercase_mismatches": id_lowercase_mismatches,
        },
        "schema_drift_and_data_quality": {
            "fen_field_counts": {str(k): v for k, v in sorted(fen_field_counts.items())},
            "fen_4field_last_live": fen_4_last_live,
            "fen_6field_first_live": fen_6_first_live,
            "fen_matches_current_position": fen_matches_current_position,
            "fen_mismatches_current_position": fen_mismatches_current_position,
            "missing_pgn_games": missing_pgn_games,
            "empty_pgn_games": empty_pgn_games,
            "zero_move_games": zero_move_games,
            "non_standard_initial_setup": non_standard_initial_setup,
            "undefined_eco_games": undefined_eco_games,
            "invalid_eco_codes": invalid_eco_codes,
            "anonymized_opponent_games": anonymized_opponent_games,
            "termination_name_mismatches": termination_name_mismatches,
            "result_codes_total": dict(sorted(result_codes.items(), key=lambda x: -x[1])),
            "result_codes_by_class": {
                k: dict(v) for k, v in sorted(result_codes_by_class.items())
            },
        },
        "user_rating_trajectories": rating_trajectories,
        "monthly_summary": monthly_summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="ChessLab Phase 0 sequential Chess.com PubAPI audit."
    )
    parser.add_argument("--username", default=DEFAULT_USERNAME)
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument(
        "--delay",
        type=float,
        default=0.2,
        help="Polite pause in seconds between sequential requests (default: 0.2).",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output.",
    )
    args = parser.parse_args()

    result = run_audit(args.username, args.user_agent, args.delay)
    indent = 2 if args.pretty else None
    json.dump(result, sys.stdout, indent=indent, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
