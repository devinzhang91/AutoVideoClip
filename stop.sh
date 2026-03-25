#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
PID_DIR="$ROOT_DIR/runtime/pids"
BACKEND_PID_FILE="$PID_DIR/backend.pid"
FRONTEND_PID_FILE="$PID_DIR/frontend.pid"
REMOTION_PID_FILE="$PID_DIR/remotion.pid"

echo "🛑 [stop] stopping services..."

# Stop backend
if [[ -f "$BACKEND_PID_FILE" ]]; then
  BACKEND_PID=$(cat "$BACKEND_PID_FILE")
  if kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "🛑 [stop] stopping backend (pid=$BACKEND_PID)"
    kill "$BACKEND_PID" 2>/dev/null || true
    sleep 0.5
    # Force kill if still running
    if kill -0 "$BACKEND_PID" 2>/dev/null; then
      kill -9 "$BACKEND_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$BACKEND_PID_FILE"
  echo "✅ [stop] backend stopped"
else
  echo "ℹ️  [stop] backend not running"
fi

# Stop frontend
if [[ -f "$FRONTEND_PID_FILE" ]]; then
  FRONTEND_PID=$(cat "$FRONTEND_PID_FILE")
  if kill -0 "$FRONTEND_PID" 2>/dev/null; then
    echo "🛑 [stop] stopping frontend (pid=$FRONTEND_PID)"
    kill "$FRONTEND_PID" 2>/dev/null || true
    sleep 0.5
    # Force kill if still running
    if kill -0 "$FRONTEND_PID" 2>/dev/null; then
      kill -9 "$FRONTEND_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$FRONTEND_PID_FILE"
  echo "✅ [stop] frontend stopped"
else
  echo "ℹ️  [stop] frontend not running"
fi

# Stop remotion (if running)
if [[ -f "$REMOTION_PID_FILE" ]]; then
  REMOTION_PID=$(cat "$REMOTION_PID_FILE")
  if kill -0 "$REMOTION_PID" 2>/dev/null; then
    echo "🛑 [stop] stopping remotion (pid=$REMOTION_PID)"
    kill "$REMOTION_PID" 2>/dev/null || true
    sleep 0.5
    # Force kill if still running
    if kill -0 "$REMOTION_PID" 2>/dev/null; then
      kill -9 "$REMOTION_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$REMOTION_PID_FILE"
  echo "✅ [stop] remotion stopped"
else
  echo "ℹ️  [stop] remotion not running"
fi

echo "🎉 [stop] all services stopped"
