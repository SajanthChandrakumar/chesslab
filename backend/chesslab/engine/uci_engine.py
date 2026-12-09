"""Stockfish UCI engine wrapper built on python-chess.

Guarantees (Phase 2):
  - Explicit startup, UCI handshake, option validation, binary/NNUE fingerprinting
  - Threads=1 default, configurable Hash, UCI_ShowWDL=true, no artificial strength cap
  - Strict pre-search board validation and automatic terminal-state interception
    (distinct from claimable 3-fold / 50-move draws!)
  - Full move history passed via `board` (`position startpos/fen ... moves ...`)
  - Explicit Cold-TT reset strategies (`ucinewgame`, `clear_hash`, `ucinewgame_and_clear_hash`, `none`)
  - Honest stop-reason & reliability reporting (never fabricated)
  - Full PV legality verification, explicit bound-score tracking, and orphan-free process shutdown
"""

from __future__ import annotations

import atexit
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import time
import weakref
from pathlib import Path
from typing import Any

import chess
import chess.engine

from chesslab.engine.types import (
    EngineConfigurationError,
    EngineCrashError,
    EngineFingerprintData,
    EngineLineResult,
    EngineStartupError,
    EngineTimeoutError,
    InvalidPositionError,
    SearchResult,
)

logger = logging.getLogger(__name__)

_ACTIVE_ENGINES: "weakref.WeakSet[StockfishEngine]" = weakref.WeakSet()
_SAME_GAME_SENTINEL = object()


def _cleanup_active_engines() -> None:
    for eng in list(_ACTIVE_ENGINES):
        try:
            eng.close()
        except Exception:
            pass


atexit.register(_cleanup_active_engines)


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_compiler_info(binary_path: Path, timeout_s: float = 5.0) -> str | None:
    """Query Stockfish's optional `compiler` command for build metadata."""
    try:
        proc = subprocess.run(
            [str(binary_path)],
            input="compiler\nquit\n",
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        lines = [
            line.strip()
            for line in proc.stdout.splitlines()
            if line.strip() and not line.startswith("Stockfish ")
        ]
        return "\n".join(lines) if lines else None
    except Exception:
        return None


def inspect_board_state(
    board: chess.Board,
) -> tuple[bool, str | None, list[str]]:
    """Distinguish automatic terminal game ends from merely claimable draws.

    Returns: (is_terminal, terminal_type, claimable_draw_flags).
    """
    if not board.is_valid():
        raise InvalidPositionError(f"Invalid chess position FEN: {board.fen()!r}")

    if board.is_checkmate():
        # Side to move is checkmated -> the opposite side delivered mate and won
        terminal_type = (
            "checkmate_black_wins" if board.turn == chess.WHITE else "checkmate_white_wins"
        )
        return True, terminal_type, []
    if board.is_stalemate():
        return True, "stalemate", []
    if board.is_insufficient_material():
        return True, "draw_insufficient", []
    if board.is_seventyfive_moves():
        return True, "draw_75move", []
    if board.is_fivefold_repetition():
        return True, "draw_fivefold", []

    claimable: list[str] = []
    if board.can_claim_threefold_repetition():
        claimable.append("can_claim_threefold")
    if board.can_claim_fifty_moves():
        claimable.append("can_claim_fifty_moves")
    return False, None, claimable


def validate_and_format_pv(
    board: chess.Board, pv_moves: list[chess.Move] | None
) -> tuple[str | None, str | None, bool]:
    """Replay a PV on a copy of `board` to verify 100% legality and derive SAN."""
    if not pv_moves:
        return None, None, True
    sim = board.copy(stack=False)
    uci_tokens: list[str] = []
    san_tokens: list[str] = []
    for mv in pv_moves:
        if mv not in sim.legal_moves:
            return (
                " ".join(m.uci() for m in pv_moves),
                None,
                False,
            )
        san_tokens.append(sim.san(mv))
        uci_tokens.append(mv.uci())
        sim.push(mv)
    return " ".join(uci_tokens), " ".join(san_tokens), True


def build_terminal_search_result(
    board: chess.Board,
    terminal_type: str,
    *,
    requested_nodes: int,
    movetime_cap_ms: int,
    reset_strategy: str,
    restricted_move_uci: str | None = None,
) -> SearchResult:
    """Construct an exact deterministic SearchResult for an automatic terminal board."""
    is_white_turn = board.turn == chess.WHITE
    if terminal_type == "checkmate_white_wins":
        score_type = "terminal_mate"
        white_wdl = (1000, 0, 0)
        raw_wdl = (1000, 0, 0) if is_white_turn else (0, 0, 1000)
    elif terminal_type == "checkmate_black_wins":
        score_type = "terminal_mate"
        white_wdl = (0, 0, 1000)
        raw_wdl = (0, 0, 1000) if is_white_turn else (1000, 0, 0)
    else:
        score_type = "terminal_draw"
        white_wdl = (0, 1000, 0)
        raw_wdl = (0, 1000, 0)

    line = EngineLineResult(
        multipv_rank=1,
        score_type=score_type,
        raw_score_cp=0 if score_type == "terminal_draw" else None,
        raw_score_mate=None,
        white_score_cp=0 if score_type == "terminal_draw" else None,
        white_score_mate=None,
        mover_score_cp=0 if score_type == "terminal_draw" else None,
        mover_score_mate=None,
        raw_wdl_win=raw_wdl[0],
        raw_wdl_draw=raw_wdl[1],
        raw_wdl_loss=raw_wdl[2],
        white_wdl_win=white_wdl[0],
        white_wdl_draw=white_wdl[1],
        white_wdl_loss=white_wdl[2],
        is_lowerbound=False,
        is_upperbound=False,
        best_move_uci=None,
        pv_uci=None,
        pv_san=None,
        pv_is_legal=True,
        depth=0,
        seldepth=0,
        nodes=0,
        nps=None,
        engine_time_ms=0,
        tbhits=0,
        hashfull=None,
    )
    return SearchResult(
        lines=[line],
        wall_time_ms=0,
        requested_nodes=requested_nodes,
        movetime_cap_ms=movetime_cap_ms,
        stop_reason="terminal",
        stop_reason_reliability="exact",
        is_time_capped=False,
        is_incomplete=False,
        reset_strategy=reset_strategy,
        restricted_move_uci=restricted_move_uci,
        is_terminal=True,
        terminal_type=terminal_type,
        claimable_draw_flags=[],
        cache_hit=False,
    )


def _extract_line_from_info(
    board: chess.Board, info: chess.engine.InfoDict, fallback_rank: int
) -> EngineLineResult:
    """Convert a python-chess InfoDict into our strictly typed EngineLineResult."""
    multipv_rank = int(info.get("multipv", fallback_rank))
    pv_moves = list(info.get("pv", []))
    pv_uci, pv_san, pv_is_legal = validate_and_format_pv(board, pv_moves)
    best_move_uci = pv_moves[0].uci() if pv_moves else None

    pov_score = info.get("score")
    score_type = "none"
    raw_cp: int | None = None
    raw_mate: int | None = None
    white_cp: int | None = None
    white_mate: int | None = None
    mover_cp: int | None = None
    mover_mate: int | None = None

    if pov_score is not None:
        rel = pov_score.relative
        wh = pov_score.white()
        if rel.is_mate():
            score_type = "mate"
            raw_mate = rel.mate()
            white_mate = wh.mate()
            mover_mate = raw_mate
        else:
            score_type = "cp"
            raw_cp = rel.score()
            white_cp = wh.score()
            mover_cp = raw_cp

    pov_wdl = info.get("wdl")
    raw_w = raw_d = raw_l = None
    wh_w = wh_d = wh_l = None
    if pov_wdl is not None:
        rw = pov_wdl.relative
        ww = pov_wdl.white()
        raw_w, raw_d, raw_l = int(rw.wins), int(rw.draws), int(rw.losses)
        wh_w, wh_d, wh_l = int(ww.wins), int(ww.draws), int(ww.losses)

    engine_time = info.get("time")
    engine_time_ms = int(round(float(engine_time) * 1000)) if engine_time is not None else None

    return EngineLineResult(
        multipv_rank=multipv_rank,
        score_type=score_type,
        raw_score_cp=raw_cp,
        raw_score_mate=raw_mate,
        white_score_cp=white_cp,
        white_score_mate=white_mate,
        mover_score_cp=mover_cp,
        mover_score_mate=mover_mate,
        raw_wdl_win=raw_w,
        raw_wdl_draw=raw_d,
        raw_wdl_loss=raw_l,
        white_wdl_win=wh_w,
        white_wdl_draw=wh_d,
        white_wdl_loss=wh_l,
        is_lowerbound=bool(info.get("lowerbound", False)),
        is_upperbound=bool(info.get("upperbound", False)),
        best_move_uci=best_move_uci,
        pv_uci=pv_uci,
        pv_san=pv_san,
        pv_is_legal=pv_is_legal,
        depth=int(info.get("depth", 0)),
        seldepth=int(info["seldepth"]) if "seldepth" in info else None,
        nodes=int(info.get("nodes", 0)),
        nps=int(info["nps"]) if "nps" in info else None,
        engine_time_ms=engine_time_ms,
        tbhits=int(info["tbhits"]) if "tbhits" in info else None,
        hashfull=int(info["hashfull"]) if "hashfull" in info else None,
    )


def infer_stop_reason(
    *,
    lines: list[EngineLineResult],
    max_nodes_seen: int,
    requested_nodes: int,
    movetime_cap_ms: int,
    wall_time_ms: int,
) -> tuple[str, str, bool, bool]:
    """Honestly infer stop_reason and reliability without inventing unverified claims.

    Returns: (stop_reason, stop_reason_reliability, is_time_capped, is_incomplete).
    """
    if not lines:
        return "unknown", "unknown", False, True

    primary = lines[0]
    nodes = max(primary.nodes, max_nodes_seen)
    eng_ms = primary.engine_time_ms if primary.engine_time_ms is not None else wall_time_ms

    # Check if safety wall-clock / movetime cap clearly fired before reaching node budget
    if nodes < requested_nodes and (
        eng_ms >= movetime_cap_ms * 0.90 or wall_time_ms >= movetime_cap_ms * 0.95
    ):
        return "movetime_cap", "inferred", True, True

    if nodes >= requested_nodes:
        if eng_ms >= movetime_cap_ms:
            return "movetime_cap", "inferred", True, False
        return "nodes_limit", "inferred", False, False

    if primary.score_type == "mate" and primary.raw_score_mate is not None:
        return "mate_found", "inferred", False, False

    # Stockfish under `go nodes N` may emit its final exact `info` slightly before hitting N
    # (e.g. 95%+ of N) and then emit `bestmove` immediately when the node counter reaches N.
    if wall_time_ms < movetime_cap_ms * 0.85 and nodes >= int(requested_nodes * 0.5):
        return "nodes_limit", "inferred", False, False

    return "unknown", "unknown", False, (nodes < requested_nodes)


class StockfishEngine:
    """Managed single-process Stockfish UCI engine abstraction."""

    def __init__(
        self,
        binary_path: str | Path = "/opt/homebrew/bin/stockfish",
        *,
        threads: int = 1,
        hash_mb: int = 64,
        show_wdl: bool = True,
        syzygy_path: str = "",
        startup_timeout_seconds: float = 10.0,
        command_timeout_margin_seconds: float = 5.0,
    ) -> None:
        resolved = shutil.which(str(binary_path)) or str(binary_path)
        self._binary_path = Path(resolved).resolve()
        self._threads = int(threads)
        self._hash_mb = int(hash_mb)
        self._show_wdl = bool(show_wdl)
        self._syzygy_path = syzygy_path.strip()
        self._startup_timeout = float(startup_timeout_seconds)
        self._timeout_margin = float(command_timeout_margin_seconds)

        self._engine: chess.engine.SimpleEngine | None = None
        self._fingerprint: EngineFingerprintData | None = None
        self._has_clear_hash: bool = False

    @property
    def fingerprint(self) -> EngineFingerprintData:
        if self._fingerprint is None:
            raise EngineStartupError("Engine has not been started yet; no fingerprint available")
        return self._fingerprint

    @property
    def threads(self) -> int:
        return self._threads

    @property
    def hash_mb(self) -> int:
        return self._hash_mb

    @property
    def show_wdl(self) -> bool:
        return self._show_wdl

    @property
    def syzygy_signature(self) -> str:
        return self._syzygy_path or "none"

    @property
    def is_running(self) -> bool:
        return self._engine is not None

    def __enter__(self) -> StockfishEngine:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def start(self) -> None:
        """Start Stockfish subprocess, run UCI handshake, validate options, and fingerprint."""
        if self._engine is not None:
            return
        if not self._binary_path.is_file():
            raise EngineStartupError(
                f"Stockfish binary not found at {str(self._binary_path)!r}"
            )
        if not os.access(self._binary_path, os.X_OK):
            raise EngineStartupError(
                f"Stockfish binary is not executable: {str(self._binary_path)!r}"
            )

        binary_sha256 = compute_file_sha256(self._binary_path)
        try:
            engine = chess.engine.SimpleEngine.popen_uci(
                str(self._binary_path), timeout=self._startup_timeout
            )
        except Exception as exc:
            raise EngineStartupError(
                f"Failed to start Stockfish UCI process at {str(self._binary_path)!r}: {exc}"
            ) from exc

        try:
            # Verify engine responsiveness (`isready` via ping)
            engine.ping()
            options = engine.options
            supported_options: dict[str, dict[str, Any]] = {}
            for opt_name, opt in options.items():
                supported_options[opt_name] = {
                    "type": opt.type,
                    "default": opt.default,
                    "min": opt.min,
                    "max": opt.max,
                }

            self._has_clear_hash = "Clear Hash" in options

            # Validate & apply non-managed configuration options
            cfg: dict[str, Any] = {}
            if "Threads" in options:
                opt = options["Threads"]
                if (opt.min is not None and self._threads < opt.min) or (
                    opt.max is not None and self._threads > opt.max
                ):
                    raise EngineConfigurationError(
                        f"Threads={self._threads} outside supported range [{opt.min}, {opt.max}]"
                    )
                cfg["Threads"] = self._threads

            if "Hash" in options:
                opt = options["Hash"]
                if (opt.min is not None and self._hash_mb < opt.min) or (
                    opt.max is not None and self._hash_mb > opt.max
                ):
                    raise EngineConfigurationError(
                        f"Hash={self._hash_mb} outside supported range [{opt.min}, {opt.max}]"
                    )
                cfg["Hash"] = self._hash_mb

            if "UCI_ShowWDL" in options:
                cfg["UCI_ShowWDL"] = self._show_wdl
            elif self._show_wdl:
                logger.warning("Engine does not advertise UCI_ShowWDL; continuing without WDL")

            # Explicitly disable artificial strength caps
            if "UCI_LimitStrength" in options:
                cfg["UCI_LimitStrength"] = False
            if "Skill Level" in options and options["Skill Level"].max is not None:
                cfg["Skill Level"] = options["Skill Level"].max

            if self._syzygy_path:
                if "SyzygyPath" not in options:
                    raise EngineConfigurationError("Engine does not support SyzygyPath")
                cfg["SyzygyPath"] = self._syzygy_path

            if cfg:
                engine.configure(cfg)
                engine.ping()

            # Fingerprint NNUE (embedded vs external file)
            eval_file_opt = options.get("EvalFile")
            nnue_file = str(eval_file_opt.default) if eval_file_opt and eval_file_opt.default else None
            nnue_embedded = True
            nnue_sha256: str | None = None
            if nnue_file:
                candidate = self._binary_path.parent / nnue_file
                if candidate.is_file():
                    nnue_embedded = False
                    nnue_sha256 = compute_file_sha256(candidate)

            engine_name = str(engine.id.get("name", "Stockfish"))
            platform_arch = f"{platform.system()}-{platform.machine()}"
            compiler_info = probe_compiler_info(self._binary_path)

            fp_material = "|".join(
                [
                    engine_name,
                    binary_sha256,
                    nnue_file or "",
                    nnue_sha256 or ("embedded" if nnue_embedded else ""),
                    platform_arch,
                ]
            )
            fp_key = hashlib.sha256(fp_material.encode("utf-8")).hexdigest()

            self._engine = engine
            self._fingerprint = EngineFingerprintData(
                fingerprint_key=fp_key,
                engine_name=engine_name,
                engine_version=engine_name,
                binary_path=str(self._binary_path),
                binary_sha256=binary_sha256,
                nnue_file=nnue_file,
                nnue_embedded=nnue_embedded,
                nnue_sha256=nnue_sha256,
                platform_arch=platform_arch,
                compiler_info=compiler_info,
                supported_options=supported_options,
            )
            _ACTIVE_ENGINES.add(self)
            logger.info(
                "Stockfish UCI engine started",
                extra={
                    "engine_name": engine_name,
                    "binary_sha256": binary_sha256[:16],
                    "nnue_file": nnue_file,
                    "threads": self._threads,
                    "hash_mb": self._hash_mb,
                    "show_wdl": self._show_wdl,
                },
            )
        except Exception:
            self._terminate_raw_engine(engine)
            raise

    @staticmethod
    def _terminate_raw_engine(engine: chess.engine.SimpleEngine | None) -> None:
        if engine is None:
            return
        try:
            engine.quit()
        except Exception:
            try:
                engine.close()
            except Exception:
                pass

    def close(self) -> None:
        """Gracefully shut down the Stockfish process without leaving orphans."""
        eng = self._engine
        self._engine = None
        if eng is not None:
            self._terminate_raw_engine(eng)
            logger.info("Stockfish UCI engine closed")

    def restart(self) -> None:
        """Terminate and respawn a fresh Stockfish subprocess."""
        self.close()
        self.start()

    def _apply_reset_strategy(self, reset_strategy: str) -> object:
        """Apply Cold-TT reset semantics and return the `game` token for `engine.analyse`."""
        assert self._engine is not None
        if reset_strategy == "ucinewgame":
            return object()
        if reset_strategy == "clear_hash":
            if self._has_clear_hash:
                self._engine.configure({"Clear Hash": None})
                self._engine.ping()
            return _SAME_GAME_SENTINEL
        if reset_strategy == "ucinewgame_and_clear_hash":
            if self._has_clear_hash:
                self._engine.configure({"Clear Hash": None})
                self._engine.ping()
            return object()
        if reset_strategy == "none":
            return _SAME_GAME_SENTINEL
        raise EngineConfigurationError(f"Unsupported reset_strategy: {reset_strategy!r}")

    def analyze_position(
        self,
        board: chess.Board,
        *,
        node_budget: int,
        movetime_cap_ms: int,
        multipv: int = 1,
        root_move: chess.Move | None = None,
        reset_strategy: str = "ucinewgame",
    ) -> SearchResult:
        """Analyze a validated board position (with full move history) under strict limits."""
        if node_budget < 1:
            raise EngineConfigurationError(f"node_budget must be >= 1, got {node_budget}")
        if movetime_cap_ms < 50:
            raise EngineConfigurationError(
                f"movetime_cap_ms must be >= 50, got {movetime_cap_ms}"
            )
        if multipv < 1:
            raise EngineConfigurationError(f"multipv must be >= 1, got {multipv}")

        is_terminal, terminal_type, claimable_flags = inspect_board_state(board)
        restricted_uci = root_move.uci() if root_move is not None else None

        if is_terminal and terminal_type is not None:
            return build_terminal_search_result(
                board,
                terminal_type,
                requested_nodes=node_budget,
                movetime_cap_ms=movetime_cap_ms,
                reset_strategy=reset_strategy,
                restricted_move_uci=restricted_uci,
            )

        if root_move is not None and root_move not in board.legal_moves:
            raise InvalidPositionError(
                f"Restricted root_move {root_move.uci()!r} is illegal in {board.fen()!r}"
            )

        if self._engine is None:
            self.start()
        assert self._engine is not None

        legal_count = board.legal_moves.count()
        effective_multipv = 1 if root_move is not None else min(multipv, legal_count)
        root_moves = [root_move] if root_move is not None else None
        limit = chess.engine.Limit(
            nodes=node_budget,
            time=movetime_cap_ms / 1000.0,
        )

        # Configure watchdog timeout slightly above movetime_cap
        self._engine.timeout = (movetime_cap_ms / 1000.0) + self._timeout_margin

        started = time.monotonic()
        exact_by_rank: dict[int, chess.engine.InfoDict] = {}
        bound_by_rank: dict[int, chess.engine.InfoDict] = {}
        max_nodes_seen = 0
        try:
            game_token = self._apply_reset_strategy(reset_strategy)
            with self._engine.analysis(
                board,
                limit,
                multipv=effective_multipv,
                game=game_token,
                info=chess.engine.INFO_ALL,
                root_moves=root_moves,
            ) as analysis:
                for info in analysis:
                    if "nodes" in info:
                        max_nodes_seen = max(max_nodes_seen, int(info["nodes"]))
                    if "score" not in info:
                        continue
                    rank = int(info.get("multipv", 1))
                    if info.get("lowerbound") or info.get("upperbound"):
                        bound_by_rank[rank] = info
                    else:
                        exact_by_rank[rank] = info
        except TimeoutError as exc:
            logger.error(
                "Stockfish watchdog timeout; restarting process",
                extra={"fen": board.fen(), "movetime_cap_ms": movetime_cap_ms},
            )
            self.close()
            raise EngineTimeoutError(
                f"Stockfish exceeded watchdog timeout ({movetime_cap_ms}ms cap)"
            ) from exc
        except (chess.engine.EngineTerminatedError, chess.engine.EngineError, BrokenPipeError) as exc:
            logger.error(
                "Stockfish process crashed; closing broken instance",
                extra={"fen": board.fen(), "error": str(exc)},
            )
            self.close()
            raise EngineCrashError(f"Stockfish subprocess error: {exc}") from exc

        wall_time_ms = int(round((time.monotonic() - started) * 1000))
        ranks = sorted(set(exact_by_rank.keys()) | set(bound_by_rank.keys()))
        lines: list[EngineLineResult] = []
        for rank in ranks[:effective_multipv]:
            # Prefer exact (non-bound) info; fall back to bound info ONLY if no exact line existed
            chosen_info = exact_by_rank.get(rank) or bound_by_rank[rank]
            lines.append(_extract_line_from_info(board, chosen_info, rank))
        lines.sort(key=lambda x: x.multipv_rank)

        stop_reason, reliability, is_time_capped, is_incomplete = infer_stop_reason(
            lines=lines,
            max_nodes_seen=max_nodes_seen,
            requested_nodes=node_budget,
            movetime_cap_ms=movetime_cap_ms,
            wall_time_ms=wall_time_ms,
        )

        return SearchResult(
            lines=lines,
            wall_time_ms=wall_time_ms,
            requested_nodes=node_budget,
            movetime_cap_ms=movetime_cap_ms,
            stop_reason=stop_reason,
            stop_reason_reliability=reliability,
            is_time_capped=is_time_capped,
            is_incomplete=is_incomplete,
            reset_strategy=reset_strategy,
            restricted_move_uci=restricted_uci,
            is_terminal=False,
            terminal_type=None,
            claimable_draw_flags=claimable_flags,
            cache_hit=False,
        )
