# Remotion 共享依赖方案

## 概述

为了解决多个 Remotion 项目重复下载依赖和 Chrome 的问题，我们实现了**共享依赖模式**。

## 目录结构

```
ai_video_editor/
├── remotion/                          # 共享依赖中心
│   ├── node_modules/                  # 共享 npm 依赖 (~200MB)
│   ├── chrome/                        # Chrome Headless Shell 缓存 (~90MB)
│   │   └── mac-arm64/
│   │       └── chrome-headless-shell
│   ├── templates/                     # 项目模板
│   │   ├── package.json
│   │   ├── tsconfig.json
│   │   └── remotion.config.ts
│   ├── package.json                   # 共享依赖定义
│   ├── setup.sh                       # 一键设置脚本
│   └── README.md
│
└── data/tasks/{task_id}/
    └── remotion_project/              # 各项目目录（仅包含源码）
        ├── package.json -> 软链接到 templates/package.json
        ├── tsconfig.json -> 软链接到 templates/tsconfig.json
        ├── node_modules -> 软链接到 remotion/node_modules
        ├── remotion.config.ts -> 软链接到 templates/remotion.config.ts
        ├── src/
        │   ├── index.ts
        │   ├── Root.tsx
        │   └── VideoComposition.tsx
        └── public/
            └── *.mp4                  # 视频片段（每个项目独立）
```

## 优势

| 项目 | 传统模式 | 共享依赖模式 |
|------|---------|-------------|
| 每个项目的 node_modules | ~200MB | ~0MB（符号链接）|
| 每个项目的 Chrome | ~90MB | ~0MB（共享缓存）|
| 3个项目的总大小 | ~870MB | ~290MB（节省67%）|
| 10个项目的总大小 | ~2.9GB | ~290MB（节省90%）|

## 首次设置

```bash
# 1. 进入共享依赖目录
cd remotion

# 2. 安装 npm 依赖
npm install

# 3. 下载 Chrome Headless Shell
npx remotion browser ensure
```

或使用一键脚本：

```bash
cd remotion && ./setup.sh
```

## 工作原理

### 1. 项目生成时

`remotion_generator_service.py` 会：
- 创建项目目录结构
- 生成 `src/*.tsx` 源码文件
- 复制视频到 `public/`
- **创建符号链接**：`node_modules -> ../../remotion/node_modules`

### 2. 渲染时

`remotion_service.py` 会：
- 设置环境变量 `REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR`
- 指向共享的 Chrome 目录
- 避免重复下载 Chrome

## 环境变量

```bash
# Chrome Headless Shell 缓存目录
export REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR="/Users/zhangyoujin/Documents/projects/ai_video_editor/remotion/chrome"

# 或使用系统 Chrome（跳过下载）
export REMOTION_CHROME_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
```

## 手动测试

```bash
# 生成测试项目
cd /Users/zhangyoujin/Documents/projects/ai_video_editor
source .venv/bin/activate
PYTHONPATH=backend python3 test/test_remotion_generator.py --clean

# 检查符号链接
ls -la data/tasks/test_task_001/remotion_project/node_modules
# 输出: node_modules -> /Users/zhangyoujin/Documents/projects/ai_video_editor/remotion/node_modules

# 渲染测试
cd data/tasks/test_task_001/remotion_project
npx remotion render VideoComposition out/video.mp4
```

## 故障排除

### 问题：符号链接失败

```bash
# 检查共享依赖是否存在
ls -la remotion/node_modules

# 如果不存在，重新安装
cd remotion && npm install
```

### 问题：Chrome 下载失败

```bash
# 手动下载 Chrome
cd remotion
npx remotion browser ensure

# 检查下载结果
ls -la chrome/mac-arm64/
```

### 问题：权限错误

```bash
# 确保 Chrome 可执行
chmod +x remotion/chrome/mac-arm64/chrome-headless-shell
```

## 更新依赖

当需要更新 Remotion 版本时：

```bash
cd remotion

# 更新 package.json 中的版本号
# 然后重新安装
rm -rf node_modules package-lock.json
npm install

# 重新下载 Chrome（如果需要）
npx remotion browser ensure
```

所有项目会自动使用更新后的依赖（通过符号链接）。
