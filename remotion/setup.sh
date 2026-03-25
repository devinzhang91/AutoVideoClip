#!/usr/bin/env bash
set -e

echo "🚀 设置 Remotion 共享依赖中心..."

# 1. 安装 npm 依赖
echo "📦 安装 npm 依赖..."
npm install

# 2. 下载 Chrome Headless Shell
echo "🌐 下载 Chrome Headless Shell..."
npx remotion browser ensure

echo "✅ 设置完成！"
echo ""
echo "依赖位置:"
echo "  - npm: $(pwd)/node_modules/"
echo "  - Chrome: ~/.cache/remotion/chrome-headless-shell/"
echo ""
echo "环境变量（已自动设置）:"
echo "  REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR=$HOME/.cache/remotion"
