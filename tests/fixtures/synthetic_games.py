"""Controlled synthetic chess game fixtures for Phase 1 automated tests.

Contains strictly synthetic/anonymized data — zero personal user data or real opponent handles.
"""

from __future__ import annotations

from typing import Any

STANDARD_START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

# Synthetic game covering: kingside castling, en passant, promotion, checkmate, 4-field historical FEN
PGN_SPECIAL_MOVES = """\
[Event "Live Chess"]
[Site "Chess.com"]
[Date "2024.05.10"]
[Round "-"]
[White "TestPlayerA"]
[Black "TestPlayerB"]
[Result "1-0"]
[CurrentPosition "r1bqk2r/pppp1Qpp/2n2n2/2b1p3/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq -"]
[Timezone "UTC"]
[ECO "C20"]
[ECOUrl "https://www.chess.com/openings/Kings-Pawn-Opening"]
[UTCDate "2024.05.10"]
[UTCTime "12:00:00"]
[WhiteElo "750"]
[BlackElo "740"]
[TimeControl "180"]
[Termination "TestPlayerA won by checkmate"]
[StartTime "12:00:00"]
[EndDate "2024.05.10"]
[EndTime "12:02:00"]
[Link "https://www.chess.com/game/live/1000001"]

1. e4 {[%clk 0:02:59.0]} 1... e5 {[%clk 0:02:58.5]} 2. Qh5 {[%clk 0:02:57.0]} 2... Nc6 {[%clk 0:02:55.0]} 3. Bc4 {[%clk 0:02:54.0]} 3... Nf6 {[%clk 0:02:50.0]} 4. Qxf7# {[%clk 0:02:52.0]} 1-0
"""

# Synthetic game with castling, en passant capture, and queen promotion
PGN_CASTLING_EP_PROMO = """\
[Event "Live Chess"]
[Site "Chess.com"]
[Date "2025.06.01"]
[Round "-"]
[White "TestPlayerA"]
[Black "TestPlayerC"]
[Result "1-0"]
[Timezone "UTC"]
[ECO "B00"]
[ECOUrl "https://www.chess.com/openings/Undefined"]
[UTCDate "2025.06.01"]
[UTCTime "10:00:00"]
[WhiteElo "800"]
[BlackElo "790"]
[TimeControl "20+1"]
[Termination "TestPlayerA won by resignation"]
[StartTime "10:00:00"]
[EndDate "2025.06.01"]
[EndTime "10:01:00"]
[Link "https://www.chess.com/game/live/1000002"]

1. e4 {[%clk 0:00:21]} 1... d5 {[%clk 0:00:20.5]} 2. e5 {[%clk 0:00:21.8]} 2... f5 {[%clk 0:00:19.0]} 3. exf6 {[%clk 0:00:21.5]} 3... Nh6 {[%clk 0:00:18.0]} 4. fxg7 {[%clk 0:00:21.0]} 4... Nf7 {[%clk 0:00:17.0]} 5. gxh8=Q {[%clk 0:00:20.5]} 5... Nc6 {[%clk 0:00:16.0]} 6. Nf3 {[%clk 0:00:20.0]} 6... Bg4 {[%clk 0:00:15.0]} 7. Be2 {[%clk 0:00:19.5]} 7... Qd7 {[%clk 0:00:14.0]} 8. O-O {[%clk 0:00:19.0]} 8... O-O-O {[%clk 0:00:13.0]} 1-0
"""

# Synthetic Daily Chess game (elapsed time per move in [%clk])
PGN_DAILY = """\
[Event "Let's Play!"]
[Site "Chess.com"]
[Date "2025.04.10"]
[Round "-"]
[White "TestPlayerA"]
[Black "TestPlayerD"]
[Result "1/2-1/2"]
[Timezone "UTC"]
[ECO "C20"]
[ECOUrl "https://www.chess.com/openings/Kings-Pawn-Opening"]
[UTCDate "2025.04.10"]
[UTCTime "08:00:00"]
[WhiteElo "1050"]
[BlackElo "1040"]
[TimeControl "1/604800"]
[Termination "Game drawn by agreement"]
[StartTime "08:00:00"]
[EndDate "2025.04.11"]
[EndTime "10:00:00"]
[Link "https://www.chess.com/game/daily/2000001"]

1. e4 {[%clk 0:00:02.5]} 1... e5 {[%clk 11:10:18.5]} 1/2-1/2
"""

# Synthetic Chess960 game with non-standard initial_setup and legal Chess960 castling (K f1, R g1)
CHESS960_START_FEN = "bbqnrkrn/pppppppp/8/8/8/8/PPPPPPPP/BBQNRKRN w KQkq - 0 1"
PGN_CHESS960 = f"""\
[Event "Live Chess"]
[Site "Chess.com"]
[Date "2025.05.01"]
[Round "-"]
[White "TestPlayerA"]
[Black "TestPlayerE"]
[Result "1-0"]
[Variant "Chess960"]
[SetUp "1"]
[FEN "{CHESS960_START_FEN}"]
[Timezone "UTC"]
[UTCDate "2025.05.01"]
[UTCTime "14:00:00"]
[WhiteElo "700"]
[BlackElo "700"]
[TimeControl "180"]
[Termination "TestPlayerA won by resignation"]
[StartTime "14:00:00"]
[EndDate "2025.05.01"]
[EndTime "14:03:00"]
[Link "https://www.chess.com/game/live/3000001"]

1. e4 {{[%clk 0:02:59.0]}} 1... e5 {{[%clk 0:02:58.0]}} 2. O-O {{[%clk 0:02:55.0]}} 1-0
"""


def make_profile_payload(username: str = "testplayera") -> dict[str, Any]:
    return {
        "player_id": 999001,
        "@id": f"https://api.chess.com/pub/player/{username}",
        "url": f"https://www.chess.com/member/{username}",
        "username": "TestPlayerA",
        "country": "https://api.chess.com/pub/country/CH",
        "joined": 1675890136,
        "last_online": 1796814144,
        "status": "premium",
        "unknown_future_field": {"nested": True},
    }


def make_stats_payload() -> dict[str, Any]:
    return {
        "chess_rapid": {
            "last": {"rating": 764, "date": 1743844343, "rd": 132},
            "best": {"rating": 811, "date": 1683357924},
            "record": {"win": 10, "loss": 8, "draw": 2},
        },
        "chess_blitz": {
            "last": {"rating": 471, "date": 1796741763, "rd": 30},
            "best": {"rating": 858, "date": 1676465990},
            "record": {"win": 20, "loss": 22, "draw": 3},
        },
        "chess_bullet": {
            "last": {"rating": 607, "date": 1796810874, "rd": 80},
            "best": {"rating": 757, "date": 1685632847},
            "record": {"win": 15, "loss": 12, "draw": 1},
        },
        "chess_daily": {
            "last": {"rating": 1082, "date": 1796814131, "rd": 309},
            "best": {"rating": 1082, "date": 1745151924},
            "record": {"win": 3, "loss": 0, "draw": 1},
        },
        "future_mode_ignored": {"foo": "bar"},
    }


def make_live_game(
    *,
    uuid: str | None = "11111111-1111-4111-8111-111111111111",
    url: str | None = "https://www.chess.com/game/live/1000001",
    pgn: str | None = PGN_SPECIAL_MOVES,
    fen: str | None = "r1bqkb1r/pppp1Qpp/2n2n2/4p3/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq -",
    time_class: str = "blitz",
    time_control: str = "180",
    rules: str = "chess",
    rated: bool = True,
    end_time: int = 1715342520,
    accuracies: dict[str, float] | None = None,
    white_username: str = "TestPlayerA",
    white_uuid: str | None = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    white_result: str = "win",
    black_username: str = "TestPlayerB",
    black_uuid: str | None = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    black_result: str = "checkmated",
    initial_setup: str = STANDARD_START,
    eco: str | None = "https://www.chess.com/openings/Kings-Pawn-Opening",
    start_time: int | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "time_control": time_control,
        "end_time": end_time,
        "rated": rated,
        "tcn": "mC0Kgv",
        "initial_setup": initial_setup,
        "time_class": time_class,
        "rules": rules,
        "white": {
            "rating": 750,
            "result": white_result,
            "@id": f"https://api.chess.com/pub/player/{white_username.lower()}",
            "username": white_username,
        },
        "black": {
            "rating": 740,
            "result": black_result,
            "@id": f"https://api.chess.com/pub/player/{black_username.lower()}",
            "username": black_username,
        },
    }
    if white_uuid is not None:
        payload["white"]["uuid"] = white_uuid
    if black_uuid is not None:
        payload["black"]["uuid"] = black_uuid
    if uuid is not None:
        payload["uuid"] = uuid
    if url is not None:
        payload["url"] = url
    if pgn is not None:
        payload["pgn"] = pgn
    if fen is not None:
        payload["fen"] = fen
    if eco is not None:
        payload["eco"] = eco
    if accuracies is not None:
        payload["accuracies"] = accuracies
    if start_time is not None:
        payload["start_time"] = start_time
    if extra:
        payload.update(extra)
    return payload
