"""Offline unit tests for PGN reconstruction, historical FENs, clocks, and V1 eligibility."""

from __future__ import annotations

from chesslab.ingestion.pgn_parser import parse_chesscom_game, parse_clock_to_ms
from tests.fixtures.synthetic_games import (
    CHESS960_START_FEN,
    PGN_CASTLING_EP_PROMO,
    PGN_CHESS960,
    PGN_DAILY,
    PGN_SPECIAL_MOVES,
    make_live_game,
)


def test_reconstructs_standard_game_and_historical_4field_fen():
    # Exact final board after 1.e4 e5 2.Qh5 Nc6 3.Bc4 Nf6 4.Qxf7#
    raw_4field = "r1bqkb1r/pppp1Qpp/2n2n2/4p3/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq -"
    game = make_live_game(pgn=PGN_SPECIAL_MOVES, fen=raw_4field)
    parsed = parse_chesscom_game(game)

    assert parsed.parse_status == "ok"
    assert parsed.analysis_eligible is True
    assert parsed.ineligible_reason is None
    assert parsed.ply_count == 7
    assert parsed.raw_fen_field_count == 4
    assert parsed.final_fen_reconstructed is not None
    assert len(parsed.final_fen_reconstructed.split()) == 6
    assert parsed.final_fen_epd_matches is True
    assert "historical_4field_raw_fen" in parsed.data_quality_flags
    assert parsed.start_time_source == "pgn_utc_header"
    assert parsed.started_at_utc == "2024-05-10T12:00:00Z"

    last_move = parsed.moves[-1]
    assert last_move.san == "Qxf7#"
    assert last_move.uci == "h5f7"
    assert last_move.is_capture is True
    assert last_move.is_check is True
    assert last_move.is_checkmate is True
    assert last_move.clock_remaining_ms == 172000  # 0:02:52.0
    assert last_move.time_spent_ms == 2000  # 2:54.0 -> 2:52.0


def test_castling_en_passant_promotion_and_post_increment_clocks():
    game = make_live_game(
        pgn=PGN_CASTLING_EP_PROMO,
        time_class="bullet",
        time_control="20+1",
        fen="2kr1b1Q/pppqpn1p/2n5/3p4/6b1/5N2/PPPPBPPP/RNBQ1RK1 w - - 7 9",
        eco="https://www.chess.com/openings/Undefined",
    )
    parsed = parse_chesscom_game(game)

    assert parsed.parse_status == "ok"
    assert parsed.analysis_eligible is True
    assert parsed.base_time_seconds == 20
    assert parsed.increment_seconds == 1
    assert parsed.raw_fen_field_count == 6
    assert parsed.final_fen_epd_matches is True
    assert "undefined_eco_url" in parsed.data_quality_flags
    assert "post_increment_clocks_observed" in parsed.data_quality_flags

    by_san = {m.san: m for m in parsed.moves}
    assert by_san["exf6"].is_en_passant is True
    assert by_san["exf6"].is_capture is True
    assert by_san["gxh8=Q"].promotion_piece == "q"
    assert by_san["O-O"].is_castling is True
    assert by_san["O-O-O"].is_castling is True

    # Move 1 White: base 20s + 1s inc = 21s, remaining 21.0s => 0ms spent, raw delta -1000ms
    m1 = parsed.moves[0]
    assert m1.clock_remaining_ms == 21000
    assert m1.raw_clock_delta_ms == -1000
    assert m1.time_spent_ms == 0
    assert m1.data_quality_status == "post_increment"

    # Move 2 White (ply 3): prev 21.0s + 1.0s inc - 21.8s = 200ms spent
    m3 = parsed.moves[2]
    assert m3.time_spent_ms == 200
    assert m3.data_quality_status == "post_increment"


def test_daily_clock_semantics_and_v1_exclusion():
    game = make_live_game(
        uuid="22222222-2222-4222-8222-222222222222",
        url="https://www.chess.com/game/daily/2000001",
        pgn=PGN_DAILY,
        time_class="daily",
        time_control="1/604800",
        white_result="agreed",
        black_result="agreed",
        start_time=1744272000,
        end_time=1744365600,
        fen="rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",
    )
    parsed = parse_chesscom_game(game)

    assert parsed.parse_status == "ok"
    assert parsed.analysis_eligible is False
    assert parsed.ineligible_reason == "daily_mode_out_of_v1_scope"
    assert parsed.clock_semantics == "elapsed_daily"
    assert parsed.start_time_source == "json_start_time"
    assert parsed.termination_normalized == "agreed"

    # Daily [%clk] is elapsed move time, NOT remaining time!
    assert parsed.moves[0].clock_remaining_ms is None
    assert parsed.moves[0].time_spent_ms == 2500
    assert parsed.moves[0].data_quality_status == "daily_elapsed"
    assert parsed.moves[1].clock_remaining_ms is None
    assert parsed.moves[1].time_spent_ms == (11 * 3600 + 10 * 60 + 18) * 1000 + 500


def test_chess960_reconstructed_but_excluded_from_v1():
    game = make_live_game(
        uuid="33333333-3333-4333-8333-333333333333",
        url="https://www.chess.com/game/live/3000001",
        pgn=PGN_CHESS960,
        rules="chess960",
        time_class="blitz",
        initial_setup=CHESS960_START_FEN,
        eco=None,
        fen="bbqnrkrn/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/BBQNRRK1 b kq - 1 2",
    )
    parsed = parse_chesscom_game(game)

    assert parsed.parse_status == "ok"
    assert parsed.analysis_eligible is False
    assert parsed.ineligible_reason == "non_standard_rules:chess960"
    assert parsed.ply_count == 3
    assert parsed.moves[2].is_castling is True
    assert "missing_eco_url" in parsed.data_quality_flags


def test_missing_invalid_and_anomalous_clocks_never_default_to_zero():
    pgn_clocks = """\
[Event "Live Chess"]
[Site "Chess.com"]
[Date "2025.05.01"]
[Round "-"]
[White "TestPlayerA"]
[Black "TestPlayerB"]
[Result "*"]
[Timezone "America/New_York"]
[UTCDate "2025.05.01"]
[UTCTime "12:00:00"]
[TimeControl "180"]
[Termination "OldDeletedHandle won by checkmate"]

1. e4 1... e5 {[%clk bad_clock]} 2. Nf3 {[%clk 0:03:20.0]} *
"""
    game = make_live_game(
        pgn=pgn_clocks,
        white_username="x-999999",
        white_result="win",
        black_result="brand_new_unknown_code",
        fen="rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2",
    )
    parsed = parse_chesscom_game(game)

    assert parsed.parse_status == "ok"
    assert parsed.termination_normalized == "unknown"
    assert "unknown_result_code" in parsed.data_quality_flags
    assert parsed.termination_username_mismatch is True
    assert "termination_username_mismatch" in parsed.data_quality_flags
    assert "anonymized_player_handle" in parsed.data_quality_flags
    assert "non_utc_pgn_timezone:America/New_York" in parsed.data_quality_flags

    # Move 1 missing clock -> None (NOT 0!)
    assert parsed.moves[0].clock_raw is None
    assert parsed.moves[0].clock_remaining_ms is None
    assert parsed.moves[0].time_spent_ms is None
    assert parsed.moves[0].data_quality_status == "missing_clock"

    # Move 2 invalid clock -> None (NOT 0!)
    assert parsed.moves[1].clock_raw == "bad_clock"
    assert parsed.moves[1].time_spent_ms is None
    assert parsed.moves[1].data_quality_status == "invalid_clock"

    # Move 3 clock 0:03:20 > 180s base with 0 inc -> anomalous negative delta => None (NOT 0!)
    assert parsed.moves[2].clock_remaining_ms == 200000
    assert parsed.moves[2].raw_clock_delta_ms == -20000
    assert parsed.moves[2].time_spent_ms is None
    assert parsed.moves[2].data_quality_status == "anomalous_clock"


def test_invalid_pgn_and_missing_pgn_handled_gracefully():
    bad_garbage_pgn = '[Event "Live"]\n\n1. e4 e5 2. Qh5 Ke7 3. Qxe9?? 1-0\n'
    parsed_garbage = parse_chesscom_game(make_live_game(pgn=bad_garbage_pgn))
    assert parsed_garbage.parse_status == "failed"
    assert parsed_garbage.analysis_eligible is False
    assert parsed_garbage.ineligible_reason == "pgn_parse_failed"
    assert parsed_garbage.parse_error is not None

    bad_illegal_pgn = '[Event "Live"]\n\n1. e4 e5 2. Qh5 Ke7 3. Qh8 1-0\n'
    parsed_illegal = parse_chesscom_game(make_live_game(pgn=bad_illegal_pgn))
    assert parsed_illegal.parse_status == "failed"
    assert parsed_illegal.analysis_eligible is False
    assert parsed_illegal.ineligible_reason == "pgn_parse_failed"
    assert parsed_illegal.parse_error is not None

    parsed_missing = parse_chesscom_game(make_live_game(pgn=None))
    assert parsed_missing.parse_status == "failed"
    assert parsed_missing.analysis_eligible is False
    assert "missing_pgn" in parsed_missing.data_quality_flags


def test_parse_clock_to_ms_edge_cases():
    assert parse_clock_to_ms("0:05:00") == 300000
    assert parse_clock_to_ms("0:00:00.3") == 300
    assert parse_clock_to_ms("11:10:18.5") == (11 * 3600 + 10 * 60 + 18) * 1000 + 500
    assert parse_clock_to_ms("0:61:00") is None
    assert parse_clock_to_ms("garbage") is None
