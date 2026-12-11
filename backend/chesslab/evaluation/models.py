"""Interchangeable, versioned Layer-2 mathematical evaluation models (Models A–D).

Clean-room mathematical implementations strictly separated from Layer-1 raw data:
  - Model A (`model_a_cpl_v1`): Classical Centipawn Loss baseline.
  - Model B (`model_b_lichess_v1`): Lichess Win% & Accuracy formulas (paired-root variant).
  - Model C (`model_c_wdl_v1`): Stockfish native WDL expected score model.
  - Model D (`model_d_hybrid_v1` & `model_d_hybrid_lichess15_v1`): Experimental ChessLab hybrid
    with Chess.com-inspired thresholds (and optional Lichess 15% blunder comparison variant),
    dedicated `best` condition, and saturation guard.

References:
  - https://lichess.org/page/accuracy
  - https://official-stockfish.github.io/docs/stockfish-wiki/Useful-data.html
  - https://support.chess.com/en/articles/8572705-how-are-moves-classified-what-is-a-blunder-or-brilliant-etc

No AGPL or unlicensed code was copied; all formulas are clean-room implementations of
publicly documented mathematics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from chesslab.evaluation.types import EvalSnapshot, ModelConfig, PlyContext

# Publicly documented Lichess Win% & Accuracy constants
LICHESS_WIN_PCT_K = 0.00368208
LICHESS_CP_CLAMP = 1000
LICHESS_ACC_A = 103.1668
LICHESS_ACC_B = -0.04354
LICHESS_ACC_C = -3.1669


def lichess_win_percent(cp: float, *, cp_clamp: int | None = LICHESS_CP_CLAMP) -> float:
    """Publicly documented Lichess nonlinear Win% formula in [0, 100].

    win_percent(cp) = 100 / (1 + exp(-0.00368208 * cp))
    """
    val = float(cp)
    if cp_clamp is not None:
        val = max(-float(cp_clamp), min(float(cp_clamp), val))
    return 100.0 / (1.0 + math.exp(-LICHESS_WIN_PCT_K * val))


def lichess_move_accuracy(
    win_percent_loss: float,
    *,
    plus_one_bonus: bool = False,
) -> float:
    """Publicly documented Lichess move accuracy formula clamped to [0, 100].

    accuracy = 103.1668 * exp(-0.04354 * max(0, win_percent_loss)) - 3.1669 (+ 1 optional)
    """
    clamped_loss = max(0.0, float(win_percent_loss))
    raw = LICHESS_ACC_A * math.exp(LICHESS_ACC_B * clamped_loss) + LICHESS_ACC_C
    if plus_one_bonus:
        raw += 1.0
    return max(0.0, min(100.0, raw))


def stockfish_wdl_expected_score_pp(
    wins: int | None,
    draws: int | None,
    losses: int | None,
) -> float | None:
    """Compute Stockfish engine-model expected score in percentage points [0, 100].

    expected_score = (wins + 0.5 * draws) / (wins + draws + losses) * 100

    Note: Stockfish WDL is a version-dependent engine self-play model estimate,
    NOT a calibrated personal human win probability.
    """
    if wins is None or draws is None or losses is None:
        return None
    if wins < 0 or draws < 0 or losses < 0:
        return None
    total = wins + draws + losses
    if total <= 0:
        return None
    return 100.0 * (wins + 0.5 * draws) / float(total)


def mover_wdl_expected_pp(ev: EvalSnapshot | None) -> float | None:
    """Extract mover-POV Stockfish WDL expected score in [0, 100] from a Layer-1 snapshot."""
    if ev is None:
        return None
    # `raw_wdl_*` in Layer 1 is stored in Stockfish's native side-to-move (mover) POV.
    if ev.raw_wdl_win is not None and ev.raw_wdl_draw is not None and ev.raw_wdl_loss is not None:
        return stockfish_wdl_expected_score_pp(ev.raw_wdl_win, ev.raw_wdl_draw, ev.raw_wdl_loss)
    # Fallback to white_wdl_* inverted for Black if raw_wdl_* was omitted
    if (
        ev.white_wdl_win is not None
        and ev.white_wdl_draw is not None
        and ev.white_wdl_loss is not None
    ):
        if ev.side_to_move == "white":
            return stockfish_wdl_expected_score_pp(
                ev.white_wdl_win, ev.white_wdl_draw, ev.white_wdl_loss
            )
        return stockfish_wdl_expected_score_pp(
            ev.white_wdl_loss, ev.white_wdl_draw, ev.white_wdl_win
        )
    return None


def eval_to_white_win_pct(ev: EvalSnapshot | None, *, cp_clamp: int | None = LICHESS_CP_CLAMP) -> float | None:
    """Versioned Layer-2 mapping of an EvalSnapshot to White Win% [0, 100] (for volatility weights)."""
    if ev is None:
        return None
    if ev.score_type == "cp" and ev.white_score_cp is not None:
        return lichess_win_percent(ev.white_score_cp, cp_clamp=cp_clamp)
    if ev.score_type == "mate" and ev.white_score_mate is not None:
        if ev.white_score_mate > 0:
            return 100.0
        if ev.white_score_mate < 0:
            return 0.0
        return 50.0
    if ev.score_type == "terminal_draw":
        return 50.0
    if ev.score_type == "terminal_mate":
        # side_to_move is checkmated -> opponent won
        return 0.0 if ev.side_to_move == "white" else 100.0
    return None


def eval_to_mover_win_pct(ev: EvalSnapshot | None, *, cp_clamp: int | None = LICHESS_CP_CLAMP) -> float | None:
    """Versioned Layer-2 mapping of an EvalSnapshot to mover-POV Win% [0, 100]."""
    if ev is None:
        return None
    if ev.score_type == "cp" and ev.mover_score_cp is not None:
        return lichess_win_percent(ev.mover_score_cp, cp_clamp=cp_clamp)
    if ev.score_type == "mate" and ev.mover_score_mate is not None:
        if ev.mover_score_mate > 0:
            return 100.0
        if ev.mover_score_mate < 0:
            return 0.0
        return 0.0
    if ev.score_type == "terminal_draw":
        return 50.0
    if ev.score_type == "terminal_mate":
        return 0.0
    return None


@dataclass(frozen=True, slots=True)
class ModelScoreOutput:
    """Model-specific numeric evaluation and category before mate-matrix / uncertainty overrides."""

    raw_model_loss: float | None
    clamped_model_loss: float | None
    mover_score_best: float | None
    mover_score_played: float | None
    basic_quality: str | None  # None if model cannot score this input (e.g. missing WDL)
    move_accuracy: float | None
    missing_reason: str | None = None
    rationale: str = ""


class EvaluationModel(Protocol):
    """Protocol implemented by all interchangeable Layer-2 evaluation models."""

    @property
    def config(self) -> ModelConfig: ...

    def evaluate_cp_pair(
        self,
        ctx: PlyContext,
        free_eval: EvalSnapshot,
        played_eval: EvalSnapshot,
    ) -> ModelScoreOutput: ...

    def threshold_boundaries(self) -> tuple[float, ...]: ...


def _is_best_move_condition(
    *,
    ctx: PlyContext,
    free_eval: EvalSnapshot,
    raw_cp_loss: int | None,
    clamped_loss: float,
    equiv_loss_threshold: float,
    equiv_cp_threshold: int | None,
) -> bool:
    """Dedicated `best` condition (not merely numerically rounded zero).

    A move is `best` if:
      1. It matches the engine's top move (`played == best_move_uci`), OR
      2. It is an equivalent alternative move: `clamped_loss <= equiv_loss_threshold`
         AND (if CP is available) `raw_cp_loss <= equiv_cp_threshold`.
    """
    if free_eval.best_move_uci is not None and ctx.uci == free_eval.best_move_uci:
        return True
    if clamped_loss <= equiv_loss_threshold:
        if equiv_cp_threshold is None or raw_cp_loss is None:
            return True
        return raw_cp_loss <= equiv_cp_threshold
    return False


class ModelACentipawnLoss:
    """Model A: Classical Centipawn Loss (CPL) baseline."""

    def __init__(
        self,
        *,
        equiv_cp: int = 10,
        excellent_lt: int = 25,
        good_lt: int = 50,
        inaccuracy_lt: int = 100,
        mistake_lt: int = 300,
        cp_accuracy_decay: float = 0.0035,
    ) -> None:
        self._config = ModelConfig(
            model_name="model_a_cpl",
            model_version="v1",
            scale_type="cp",
            description=(
                "Classical Centipawn Loss (CPL) baseline in mover POV with configurable "
                "thresholds and strict CP/Mate separation (benchmark reference only)."
            ),
            thresholds={
                "equiv_cp": float(equiv_cp),
                "excellent_lt": float(excellent_lt),
                "good_lt": float(good_lt),
                "inaccuracy_lt": float(inaccuracy_lt),
                "mistake_lt": float(mistake_lt),
                "blunder_ge": float(mistake_lt),
            },
            parameters={"cp_accuracy_decay": cp_accuracy_decay},
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    def threshold_boundaries(self) -> tuple[float, ...]:
        t = self._config.thresholds
        return (t["excellent_lt"], t["good_lt"], t["inaccuracy_lt"], t["mistake_lt"])

    def evaluate_cp_pair(
        self,
        ctx: PlyContext,
        free_eval: EvalSnapshot,
        played_eval: EvalSnapshot,
    ) -> ModelScoreOutput:
        if free_eval.mover_score_cp is None or played_eval.mover_score_cp is None:
            return ModelScoreOutput(
                raw_model_loss=None,
                clamped_model_loss=None,
                mover_score_best=None,
                mover_score_played=None,
                basic_quality=None,
                move_accuracy=None,
                missing_reason="missing_cp_score",
                rationale="Centipawn score unavailable for CPL model.",
            )
        raw_cpl = float(free_eval.mover_score_cp - played_eval.mover_score_cp)
        clamped_cpl = max(0.0, raw_cpl)
        t = self._config.thresholds
        if _is_best_move_condition(
            ctx=ctx,
            free_eval=free_eval,
            raw_cp_loss=int(raw_cpl),
            clamped_loss=clamped_cpl,
            equiv_loss_threshold=t["equiv_cp"],
            equiv_cp_threshold=int(t["equiv_cp"]),
        ):
            cat = "best"
        elif clamped_cpl < t["excellent_lt"]:
            cat = "excellent"
        elif clamped_cpl < t["good_lt"]:
            cat = "good"
        elif clamped_cpl < t["inaccuracy_lt"]:
            cat = "inaccuracy"
        elif clamped_cpl < t["mistake_lt"]:
            cat = "mistake"
        else:
            cat = "blunder"

        decay = float(self._config.parameters["cp_accuracy_decay"])
        acc = max(0.0, min(100.0, 100.0 * math.exp(-decay * clamped_cpl)))
        return ModelScoreOutput(
            raw_model_loss=raw_cpl,
            clamped_model_loss=clamped_cpl,
            mover_score_best=float(free_eval.mover_score_cp),
            mover_score_played=float(played_eval.mover_score_cp),
            basic_quality=cat,
            move_accuracy=round(acc, 4),
            rationale=(
                f"CPL={raw_cpl:+.1f} cp (clamped {clamped_cpl:.1f} cp) -> {cat} "
                f"(thresholds: <{t['excellent_lt']:.0f}/<{t['good_lt']:.0f}/"
                f"<{t['inaccuracy_lt']:.0f}/<{t['mistake_lt']:.0f} cp)."
            ),
        )


class ModelBLichessWinPercent:
    """Model B: Lichess Win% & Accuracy (ChessLab Paired-Root variant).

    Explicitly distinguished from Lichess's sequential-ply server analysis because
    ChessLab compares free root vs restricted root from the exact same starting position.
    """

    def __init__(
        self,
        *,
        cp_clamp: int = LICHESS_CP_CLAMP,
        plus_one_bonus: bool = False,
        equiv_pp: float = 0.5,
        excellent_lt: float = 2.0,
        good_lt: float = 5.0,
        inaccuracy_lt: float = 10.0,
        mistake_lt: float = 15.0,
    ) -> None:
        self._config = ModelConfig(
            model_name="model_b_lichess",
            model_version="v1",
            scale_type="lichess_win_pct",
            description=(
                "Lichess publicly documented Win% & Accuracy formulas applied in "
                "ChessLab Paired-Root mode (Lichess Advice thresholds 5/10/15 pp)."
            ),
            thresholds={
                "equiv_pp": equiv_pp,
                "excellent_lt": excellent_lt,
                "good_lt": good_lt,
                "inaccuracy_lt": inaccuracy_lt,
                "mistake_lt": mistake_lt,
                "blunder_ge": mistake_lt,
            },
            parameters={
                "win_pct_k": LICHESS_WIN_PCT_K,
                "cp_clamp": cp_clamp,
                "acc_a": LICHESS_ACC_A,
                "acc_b": LICHESS_ACC_B,
                "acc_c": LICHESS_ACC_C,
                "plus_one_bonus": plus_one_bonus,
                "comparison_mode": "chesslab_paired_root",
            },
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    def threshold_boundaries(self) -> tuple[float, ...]:
        t = self._config.thresholds
        return (t["excellent_lt"], t["good_lt"], t["inaccuracy_lt"], t["mistake_lt"])

    def evaluate_cp_pair(
        self,
        ctx: PlyContext,
        free_eval: EvalSnapshot,
        played_eval: EvalSnapshot,
    ) -> ModelScoreOutput:
        if free_eval.mover_score_cp is None or played_eval.mover_score_cp is None:
            return ModelScoreOutput(
                raw_model_loss=None,
                clamped_model_loss=None,
                mover_score_best=None,
                mover_score_played=None,
                basic_quality=None,
                move_accuracy=None,
                missing_reason="missing_cp_score",
                rationale="Centipawn score unavailable for Lichess Win% model.",
            )
        cp_clamp = int(self._config.parameters["cp_clamp"])
        plus_one = bool(self._config.parameters["plus_one_bonus"])
        w_best = lichess_win_percent(free_eval.mover_score_cp, cp_clamp=cp_clamp)
        w_played = lichess_win_percent(played_eval.mover_score_cp, cp_clamp=cp_clamp)
        raw_loss = w_best - w_played
        clamped_loss = max(0.0, raw_loss)
        raw_cp_loss = free_eval.mover_score_cp - played_eval.mover_score_cp

        t = self._config.thresholds
        if _is_best_move_condition(
            ctx=ctx,
            free_eval=free_eval,
            raw_cp_loss=raw_cp_loss,
            clamped_loss=clamped_loss,
            equiv_loss_threshold=t["equiv_pp"],
            equiv_cp_threshold=10,
        ):
            cat = "best"
        elif clamped_loss < t["excellent_lt"]:
            cat = "excellent"
        elif clamped_loss < t["good_lt"]:
            cat = "good"
        elif clamped_loss < t["inaccuracy_lt"]:
            cat = "inaccuracy"
        elif clamped_loss < t["mistake_lt"]:
            cat = "mistake"
        else:
            cat = "blunder"

        acc = lichess_move_accuracy(clamped_loss, plus_one_bonus=plus_one)
        return ModelScoreOutput(
            raw_model_loss=round(raw_loss, 6),
            clamped_model_loss=round(clamped_loss, 6),
            mover_score_best=round(w_best, 4),
            mover_score_played=round(w_played, 4),
            basic_quality=cat,
            move_accuracy=round(acc, 4),
            rationale=(
                f"Lichess Win% {w_best:.2f}% -> {w_played:.2f}% "
                f"(raw delta {raw_loss:+.2f} pp, clamped {clamped_loss:.2f} pp) -> {cat} "
                f"(paired-root mode; blunder >= {t['mistake_lt']:.1f} pp)."
            ),
        )


class ModelCStockfishWDL:
    """Model C: Stockfish native WDL expected-score model."""

    def __init__(
        self,
        *,
        equiv_pp: float = 0.5,
        excellent_lt: float = 2.0,
        good_lt: float = 5.0,
        inaccuracy_lt: float = 10.0,
        mistake_lt: float = 20.0,
    ) -> None:
        self._config = ModelConfig(
            model_name="model_c_wdl",
            model_version="v1",
            scale_type="stockfish_wdl",
            description=(
                "Stockfish native UCI_ShowWDL expected score (W + 0.5*D)/(W+D+L) in mover POV. "
                "Engine self-play estimate, NOT a calibrated human win probability."
            ),
            thresholds={
                "equiv_pp": equiv_pp,
                "excellent_lt": excellent_lt,
                "good_lt": good_lt,
                "inaccuracy_lt": inaccuracy_lt,
                "mistake_lt": mistake_lt,
                "blunder_ge": mistake_lt,
            },
            parameters={"require_wdl": True},
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    def threshold_boundaries(self) -> tuple[float, ...]:
        t = self._config.thresholds
        return (t["excellent_lt"], t["good_lt"], t["inaccuracy_lt"], t["mistake_lt"])

    def evaluate_cp_pair(
        self,
        ctx: PlyContext,
        free_eval: EvalSnapshot,
        played_eval: EvalSnapshot,
    ) -> ModelScoreOutput:
        e_best = mover_wdl_expected_pp(free_eval)
        e_played = mover_wdl_expected_pp(played_eval)
        if e_best is None or e_played is None:
            return ModelScoreOutput(
                raw_model_loss=None,
                clamped_model_loss=None,
                mover_score_best=e_best,
                mover_score_played=e_played,
                basic_quality=None,
                move_accuracy=None,
                missing_reason="missing_wdl_data",
                rationale="Stockfish WDL values missing or invalid for one or both root searches.",
            )

        raw_loss = e_best - e_played
        clamped_loss = max(0.0, raw_loss)
        raw_cp_loss = (
            free_eval.mover_score_cp - played_eval.mover_score_cp
            if free_eval.mover_score_cp is not None and played_eval.mover_score_cp is not None
            else None
        )
        t = self._config.thresholds
        if _is_best_move_condition(
            ctx=ctx,
            free_eval=free_eval,
            raw_cp_loss=raw_cp_loss,
            clamped_loss=clamped_loss,
            equiv_loss_threshold=t["equiv_pp"],
            equiv_cp_threshold=10,
        ):
            cat = "best"
        elif clamped_loss < t["excellent_lt"]:
            cat = "excellent"
        elif clamped_loss < t["good_lt"]:
            cat = "good"
        elif clamped_loss < t["inaccuracy_lt"]:
            cat = "inaccuracy"
        elif clamped_loss < t["mistake_lt"]:
            cat = "mistake"
        else:
            cat = "blunder"

        acc = lichess_move_accuracy(clamped_loss, plus_one_bonus=False)
        return ModelScoreOutput(
            raw_model_loss=round(raw_loss, 6),
            clamped_model_loss=round(clamped_loss, 6),
            mover_score_best=round(e_best, 4),
            mover_score_played=round(e_played, 4),
            basic_quality=cat,
            move_accuracy=round(acc, 4),
            rationale=(
                f"Stockfish WDL expected score {e_best:.2f}% -> {e_played:.2f}% "
                f"(raw delta {raw_loss:+.2f} pp, clamped {clamped_loss:.2f} pp) -> {cat}."
            ),
        )


class ModelDChessLabHybrid:
    """Model D: Experimental ChessLab Hybrid model.

    Uses configurable Chess.com-inspired thresholds (<2 / <5 / <10 / <20 / >=20 pp,
    or configurable 15 pp Lichess-style blunder variant) over Lichess Win% with:
      - Dedicated `best` condition (not merely numerically rounded zero)
      - Saturation CP-loss guard (prevents hiding huge material drops in >= +600 cp positions)
      - Explicit disclaimer: NOT an exact Chess.com reproduction.
    """

    def __init__(
        self,
        *,
        model_name: str = "model_d_hybrid",
        model_version: str = "v1",
        equiv_pp: float = 0.5,
        equiv_cp: int = 10,
        excellent_lt: float = 2.0,
        good_lt: float = 5.0,
        inaccuracy_lt: float = 10.0,
        mistake_lt: float = 20.0,
        saturation_cp_guard_inaccuracy: int = 250,
        saturation_cp_guard_mistake: int = 500,
        cp_clamp: int = LICHESS_CP_CLAMP,
    ) -> None:
        self._config = ModelConfig(
            model_name=model_name,
            model_version=model_version,
            scale_type="hybrid_win_pct",
            description=(
                "Experimental ChessLab Hybrid model: Lichess Win% scale + Chess.com-inspired "
                f"thresholds (<{excellent_lt}/<{good_lt}/<{inaccuracy_lt}/<{mistake_lt}/"
                f">={mistake_lt} pp) + saturation CP guard. No exact Chess.com compatibility claimed."
            ),
            thresholds={
                "equiv_pp": equiv_pp,
                "equiv_cp": float(equiv_cp),
                "excellent_lt": excellent_lt,
                "good_lt": good_lt,
                "inaccuracy_lt": inaccuracy_lt,
                "mistake_lt": mistake_lt,
                "blunder_ge": mistake_lt,
            },
            parameters={
                "cp_clamp": cp_clamp,
                "saturation_cp_guard_inaccuracy": saturation_cp_guard_inaccuracy,
                "saturation_cp_guard_mistake": saturation_cp_guard_mistake,
            },
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    def threshold_boundaries(self) -> tuple[float, ...]:
        t = self._config.thresholds
        return (t["excellent_lt"], t["good_lt"], t["inaccuracy_lt"], t["mistake_lt"])

    def evaluate_cp_pair(
        self,
        ctx: PlyContext,
        free_eval: EvalSnapshot,
        played_eval: EvalSnapshot,
    ) -> ModelScoreOutput:
        if free_eval.mover_score_cp is None or played_eval.mover_score_cp is None:
            return ModelScoreOutput(
                raw_model_loss=None,
                clamped_model_loss=None,
                mover_score_best=None,
                mover_score_played=None,
                basic_quality=None,
                move_accuracy=None,
                missing_reason="missing_cp_score",
                rationale="Centipawn score unavailable for ChessLab Hybrid model.",
            )
        cp_clamp = int(self._config.parameters["cp_clamp"])
        w_best = lichess_win_percent(free_eval.mover_score_cp, cp_clamp=cp_clamp)
        w_played = lichess_win_percent(played_eval.mover_score_cp, cp_clamp=cp_clamp)
        raw_loss = w_best - w_played
        clamped_loss = max(0.0, raw_loss)
        raw_cp_loss = free_eval.mover_score_cp - played_eval.mover_score_cp

        t = self._config.thresholds
        if _is_best_move_condition(
            ctx=ctx,
            free_eval=free_eval,
            raw_cp_loss=raw_cp_loss,
            clamped_loss=clamped_loss,
            equiv_loss_threshold=t["equiv_pp"],
            equiv_cp_threshold=int(t["equiv_cp"]),
        ):
            cat = "best"
        elif clamped_loss < t["excellent_lt"]:
            cat = "excellent"
        elif clamped_loss < t["good_lt"]:
            cat = "good"
        elif clamped_loss < t["inaccuracy_lt"]:
            cat = "inaccuracy"
        elif clamped_loss < t["mistake_lt"]:
            cat = "mistake"
        else:
            cat = "blunder"

        # Saturation guard: prevent huge CP drops (e.g. +1000 -> +600) from being labeled best/excellent
        guard_note = ""
        sat_inacc = int(self._config.parameters["saturation_cp_guard_inaccuracy"])
        sat_mist = int(self._config.parameters["saturation_cp_guard_mistake"])
        if free_eval.best_move_uci != ctx.uci:
            if raw_cp_loss >= sat_mist and cat in ("best", "excellent", "good", "inaccuracy"):
                cat = "mistake"
                guard_note = f" [saturation guard: raw_cp_loss={raw_cp_loss} >= {sat_mist} cp]"
            elif raw_cp_loss >= sat_inacc and cat in ("best", "excellent", "good"):
                cat = "inaccuracy"
                guard_note = f" [saturation guard: raw_cp_loss={raw_cp_loss} >= {sat_inacc} cp]"

        acc = lichess_move_accuracy(clamped_loss, plus_one_bonus=False)
        return ModelScoreOutput(
            raw_model_loss=round(raw_loss, 6),
            clamped_model_loss=round(clamped_loss, 6),
            mover_score_best=round(w_best, 4),
            mover_score_played=round(w_played, 4),
            basic_quality=cat,
            move_accuracy=round(acc, 4),
            rationale=(
                f"Hybrid Win% {w_best:.2f}% -> {w_played:.2f}% "
                f"(raw delta {raw_loss:+.2f} pp, clamped {clamped_loss:.2f} pp, "
                f"raw_cp_loss={raw_cp_loss:+d}) -> {cat}{guard_note}."
            ),
        )


def build_default_model_registry() -> dict[str, EvaluationModel]:
    """Return the versioned registry of all Phase-3 evaluation models."""
    models: list[EvaluationModel] = [
        ModelACentipawnLoss(),
        ModelBLichessWinPercent(),
        ModelCStockfishWDL(),
        ModelDChessLabHybrid(),
        ModelDChessLabHybrid(
            model_name="model_d_hybrid_lichess15",
            model_version="v1",
            mistake_lt=15.0,
        ),
    ]
    return {m.config.model_name: m for m in models}


def get_evaluation_model(name: str) -> EvaluationModel:
    """Resolve a registered evaluation model by name."""
    registry = build_default_model_registry()
    key = name.strip().lower()
    if key not in registry:
        available = ", ".join(sorted(registry.keys()))
        raise ValueError(f"Unknown evaluation model {name!r}. Available: {available}")
    return registry[key]


def list_evaluation_models() -> list[ModelConfig]:
    """Return metadata for all registered evaluation models."""
    return [m.config for m in build_default_model_registry().values()]
