#!/usr/bin/env bash
# ChessLab local development launcher (FastAPI Backend + React/Vite Frontend + optional Worker)
# Usage:
#   ./scripts/dev.sh            # Start FastAPI (127.0.0.1:8000) + Vite (127.0.0.1:5173)
#   ./scripts/dev.sh --worker   # Also start background Stockfish worker pool (2 workers)

set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${CHESSLAB_PYTHON:-$ROOT_DIR/.venv/bin/python}"
START_WORKER=false
for arg in "$@"; do
  if [[ "$arg" == "--worker" ]]; then
    START_WORKER=true
  fi
done

PIDS=()
cleanup() {
  echo "Stopping ChessLab local services..."
  for pid in "${PIDS[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT INT TERM

echo "[1/3] Running Alembic migrations (db-init)..."
"$PYTHON_BIN" -m chesslab.cli.main db-init >/dev/null

echo "[2/3] Starting FastAPI backend on http://127.0.0.1:8000 ..."
"$PYTHON_BIN" -m uvicorn chesslab.api.app:get_default_app --factory --host 127.0.0.1 --port 8000 &
PIDS+=($!)

if [[ "$START_WORKER" == "true" ]]; then
  echo "[worker] Starting Stockfish worker pool (2 workers)..."
  "$PYTHON_BIN" -m chesslab.cli.main worker-start --workers 2 --poll-interval 2.0 &
  PIDS+=($!)
fi

echo "[3/3] Starting React/Vite frontend on http://127.0.0.1:5173 ..."
npm --prefix "$ROOT_DIR/frontend" run dev &
PIDS+=($!)

echo "ChessLab ready at http://127.0.0.1:5173 (API: http://127.0.0.1:8000/api/v1/health)"
wait
