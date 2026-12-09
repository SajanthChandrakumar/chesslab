"""PGN reconstruction, clock normalization, and data-quality inspection using python-chess.

Design guarantees (Phase 1 / ADR-004 & ADR-005):
  - Reconstructs every position from the actual starting position and full move history
    (never trusts the historical 4-field/6-field `fen` field alone).
  - Handles standard chess and Chess960 (`chess.Board(..., chess960=True)`), while
    strictly excluding Chess960 and Daily games from Analysis Engine V1.
  - Handles castling, en passant, promotions, checkmate, draws, invalid PGNs, missing
    metadata, unknown result codes, renamed/deleted users, timezones, post-increment
    live clocks, and daily elapsed-time clocks.
  - Never converts missing or unreliable clocks into 0 seconds (`None` + explicit status).
"""

from __future__ import annotations

import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import chess
import chess.pgn

STANDARD_START_FEN = chess.STARTING_FEN
V1_ELIGIBLE_TIME_CLASSES = frozenset({"bullet", "blitz", "rapid"})
CLK_RE = re.compile(r"\[%clk\s+([^\]]+)\]")
CLK_VALUE_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})(?:\.(\d+))?$")
_PGN_HEADER_LINE_RE = re.compile(r'^\[[A-Za-z0-9_]+\s+".*"\]$')
_PGN_COMMENT_RE = re.compile(r"\{[^}]*\}")
_PGN_MOVE_NUM_RE = re.compile(r"\b\d+\.(?:\.\.)?")
_PGN_RESULT_RE = re.compile(r"(?:1-0|0-1|1/2-1/2|\*)$")


def _count_mainline_movetext_tokens(raw_pgn: str) -> int | None:
    """Count move tokens in a variation-free PGN to detect silent truncation on garbage tokens."""
    movetext_lines: list[str] = []
    in_movetext = False
    for line in raw_pgn.splitlines():
        stripped = line.strip()
        if not stripped:
            if not in_movetext:
                in_movetext = True
            continue
        if not in_movetext and _PGN_HEADER_LINE_RE.match(stripped):
            continue
        in_movetext = True
        movetext_lines.append(stripped)
    movetext = " ".join(movetext_lines).strip()
    if "(" in movetext or ")" in movetext:
        return None  # variations present; skip simple flat token count
    cleaned = _PGN_COMMENT_RE.sub(" ", movetext)
    cleaned = _PGN_MOVE_NUM_RE.sub(" ", cleaned)
    cleaned = _PGN_RESULT_RE.sub("", cleaned).strip()
    tokens = [tok for tok in cleaned.split() if tok and not tok.startswith("$")]
    return len(tokens)

KNOWN_RESULT_MAP: dict[str, str] = {
    "checkmated": "checkmate",
    "resigned": "resignation",
    "timeout": "timeout",
    "abandoned": "abandoned",
    "stalemate": "stalemate",
    "repetition": "repetition",
    "insufficient": "insufficient",
    "timevsinsufficient": "timevsinsufficient",
    "agreed": "agreed",
    "50move": "50move",
    "kingofthehill": "kingofthehill",
    "threecheck": "threecheck",
    "bughousepartnerlose": "bughousepartnerlose",
    "lose": "lose",
}


@dataclass(frozen=True, slots=True)
class ParsedMove:
    ply: int
    fullmove_number: int
    side_to_move: str  # white | black
    san: str
    uci: str
    fen_before: str
    fen_after: str
    epd_before: str
    position_history_hash: str
    halfmove_clock_before: int
    legal_moves_count: int
    is_capture: bool
    is_check: bool
    is_checkmate: bool
    is_castling: bool
    is_en_passant: bool
    promotion_piece: str | None
    clock_raw: str | None
    clock_remaining_ms: int | None
    time_spent_ms: int | None
    raw_clock_delta_ms: int | None
    data_quality_status: str


@dataclass(slots=True)
class ParsedGameResult:
    parse_status: str  # ok | failed
    parse_error: str | None
    analysis_eligible: bool
    ineligible_reason: str | None

    rules: str
    time_class: str
    time_control_raw: str
    base_time_seconds: int | None
    increment_seconds: int | None
    clock_semantics: str  # remaining_live | elapsed_daily | none

    white_result_raw: str
    black_result_raw: str
    result_pgn: str | None
    termination_normalized: str
    termination_raw_pgn: str | None
    termination_username_mismatch: bool

    started_at_utc: str | None
    start_time_source: str  # json_start_time | pgn_utc_header | missing
    ended_at_utc: str | None
    pgn_timezone_raw: str | None

    eco_code: str | None
    eco_url: str | None

    initial_setup_fen: str
    final_fen_raw: str | None
    raw_fen_field_count: int | None
    final_fen_reconstructed: str | None
    final_fen_epd_matches: bool | None

    ply_count: int
    moves: list[ParsedMove] = field(default_factory=list)
    data_quality_flags: list[str] = field(default_factory=list)


def epd_of_fen(fen: str) -> str:
    """Return canonical 4-field EPD (board, turn, castling, ep) from a 4- or 6-field FEN."""
    parts = fen.strip().split()
    return " ".join(parts[:4])


def parse_clock_to_ms(clock_str: str | None) -> int | None:
    """Parse Chess.com `[%clk H:MM:SS(.d)]` string into integer milliseconds."""
    if not clock_str:
        return None
    m = CLK_VALUE_RE.fullmatch(clock_str.strip())
    if not m:
        return None
    hours = int(m.group(1))
    minutes = int(m.group(2))
    seconds = int(m.group(3))
    frac = m.group(4)
    if minutes >= 60 or seconds >= 60:
        return None
    ms = (hours * 3600 + minutes * 60 + seconds) * 1000
    if frac:
        # Pad/truncate fractional digits to milliseconds (e.g. "2" -> 200ms, "25" -> 250ms)
        ms += int(frac[:3].ljust(3, "0"))
    return ms


def parse_time_control(
    time_control_raw: str, time_class: str
) -> tuple[int | None, int | None]:
    """Extract (base_time_seconds, increment_seconds) for live games; (None, None) for daily/invalid."""
    tc = time_control_raw.strip()
    if not tc or time_class == "daily" or "/" in tc:
        return None, None
    if "+" in tc:
        base_part, inc_part = tc.split("+", 1)
        try:
            base_s = int(base_part)
            inc_s = int(inc_part)
            if base_s >= 0 and inc_s >= 0:
                return base_s, inc_s
        except ValueError:
            return None, None
        return None, None
    try:
        base_s = int(tc)
        if base_s >= 0:
            return base_s, 0
    except ValueError:
        return None, None
    return None, None


def normalize_termination(
    white_result: str, black_result: str
) -> tuple[str, bool]:
    """Map Chess.com white/black result strings to a normalized termination code.

    Returns (termination_normalized, is_unknown_result).
    Never parses winner names from PGN `[Termination]`.
    """
    w = white_result.strip().lower()
    b = black_result.strip().lower()

    if w == "win":
        if b in KNOWN_RESULT_MAP:
            return KNOWN_RESULT_MAP[b], False
        return "unknown", True
    if b == "win":
        if w in KNOWN_RESULT_MAP:
            return KNOWN_RESULT_MAP[w], False
        return "unknown", True
    if w == b and w in KNOWN_RESULT_MAP:
        return KNOWN_RESULT_MAP[w], False
    for code in (w, b):
        if code in KNOWN_RESULT_MAP:
            return KNOWN_RESULT_MAP[code], False
    return "unknown", True


def _format_unix_utc(ts: Any) -> str | None:
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError):
        return None


def _parse_pgn_utc_timestamp(
    date_str: str | None, time_str: str | None
) -> tuple[str | None, int | None]:
    if not date_str or not time_str:
        return None, None
    d = date_str.strip()
    t = time_str.strip()
    if "?" in d or "?" in t:
        return None, None
    try:
        dt = datetime.strptime(f"{d} {t}", "%Y.%m.%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), int(dt.timestamp())
    except ValueError:
        return None, None


def _compute_position_history_hash(
    epd_before: str, repetition_count: int, halfmove_clock: int
) -> str:
    """Hash position EPD with its in-game repetition count and 50-move bucket."""
    # Exact repetition count + epd cleanly separates repeated vs first-time positions
    payload = f"{epd_before}|rep={repetition_count}|hmc={halfmove_clock}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _detect_termination_username_mismatch(
    termination_pgn: str | None,
    white_username: str,
    black_username: str,
) -> bool:
    if not termination_pgn or " won" not in termination_pgn:
        return False
    winner_prefix = termination_pgn.split(" won", 1)[0].strip()
    if not winner_prefix:
        return False
    return winner_prefix.lower() not in (
        white_username.strip().lower(),
        black_username.strip().lower(),
    )


def _compute_eligibility(
    *,
    parse_status: str,
    rules: str,
    time_class: str,
    ply_count: int,
) -> tuple[bool, str | None]:
    if parse_status != "ok":
        return False, "pgn_parse_failed"
    if rules != "chess":
        return False, f"non_standard_rules:{rules}"
    if time_class == "daily":
        return False, "daily_mode_out_of_v1_scope"
    if time_class not in V1_ELIGIBLE_TIME_CLASSES:
        return False, f"unsupported_time_class:{time_class}"
    if ply_count < 1:
        return False, "zero_moves"
    return True, None


def parse_chesscom_game(game_payload: dict[str, Any]) -> ParsedGameResult:
    """Parse and reconstruct a Chess.com monthly archive game object."""
    flags: list[str] = []

    rules = str(game_payload.get("rules") or "unknown").strip().lower()
    time_class = str(game_payload.get("time_class") or "other").strip().lower()
    time_control_raw = str(game_payload.get("time_control") or "").strip()
    base_s, inc_s = parse_time_control(time_control_raw, time_class)

    white_obj = game_payload.get("white") if isinstance(game_payload.get("white"), dict) else {}
    black_obj = game_payload.get("black") if isinstance(game_payload.get("black"), dict) else {}
    white_username = str(white_obj.get("username") or "unknown")
    black_username = str(black_obj.get("username") or "unknown")
    white_result_raw = str(white_obj.get("result") or "missing").strip()
    black_result_raw = str(black_obj.get("result") or "missing").strip()

    termination_normalized, is_unknown_result = normalize_termination(
        white_result_raw, black_result_raw
    )
    if is_unknown_result:
        flags.append("unknown_result_code")

    if not game_payload.get("uuid"):
        flags.append("missing_game_uuid")
    if not white_obj.get("uuid") or not black_obj.get("uuid"):
        flags.append("missing_player_uuid")

    for uname in (white_username, black_username):
        if uname.startswith("x-") and uname[2:].isdigit():
            flags.append("anonymized_player_handle")
            break

    eco_url = game_payload.get("eco") if isinstance(game_payload.get("eco"), str) else None
    if eco_url is None:
        flags.append("missing_eco_url")
    elif eco_url.endswith("/Undefined"):
        flags.append("undefined_eco_url")

    final_fen_raw = (
        game_payload.get("fen").strip()
        if isinstance(game_payload.get("fen"), str) and game_payload.get("fen").strip()
        else None
    )
    raw_fen_field_count = len(final_fen_raw.split()) if final_fen_raw else None
    if raw_fen_field_count == 4:
        flags.append("historical_4field_raw_fen")
    elif raw_fen_field_count is not None and raw_fen_field_count not in (4, 6):
        flags.append(f"unusual_raw_fen_fields:{raw_fen_field_count}")

    initial_setup_raw = (
        game_payload.get("initial_setup").strip()
        if isinstance(game_payload.get("initial_setup"), str)
        and game_payload.get("initial_setup").strip()
        else STANDARD_START_FEN
    )

    if time_class == "daily":
        clock_semantics = "elapsed_daily"
    elif time_class in V1_ELIGIBLE_TIME_CLASSES:
        clock_semantics = "remaining_live"
    else:
        clock_semantics = "none"

    ended_at_utc = _format_unix_utc(game_payload.get("end_time"))
    if ended_at_utc is None:
        flags.append("missing_end_time")

    json_start_utc = _format_unix_utc(game_payload.get("start_time"))
    started_at_utc = json_start_utc
    start_time_source = "json_start_time" if json_start_utc else "missing"

    raw_pgn = game_payload.get("pgn")
    if not isinstance(raw_pgn, str) or not raw_pgn.strip():
        flags.append("missing_pgn")
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error="Missing or empty PGN field",
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=None,
            termination_normalized=termination_normalized,
            termination_raw_pgn=None,
            termination_username_mismatch=False,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=None,
            eco_code=None,
            eco_url=eco_url,
            initial_setup_fen=initial_setup_raw,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    # Parse PGN with python-chess
    try:
        pgn_game = chess.pgn.read_game(io.StringIO(raw_pgn))
    except Exception as exc:
        flags.append("pgn_reader_exception")
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error=f"PGN reader exception: {exc}",
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=None,
            termination_normalized=termination_normalized,
            termination_raw_pgn=None,
            termination_username_mismatch=False,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=None,
            eco_code=None,
            eco_url=eco_url,
            initial_setup_fen=initial_setup_raw,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    if pgn_game is None:
        flags.append("pgn_empty_game")
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error="python-chess returned None for PGN",
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=None,
            termination_normalized=termination_normalized,
            termination_raw_pgn=None,
            termination_username_mismatch=False,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=None,
            eco_code=None,
            eco_url=eco_url,
            initial_setup_fen=initial_setup_raw,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    headers = pgn_game.headers
    result_pgn = headers.get("Result")
    eco_code = headers.get("ECO")
    termination_raw_pgn = headers.get("Termination")
    pgn_timezone_raw = headers.get("Timezone")

    if pgn_timezone_raw and pgn_timezone_raw.upper() != "UTC":
        flags.append(f"non_utc_pgn_timezone:{pgn_timezone_raw}")

    term_mismatch = _detect_termination_username_mismatch(
        termination_raw_pgn, white_username, black_username
    )
    if term_mismatch:
        flags.append("termination_username_mismatch")

    pgn_start_iso, pgn_start_epoch = _parse_pgn_utc_timestamp(
        headers.get("UTCDate"), headers.get("UTCTime") or headers.get("StartTime")
    )
    if started_at_utc is None and pgn_start_iso is not None:
        started_at_utc = pgn_start_iso
        start_time_source = "pgn_utc_header"
    elif started_at_utc is None:
        flags.append("missing_start_time")

    pgn_end_iso, pgn_end_epoch = _parse_pgn_utc_timestamp(
        headers.get("EndDate"), headers.get("EndTime")
    )
    if ended_at_utc is None and pgn_end_iso is not None:
        ended_at_utc = pgn_end_iso
        flags.append("end_time_derived_from_pgn")
    elif (
        pgn_end_epoch is not None
        and isinstance(game_payload.get("end_time"), int)
        and abs(pgn_end_epoch - int(game_payload["end_time"])) > 1
    ):
        flags.append("end_time_pgn_mismatch")

    if pgn_start_epoch is not None and pgn_end_epoch is not None and pgn_end_epoch < pgn_start_epoch:
        flags.append("end_time_before_start_time")

    # Determine actual starting board (respecting Chess960 & custom [FEN] / initial_setup)
    is_chess960 = rules == "chess960" or headers.get("Variant", "").lower() == "chess960"
    start_fen = headers.get("FEN") or initial_setup_raw or STANDARD_START_FEN

    if pgn_game.errors:
        flags.append("pgn_parse_errors")
        err_msg = "; ".join(str(e) for e in pgn_game.errors[:5])
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error=err_msg,
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=result_pgn,
            termination_normalized=termination_normalized,
            termination_raw_pgn=termination_raw_pgn,
            termination_username_mismatch=term_mismatch,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=pgn_timezone_raw,
            eco_code=eco_code,
            eco_url=eco_url,
            initial_setup_fen=start_fen,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    try:
        board = chess.Board(start_fen, chess960=is_chess960)
    except ValueError as exc:
        flags.append("invalid_initial_setup_fen")
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error=f"Invalid initial setup FEN {start_fen!r}: {exc}",
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=result_pgn,
            termination_normalized=termination_normalized,
            termination_raw_pgn=termination_raw_pgn,
            termination_username_mismatch=term_mismatch,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=pgn_timezone_raw,
            eco_code=eco_code,
            eco_url=eco_url,
            initial_setup_fen=start_fen,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    normalized_initial_fen = board.fen()
    if normalized_initial_fen != STANDARD_START_FEN:
        flags.append("non_standard_initial_setup")

    # Walk mainline moves and reconstruct every half-move position + clocks
    parsed_moves: list[ParsedMove] = []
    epd_counts: Counter[str] = Counter()
    prev_remaining_ms: dict[str, int | None] = {"white": None, "black": None}
    base_ms = base_s * 1000 if base_s is not None else None
    inc_ms = inc_s * 1000 if inc_s is not None else 0

    any_missing_clock = False
    any_invalid_clock = False
    any_anomalous_clock = False
    any_post_increment = False

    node = pgn_game
    ply = 0
    while node.variations:
        next_node = node.variations[0]
        move = next_node.move
        if move not in board.legal_moves:
            flags.append("illegal_move_in_pgn")
            eligible, reason = _compute_eligibility(
                parse_status="failed", rules=rules, time_class=time_class, ply_count=0
            )
            return ParsedGameResult(
                parse_status="failed",
                parse_error=f"Illegal move {move.uci()} at ply {ply + 1}",
                analysis_eligible=eligible,
                ineligible_reason=reason,
                rules=rules,
                time_class=time_class,
                time_control_raw=time_control_raw,
                base_time_seconds=base_s,
                increment_seconds=inc_s,
                clock_semantics=clock_semantics,
                white_result_raw=white_result_raw,
                black_result_raw=black_result_raw,
                result_pgn=result_pgn,
                termination_normalized=termination_normalized,
                termination_raw_pgn=termination_raw_pgn,
                termination_username_mismatch=term_mismatch,
                started_at_utc=started_at_utc,
                start_time_source=start_time_source,
                ended_at_utc=ended_at_utc,
                pgn_timezone_raw=pgn_timezone_raw,
                eco_code=eco_code,
                eco_url=eco_url,
                initial_setup_fen=normalized_initial_fen,
                final_fen_raw=final_fen_raw,
                raw_fen_field_count=raw_fen_field_count,
                final_fen_reconstructed=None,
                final_fen_epd_matches=None,
                ply_count=0,
                moves=[],
                data_quality_flags=sorted(set(flags)),
            )

        ply += 1
        side = "white" if board.turn == chess.WHITE else "black"
        fullmove_number = board.fullmove_number
        fen_before = board.fen()
        epd_before = epd_of_fen(fen_before)
        epd_counts[epd_before] += 1
        halfmove_before = board.halfmove_clock
        pos_hist_hash = _compute_position_history_hash(
            epd_before, epd_counts[epd_before], halfmove_before
        )
        legal_moves_count = board.legal_moves.count()

        san = board.san(move)
        uci = move.uci()
        is_capture = board.is_capture(move)
        is_castling = board.is_castling(move)
        is_en_passant = board.is_en_passant(move)
        promotion_piece = (
            chess.piece_symbol(move.promotion) if move.promotion is not None else None
        )

        # Reset repetition counter on irreversible moves (pawn move or capture)
        if board.is_zeroing(move):
            epd_counts.clear()

        board.push(move)
        fen_after = board.fen()
        is_check = board.is_check()
        is_checkmate = board.is_checkmate()

        # Clock extraction & semantics
        comment = next_node.comment or ""
        clk_match = CLK_RE.search(comment)
        clock_raw = clk_match.group(1).strip() if clk_match else None
        parsed_clk_ms = parse_clock_to_ms(clock_raw) if clock_raw is not None else None

        clock_remaining_ms: int | None = None
        time_spent_ms: int | None = None
        raw_clock_delta_ms: int | None = None
        move_quality_status = "ok"

        if clock_raw is None:
            any_missing_clock = True
            move_quality_status = "missing_clock"
        elif parsed_clk_ms is None:
            any_invalid_clock = True
            move_quality_status = "invalid_clock"
        elif clock_semantics == "elapsed_daily":
            # Daily chess `[%clk]` records elapsed time spent on the move, NOT remaining clock!
            clock_remaining_ms = None
            time_spent_ms = parsed_clk_ms
            raw_clock_delta_ms = parsed_clk_ms
            move_quality_status = "daily_elapsed"
        elif clock_semantics == "remaining_live":
            clock_remaining_ms = parsed_clk_ms
            prev_ms = prev_remaining_ms[side]
            if prev_ms is None:
                if base_ms is None:
                    time_spent_ms = None
                    raw_clock_delta_ms = None
                    move_quality_status = "no_time_control"
                else:
                    raw_clock_delta_ms = base_ms - parsed_clk_ms
                    spent = base_ms + inc_ms - parsed_clk_ms
                    if inc_ms > 0 and parsed_clk_ms > base_ms:
                        any_post_increment = True
                    if spent < 0:
                        any_anomalous_clock = True
                        time_spent_ms = None
                        move_quality_status = "anomalous_clock"
                    else:
                        time_spent_ms = spent
                        move_quality_status = (
                            "post_increment"
                            if (inc_ms > 0 and parsed_clk_ms > base_ms)
                            else "ok"
                        )
            else:
                raw_clock_delta_ms = prev_ms - parsed_clk_ms
                spent = prev_ms + inc_ms - parsed_clk_ms
                if inc_ms > 0 and base_ms is not None and parsed_clk_ms > base_ms:
                    any_post_increment = True
                if spent < 0:
                    any_anomalous_clock = True
                    time_spent_ms = None
                    move_quality_status = "anomalous_clock"
                else:
                    time_spent_ms = spent
                    if inc_ms > 0 and (
                        (base_ms is not None and parsed_clk_ms > base_ms)
                        or raw_clock_delta_ms < 0
                    ):
                        move_quality_status = "post_increment"
                    else:
                        move_quality_status = "ok"
            prev_remaining_ms[side] = parsed_clk_ms
        else:
            move_quality_status = "unknown_clock_semantics"

        parsed_moves.append(
            ParsedMove(
                ply=ply,
                fullmove_number=fullmove_number,
                side_to_move=side,
                san=san,
                uci=uci,
                fen_before=fen_before,
                fen_after=fen_after,
                epd_before=epd_before,
                position_history_hash=pos_hist_hash,
                halfmove_clock_before=halfmove_before,
                legal_moves_count=legal_moves_count,
                is_capture=is_capture,
                is_check=is_check,
                is_checkmate=is_checkmate,
                is_castling=is_castling,
                is_en_passant=is_en_passant,
                promotion_piece=promotion_piece,
                clock_raw=clock_raw,
                clock_remaining_ms=clock_remaining_ms,
                time_spent_ms=time_spent_ms,
                raw_clock_delta_ms=raw_clock_delta_ms,
                data_quality_status=move_quality_status,
            )
        )
        node = next_node

    expected_tokens = _count_mainline_movetext_tokens(raw_pgn)
    if expected_tokens is not None and len(parsed_moves) != expected_tokens:
        flags.append("pgn_unparsed_tokens")
        eligible, reason = _compute_eligibility(
            parse_status="failed", rules=rules, time_class=time_class, ply_count=0
        )
        return ParsedGameResult(
            parse_status="failed",
            parse_error=(
                f"Unparsed/malformed movetext tokens in PGN "
                f"(reconstructed {len(parsed_moves)} plies, found {expected_tokens} tokens)"
            ),
            analysis_eligible=eligible,
            ineligible_reason=reason,
            rules=rules,
            time_class=time_class,
            time_control_raw=time_control_raw,
            base_time_seconds=base_s,
            increment_seconds=inc_s,
            clock_semantics=clock_semantics,
            white_result_raw=white_result_raw,
            black_result_raw=black_result_raw,
            result_pgn=result_pgn,
            termination_normalized=termination_normalized,
            termination_raw_pgn=termination_raw_pgn,
            termination_username_mismatch=term_mismatch,
            started_at_utc=started_at_utc,
            start_time_source=start_time_source,
            ended_at_utc=ended_at_utc,
            pgn_timezone_raw=pgn_timezone_raw,
            eco_code=eco_code,
            eco_url=eco_url,
            initial_setup_fen=normalized_initial_fen,
            final_fen_raw=final_fen_raw,
            raw_fen_field_count=raw_fen_field_count,
            final_fen_reconstructed=None,
            final_fen_epd_matches=None,
            ply_count=0,
            moves=[],
            data_quality_flags=sorted(set(flags)),
        )

    if any_missing_clock:
        flags.append("missing_clock_on_some_moves")
    if any_invalid_clock:
        flags.append("invalid_clock_on_some_moves")
    if any_anomalous_clock:
        flags.append("anomalous_clock_delta")
    if any_post_increment:
        flags.append("post_increment_clocks_observed")
    if clock_semantics == "elapsed_daily":
        flags.append("daily_elapsed_clock_semantics")

    final_fen_reconstructed = board.fen()
    final_fen_epd_matches: bool | None = None
    if final_fen_raw:
        final_fen_epd_matches = epd_of_fen(final_fen_reconstructed) == epd_of_fen(
            final_fen_raw
        )
        if not final_fen_epd_matches:
            flags.append("final_fen_epd_mismatch")

    if ply == 0:
        flags.append("zero_move_game")

    eligible, reason = _compute_eligibility(
        parse_status="ok", rules=rules, time_class=time_class, ply_count=ply
    )
    if not eligible and reason:
        flags.append(f"v1_excluded:{reason}")

    return ParsedGameResult(
        parse_status="ok",
        parse_error=None,
        analysis_eligible=eligible,
        ineligible_reason=reason,
        rules=rules,
        time_class=time_class,
        time_control_raw=time_control_raw,
        base_time_seconds=base_s,
        increment_seconds=inc_s,
        clock_semantics=clock_semantics,
        white_result_raw=white_result_raw,
        black_result_raw=black_result_raw,
        result_pgn=result_pgn,
        termination_normalized=termination_normalized,
        termination_raw_pgn=termination_raw_pgn,
        termination_username_mismatch=term_mismatch,
        started_at_utc=started_at_utc,
        start_time_source=start_time_source,
        ended_at_utc=ended_at_utc,
        pgn_timezone_raw=pgn_timezone_raw,
        eco_code=eco_code,
        eco_url=eco_url,
        initial_setup_fen=normalized_initial_fen,
        final_fen_raw=final_fen_raw,
        raw_fen_field_count=raw_fen_field_count,
        final_fen_reconstructed=final_fen_reconstructed,
        final_fen_epd_matches=final_fen_epd_matches,
        ply_count=ply,
        moves=parsed_moves,
        data_quality_flags=sorted(set(flags)),
    )
