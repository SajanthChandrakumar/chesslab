"""Deterministic unit & integration tests for ChessLab Phase 4 Benchmark & Validation.

Covers:
  - Reproducible anti-leakage dataset manifest builder (zero game overlap, zero exploratory
    leakage into hold-out, zero critical-EPD overlap, anonymized manifest)
  - All 17 curated non-circular test positions (mates, induced stalemate win->draw & rescue,
    6 sacrifice categories, great, forced, book-blunder-guard, simultaneous miss+blunder)
  - CC0-1.0 opening book loader & strict license guard
  - Classification metrics (confusion matrix, P/R/F1, Macro-F1, Blunder P/R/FPR/FNR, coverage)
  - Game-level clustered bootstrap 95% confidence intervals
  - Accuracy MAE / RMSE / bias metrics
  - Frozen Production Configuration V1 integrity & CLI commands
"""

from __future__ import annotations

import json
from pathlib import Path

import chess
import pytest
from sqlalchemy.orm import Session

from chesslab.benchmark.dataset import build_benchmark_dataset_manifest
from chesslab.benchmark.metrics import (
    MoveEvalPair,
    bootstrap_game_level_ci,
    compute_accuracy_error_metrics,
    compute_classification_metrics,
)
from chesslab.benchmark.runner import evaluate_curated_fixtures
from chesslab.cli.main import main as cli_main
from chesslab.db.migrate import upgrade_database
from chesslab.db.models import Game, Move, Player
from chesslab.db.session import create_db_engine
from chesslab.evaluation.models import get_evaluation_model
from chesslab.evaluation.openings import load_opening_book_json
from chesslab.evaluation.production_v1 import PRODUCTION_CONFIG_V1

REPO_ROOT = Path(__file__).resolve().parents[1]
CURATED_FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "curated_positions_v1.json"
OPENINGS_CC0_FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "openings_cc0_sample_v1.json"


@pytest.mark.parametrize(
    "model_name",
    [
        "model_a_cpl",
        "model_b_lichess",
        "model_c_wdl",
        "model_d_hybrid",
        "model_d_hybrid_lichess15",
    ],
)
def test_curated_positions_100_percent_pass_across_all_models(model_name: str):
    res = evaluate_curated_fixtures(CURATED_FIXTURE, get_evaluation_model(model_name))
    assert res["total_cases"] == 17
    assert res["passed_cases"] == 17, f"Failed cases for {model_name}: {res['failed_cases']}"
    assert res["mate_pass_rate_pct"] == 100.0
    assert res["brilliant_precision"] == 1.0


def test_cc0_opening_book_loader_and_license_guard(tmp_path: Path):
    book = load_opening_book_json(OPENINGS_CC0_FIXTURE)
    assert book.license_spdx == "CC0-1.0"
    assert len(book.epds) >= 10

    bad_book = tmp_path / "non_cc0.json"
    bad_book.write_text(
        json.dumps({"source": "proprietary", "license_spdx": "AGPL-3.0", "epds": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="CC0-1.0"):
        load_opening_book_json(bad_book)


def test_benchmark_metrics_and_game_level_bootstrap():
    pairs = [
        MoveEvalPair(1, 1, "blitz", "550_699", "opening", "best", "best", "ok"),
        MoveEvalPair(1, 2, "blitz", "550_699", "opening", "blunder", "blunder", "ok"),
        MoveEvalPair(1, 3, "blitz", "550_699", "middlegame", "mistake", "blunder", "ok"),
        MoveEvalPair(2, 1, "rapid", "700_849", "opening", "blunder", "blunder", "ok"),
        MoveEvalPair(2, 2, "rapid", "700_849", "middlegame", "good", "uncertain", "uncertain"),
        MoveEvalPair(2, 3, "rapid", "700_849", "endgame", "blunder", "mistake", "ok"),
    ]
    m = compute_classification_metrics(pairs)
    assert m["total_pairs"] == 6
    assert m["uncertain_count"] == 1
    assert m["uncertain_pct"] == pytest.approx(16.67, abs=0.01)
    assert m["blunder"]["tp"] == 2
    assert m["blunder"]["fp"] == 1
    assert m["blunder"]["fn"] == 1
    assert m["blunder"]["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["blunder"]["recall"] == pytest.approx(2 / 3, abs=1e-4)

    ci = bootstrap_game_level_ci(pairs, n_resamples=200, seed=42)
    assert ci["blunder_precision"]["ci_low"] is not None
    assert ci["blunder_precision"]["ci_low"] <= ci["blunder_precision"]["ci_high"]

    acc_err = compute_accuracy_error_metrics(
        [(1, "white", 70.0, 65.0), (1, "black", 80.0, 82.0), (2, "white", 50.0, 44.0)],
        n_bootstrap=200,
        seed=42,
    )
    assert acc_err["count"] == 3
    assert acc_err["games_count"] == 2
    assert acc_err["mae"] == pytest.approx((5.0 + 2.0 + 6.0) / 3.0, abs=1e-4)
    assert acc_err["bias"] == pytest.approx((5.0 - 2.0 + 6.0) / 3.0, abs=1e-4)


def test_anti_leakage_dataset_manifest_builder(tmp_path: Path):
    db_url = f"sqlite:///{tmp_path / 'ds.db'}"
    upgrade_database(db_url)
    engine = create_db_engine(db_url)
    try:
        with Session(engine) as session:
            p1 = Player(
                source="chesscom", player_key="u:p1", identity_source="uuid",
                username_current="P1", username_lower="p1", is_primary_user=True,
            )
            p2 = Player(
                source="chesscom", player_key="u:p2", identity_source="uuid",
                username_current="P2", username_lower="p2", is_primary_user=False,
            )
            session.add_all([p1, p2])
            session.flush()

            # Seed 15 games (5 per mode) with distinct critical EPDs at ply 11
            gid_counter = 0
            for mode in ("bullet", "blitz", "rapid"):
                for i in range(5):
                    gid_counter += 1
                    g = Game(
                        source="chesscom",
                        source_game_key=f"g:{mode}:{i}",
                        identity_source="uuid",
                        white_player_id=p1.id,
                        black_player_id=p2.id,
                        white_username_at_game="P1",
                        black_username_at_game="P2",
                        white_rating=600 + i * 20,
                        black_rating=610 + i * 20,
                        white_result_raw="win" if i % 2 == 0 else "resigned",
                        black_result_raw="resigned" if i % 2 == 0 else "win",
                        termination_normalized="resigned",
                        rules="chess",
                        time_class=mode,
                        time_control_raw="300",
                        rated=True,
                        start_time_source="pgn",
                        ended_at_utc=f"2025-0{i + 1}-15T12:00:00Z",
                        initial_setup_fen=chess.STARTING_FEN,
                        ply_count=14,
                        clock_semantics="live",
                        chesscom_accuracy_white=75.0 if i < 3 else None,
                        chesscom_accuracy_black=70.0 if i < 3 else None,
                        parse_status="ok",
                        analysis_eligible=True,
                        raw_json="{}",
                        raw_json_sha256="0" * 64,
                    )
                    session.add(g)
                    session.flush()
                    session.add(
                        Move(
                            game_id=g.id,
                            ply=11,
                            fullmove_number=6,
                            side_to_move="white",
                            san="Nf3",
                            uci="g1f3",
                            fen_before=chess.STARTING_FEN,
                            fen_after=chess.STARTING_FEN,
                            epd_before=f"unique_epd_{mode}_{i}",
                            position_history_hash=f"h_{mode}_{i}",
                            halfmove_clock_before=0,
                            legal_moves_count=20,
                            is_capture=False,
                            is_check=False,
                            is_checkmate=False,
                        )
                    )
            session.commit()

        out_path = tmp_path / "manifest.json"
        m1 = build_benchmark_dataset_manifest(
            engine,
            seed=20261212,
            per_mode_total=5,
            per_mode_calibration=3,
            per_mode_holdout=2,
            pilot_per_mode=2,
            exploratory_game_ids={1},
            output_path=out_path,
        )
        m2 = build_benchmark_dataset_manifest(
            engine,
            seed=20261212,
            per_mode_total=5,
            per_mode_calibration=3,
            per_mode_holdout=2,
            pilot_per_mode=2,
            exploratory_game_ids={1},
        )
        assert m1["manifest_sha256"] == m2["manifest_sha256"]
        assert m1["anti_leakage"]["game_id_overlap"] == 0
        assert m1["anti_leakage"]["exploratory_in_holdout"] == 0
        assert m1["anti_leakage"]["critical_epd_ply_gt_10_overlap_count"] == 0
        # Exploratory game #1 MUST be in calibration, never holdout
        g1_entry = next(g for g in m1["games"] if g["game_id"] == 1)
        assert g1_entry["split"] == "calibration"
        # Manifest contains NO raw PGN or usernames
        raw_text = out_path.read_text(encoding="utf-8")
        assert "P2" not in raw_text
    finally:
        engine.dispose()


def test_frozen_production_config_v1_and_cli(capsys):
    d1 = PRODUCTION_CONFIG_V1.to_dict()
    d2 = PRODUCTION_CONFIG_V1.to_dict()
    assert d1["production_config_sha256"] == d2["production_config_sha256"]
    assert d1["base_search_profile"] == "quick"
    assert d1["classification_model_name"] == "model_d_hybrid"
    assert d1["harmonic_floor"] == 10.0

    assert cli_main(["show-production-config"]) == 0
    out_cfg = json.loads(capsys.readouterr().out)
    assert out_cfg["production_config_sha256"] == d1["production_config_sha256"]

    assert cli_main(["benchmark-curated", "--fixture", str(CURATED_FIXTURE), "--model", "model_d_hybrid"]) == 0
    out_cur = json.loads(capsys.readouterr().out)
    assert out_cur["passed_cases"] == 17
