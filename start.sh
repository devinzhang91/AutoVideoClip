#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$ROOT_DIR/runtime/logs"
PID_DIR="$ROOT_DIR/runtime/pids"
VENV_DIR="$ROOT_DIR/.venv"
BACKEND_PID_FILE="$PID_DIR/backend.pid"
REMOTION_PID_FILE="$PID_DIR/remotion.pid"
FRONTEND_PID_FILE="$PID_DIR/frontend.pid"
BACKEND_LOG="$LOG_DIR/backend.log"
REMOTION_LOG="$LOG_DIR/remotion.log"
FRONTEND_LOG="$LOG_DIR/frontend.log"

export BACKEND_PORT="5481"
export BACKEND_RELOAD="${BACKEND_RELOAD:-false}"

# HuggingFace 镜像源 (国内加速)
export HF_ENDPOINT="https://hf-mirror.com"
export HF_HUB_ENABLE_HF_TRANSFER="1"

mkdir -p "$LOG_DIR" "$PID_DIR"

# Truncate logs to overwrite any previous run (do not append)
: >"$BACKEND_LOG"
: >"$REMOTION_LOG"
: >"$FRONTEND_LOG"

echo "🚀 [start] root=$ROOT_DIR"

if [[ ! -d "$VENV_DIR" ]]; then
  echo "🛠️  [start] creating python venv at $VENV_DIR"
  python3 -m venv "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"

echo "📦 [start] installing python dependencies (using tsinghua mirror)"
pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple >>"$BACKEND_LOG" 2>&1
pip install -r "$ROOT_DIR/backend/requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple >>"$BACKEND_LOG" 2>&1

# 安装 pyJianYingDraft 依赖（如果存在）
if [[ -d "$ROOT_DIR/pyJianYingDraft" ]]; then
  echo "📦 [start] installing pyJianYingDraft dependencies"
  if [[ -f "$ROOT_DIR/pyJianYingDraft/requirements.txt" ]]; then
    pip install -r "$ROOT_DIR/pyJianYingDraft/requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple >>"$BACKEND_LOG" 2>&1
  fi
  # 将 pyJianYingDraft 添加到 Python 路径
  export PYTHONPATH="$ROOT_DIR/pyJianYingDraft:${PYTHONPATH:-}"
fi

if command -v npm >/dev/null 2>&1; then
  echo "📦 [start] installing remotion dependencies"
  if [[ ! -f "$ROOT_DIR/remotion/package.json" ]]; then
    echo "[start] remotion/package.json not found, skip remotion dependency install"
  else
    npm --prefix "$ROOT_DIR/remotion" install >>"$REMOTION_LOG" 2>&1
  fi
else
  echo "⚠️  [start] npm not found, skip remotion install/start"
fi

if [[ -f "$BACKEND_PID_FILE" ]] && kill -0 "$(cat "$BACKEND_PID_FILE")" 2>/dev/null; then
  echo "✅ [start] backend already running pid=$(cat "$BACKEND_PID_FILE")"
else
  echo "🚀 [start] starting backend"
  nohup "$VENV_DIR/bin/python" "$ROOT_DIR/backend/run.py" >>"$BACKEND_LOG" 2>&1 &
  echo $! >"$BACKEND_PID_FILE"
  sleep 0.2
  if kill -0 "$(cat "$BACKEND_PID_FILE")" 2>/dev/null; then
    echo "✅ [backend] started pid=$(cat "$BACKEND_PID_FILE")"
  else
    echo "❌ [backend] failed to start, check $BACKEND_LOG"
  fi
fi

# Note: Remotion Studio 服务由后端在需要时动态启动，端口配置在 configs/system.json

if [[ -f "$ROOT_DIR/frontend/index.html" ]]; then
  if [[ -f "$FRONTEND_PID_FILE" ]] && kill -0 "$(cat "$FRONTEND_PID_FILE")" 2>/dev/null; then
    echo "✅ [frontend] already running pid=$(cat "$FRONTEND_PID_FILE")"
  else
    echo "🚀 [start] starting frontend static server"
    nohup python3 -m http.server 5480 --directory "$ROOT_DIR/frontend" >>"$FRONTEND_LOG" 2>&1 &
    echo $! >"$FRONTEND_PID_FILE"
    sleep 0.2
    if kill -0 "$(cat "$FRONTEND_PID_FILE")" 2>/dev/null; then
      echo "✅ [frontend] started pid=$(cat "$FRONTEND_PID_FILE")"
    else
      echo "❌ [frontend] failed to start, check $FRONTEND_LOG"
    fi
  fi
fi

FRONTEND_ADDR="http://localhost:5480"
echo "🎉 [start] done"
echo "🔗 Frontend: ${FRONTEND_ADDR}"
