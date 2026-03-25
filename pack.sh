#!/bin/bash

# AI Video Editor 打包脚本
# 用于打包项目，排除输出文件、缓存、日志、虚拟环境、数据和测试目录

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# 项目根目录
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_NAME="ai_video_editor"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
PACKAGE_NAME="${PROJECT_NAME}_${TIMESTAMP}.zip"

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  AI Video Editor 打包工具${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""

# 定义排除规则（使用 zip 的 -x 语法）
EXCLUDE_PATTERNS=(
    # 打包输出文件
    "*.tar.gz"
    "*.zip"
    "${PACKAGE_NAME}"
    
    # 数据和测试目录（完全排除）
    "data/*"
    "test/*"
    
    # 虚拟环境
    ".venv/*"
    "venv/*"
    "env/*"
    "__pycache__/*"
    "**/__pycache__/*"
    "*.pyc"
    "*.pyo"
    "*.pyd"
    ".Python"
    
    # 运行时日志
    "runtime/logs/*"
    "*.log"
    
    # 缓存文件
    ".pytest_cache/*"
    ".mypy_cache/*"
    ".ruff_cache/*"
    ".cache/*"
    "*.egg-info/*"
    "dist/*"
    "build/*"
    
    # IDE 和编辑器
    ".idea/*"
    ".vscode/*"
    "*.swp"
    "*.swo"
    "*~"
    ".DS_Store"
    
    # Git
    ".git/*"
    ".gitignore"
    
    # Node.js（Remotion 相关）
    "remotion/node_modules/*"
    "**/node_modules/*"
    "package-lock.json"
    "yarn.lock"
    "pnpm-lock.yaml"
    
    # Remotion 输出
    "**/out/*.mp4"
    "**/out/*.mov"
    "**/out/*.webm"
    "**/build/*"
    
    # 临时文件
    "*.tmp"
    "*.temp"
    ".tmp/*"
    "tmp/*"
    "temp/*"
    "*.bak"
)

echo -e "${YELLOW}正在打包项目...${NC}"
echo -e "${YELLOW}输出文件: ${PROJECT_ROOT}/${PACKAGE_NAME}${NC}"
echo ""

# 显示打包的文件统计
echo -e "${YELLOW}文件统计:${NC}"
echo "========================================"

# 统计 Python 文件（排除排除的目录）
PYTHON_COUNT=$(find "${PROJECT_ROOT}" -name "*.py" \
    -not -path "*/.venv/*" \
    -not -path "*/__pycache__/*" \
    -not -path "*/data/*" \
    -not -path "*/test/*" \
    2>/dev/null | wc -l)
echo "Python 文件: ${PYTHON_COUNT}"

# 统计 JS 文件
JS_COUNT=$(find "${PROJECT_ROOT}" -name "*.js" \
    -not -path "*/node_modules/*" \
    -not -path "*/data/*" \
    -not -path "*/test/*" \
    2>/dev/null | wc -l)
echo "JavaScript 文件: ${JS_COUNT}"

# 统计 HTML 文件
HTML_COUNT=$(find "${PROJECT_ROOT}" -name "*.html" \
    -not -path "*/data/*" \
    -not -path "*/test/*" \
    2>/dev/null | wc -l)
echo "HTML 文件: ${HTML_COUNT}"

# 统计配置文件
CONFIG_COUNT=$(find "${PROJECT_ROOT}/configs" -name "*.json" 2>/dev/null | wc -l)
echo "配置文件: ${CONFIG_COUNT}"

echo "========================================"
echo ""

# 执行打包
cd "${PROJECT_ROOT}"

# 构建 zip 排除参数
ZIP_EXCLUDE_ARGS=()
for pattern in "${EXCLUDE_PATTERNS[@]}"; do
    ZIP_EXCLUDE_ARGS+=("-x" "${pattern}")
done

# 使用 zip 命令打包（递归，-r 参数）
echo -e "${YELLOW}正在创建 zip 包...${NC}"
zip -r -q "${PACKAGE_NAME}" . "${ZIP_EXCLUDE_ARGS[@]}"

# 检查打包结果
if [ $? -eq 0 ]; then
    echo -e "${GREEN}✓ 打包成功！${NC}"
    echo ""
    
    # 显示包信息
    PACKAGE_SIZE=$(du -h "${PROJECT_ROOT}/${PACKAGE_NAME}" | cut -f1)
    echo -e "${GREEN}包文件信息:${NC}"
    echo "========================================"
    echo "文件名: ${PACKAGE_NAME}"
    echo "文件大小: ${PACKAGE_SIZE}"
    echo "保存位置: ${PROJECT_ROOT}/"
    echo "========================================"
    echo ""
    
    # 列出包内主要内容
    echo -e "${YELLOW}包内主要内容:${NC}"
    echo "========================================"
    unzip -l "${PACKAGE_NAME}" | tail -20 | head -15
    echo "========================================"
    echo ""
    
    # 显示文件数量
    FILE_COUNT=$(unzip -l "${PACKAGE_NAME}" | tail -1 | awk '{print $2}')
    echo "包内文件总数: ${FILE_COUNT}"
    echo ""
    
    echo -e "${GREEN}✓ 打包完成！${NC}"
    echo ""
    echo "使用方式:"
    echo "  解压: unzip ${PACKAGE_NAME}"
    echo "  启动: ./start.sh"
    echo ""
    
    
else
    echo -e "${RED}✗ 打包失败！${NC}"
    exit 1
fi
