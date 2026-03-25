#!/usr/bin/env bash
set -euo pipefail

echo "🔄 [restart] 正在重启服务..."

# 停止现有服务
./stop.sh 2>/dev/null || true

# 强制清理可能残留的进程
echo "🧹 [restart] 清理残留进程..."
pkill -f "python.*run.py" 2>/dev/null || true
pkill -f "uvicorn" 2>/dev/null || true
pkill -f "remotion studio" 2>/dev/null || true

# 等待端口释放
echo "⏳ [restart] 等待端口释放..."
sleep 2

# 检查端口是否还被占用
for port in 5481 3001 5480; do
  if lsof -ti:$port >/dev/null 2>&1; then
    echo "⚠️  [restart] 端口 $port 仍被占用，强制终止..."
    kill -9 $(lsof -ti:$port) 2>/dev/null || true
  fi
done

echo "🚀 [restart] 启动服务..."
./start.sh

echo "✅ [restart] 完成！"
